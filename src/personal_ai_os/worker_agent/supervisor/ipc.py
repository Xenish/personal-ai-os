from __future__ import annotations

import asyncio
import contextlib
import errno
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

from personal_ai_os.worker_agent.supervisor.errors import (
    SupervisorError,
    SupervisorErrorCode,
)
from personal_ai_os.worker_agent.supervisor.models import (
    IpcHandlerResult,
    IpcRequest,
    IpcResponse,
)


class UnixSocketSupervisorServer:
    def __init__(
        self,
        *,
        socket_path: Path,
        request_limit_bytes: int,
        response_limit_bytes: int,
        request_handler: Callable[
            [IpcRequest],
            Awaitable[IpcHandlerResult | IpcResponse] | IpcHandlerResult | IpcResponse,
        ],
    ) -> None:
        self._socket_path = socket_path
        self._request_limit_bytes = request_limit_bytes
        self._response_limit_bytes = response_limit_bytes
        self._request_handler = request_handler
        self._server: asyncio.AbstractServer | None = None
        self._post_response_tasks: set[asyncio.Task[object]] = set()

    async def start(self) -> None:
        _reject_socket_symlinks(self._socket_path)
        self._socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self._socket_path.exists():
            if self._socket_path.is_socket():
                self._socket_path.unlink()
            else:
                raise SupervisorError(
                    code=SupervisorErrorCode.IPC_BIND_FAILED,
                    message="supervisor socket path is not a socket",
                )
        self._server = await asyncio.start_unix_server(
            self._handle_client,
            path=str(self._socket_path),
        )
        os.chmod(self._socket_path, 0o600)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._post_response_tasks:
            current_task = asyncio.current_task()
            pending_tasks = [task for task in self._post_response_tasks if task is not current_task]
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
        with contextlib.suppress(FileNotFoundError):
            self._socket_path.unlink()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        after_response = None
        try:
            payload = await reader.read(self._request_limit_bytes + 1)
            if len(payload) > self._request_limit_bytes:
                handler_result = IpcHandlerResult(
                    response=IpcResponse(
                        ok=False,
                        error={
                            "code": SupervisorErrorCode.IPC_REQUEST_TOO_LARGE.value,
                            "message": "IPC request exceeded maximum size",
                        },
                    )
                )
            else:
                try:
                    request = IpcRequest.model_validate_json(payload.decode("utf-8"))
                except Exception:
                    handler_result = IpcHandlerResult(
                        response=IpcResponse(
                            ok=False,
                            error={
                                "code": SupervisorErrorCode.IPC_PROTOCOL_ERROR.value,
                                "message": "IPC request was malformed",
                            },
                        )
                    )
                else:
                    maybe_response = self._request_handler(request)
                    if asyncio.iscoroutine(maybe_response):
                        raw_result = await cast(
                            Awaitable[IpcHandlerResult | IpcResponse],
                            maybe_response,
                        )
                    else:
                        raw_result = cast(IpcHandlerResult | IpcResponse, maybe_response)
                    if isinstance(raw_result, IpcResponse):
                        handler_result = IpcHandlerResult(response=raw_result)
                    else:
                        handler_result = raw_result
            after_response = handler_result.after_response
            encoded = handler_result.response.model_dump_json().encode("utf-8")
            if len(encoded) > self._response_limit_bytes:
                encoded = (
                    IpcResponse(
                        ok=False,
                        error={
                            "code": SupervisorErrorCode.IPC_PROTOCOL_ERROR.value,
                            "message": "IPC response exceeded maximum size",
                        },
                    )
                    .model_dump_json()
                    .encode("utf-8")
                )
            writer.write(encoded)
            await writer.drain()
            if after_response is not None:
                task = asyncio.create_task(after_response())
                self._post_response_tasks.add(task)
                task.add_done_callback(self._post_response_tasks.discard)
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


class UnixSocketSupervisorClient:
    def __init__(
        self,
        *,
        socket_path: Path,
        response_limit_bytes: int,
    ) -> None:
        self._socket_path = socket_path
        self._response_limit_bytes = response_limit_bytes

    async def send(self, request: IpcRequest) -> IpcResponse:
        if not self._socket_path.exists():
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_SOCKET_MISSING,
                message="supervisor socket is missing",
            )
        try:
            reader, writer = await asyncio.open_unix_connection(str(self._socket_path))
        except FileNotFoundError as exc:
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_SOCKET_MISSING,
                message="supervisor socket is missing",
            ) from exc
        except ConnectionRefusedError as exc:
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_CONNECTION_REFUSED,
                message="supervisor socket refused the connection",
            ) from exc
        except ConnectionResetError as exc:
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_CONNECTION_RESET,
                message="supervisor IPC connection was reset",
            ) from exc
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                raise SupervisorError(
                    code=SupervisorErrorCode.IPC_SOCKET_MISSING,
                    message="supervisor socket is missing",
                ) from exc
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_UNAVAILABLE,
                message="supervisor IPC is unavailable",
            ) from exc
        try:
            writer.write(request.model_dump_json().encode("utf-8"))
            await writer.drain()
            writer.write_eof()
            payload = await reader.read(self._response_limit_bytes + 1)
            if len(payload) > self._response_limit_bytes:
                raise SupervisorError(
                    code=SupervisorErrorCode.IPC_PROTOCOL_ERROR,
                    message="IPC response exceeded maximum size",
                )
            try:
                return IpcResponse.model_validate_json(payload.decode("utf-8"))
            except Exception as exc:
                raise SupervisorError(
                    code=SupervisorErrorCode.IPC_PROTOCOL_ERROR,
                    message="supervisor IPC response was malformed",
                ) from exc
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


def _reject_socket_symlinks(path: Path) -> None:
    for candidate in (path.parent, path):
        if candidate.exists() and candidate.is_symlink():
            raise SupervisorError(
                code=SupervisorErrorCode.IPC_PERMISSION_ERROR,
                message="supervisor socket path must not be symlinked",
            )
