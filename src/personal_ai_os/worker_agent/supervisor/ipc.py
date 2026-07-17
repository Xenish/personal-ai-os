from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

from personal_ai_os.worker_agent.supervisor.errors import (
    SupervisorError,
    SupervisorErrorCode,
)
from personal_ai_os.worker_agent.supervisor.models import IpcRequest, IpcResponse


class UnixSocketSupervisorServer:
    def __init__(
        self,
        *,
        socket_path: Path,
        request_limit_bytes: int,
        response_limit_bytes: int,
        request_handler: Callable[[IpcRequest], Awaitable[IpcResponse] | IpcResponse],
    ) -> None:
        self._socket_path = socket_path
        self._request_limit_bytes = request_limit_bytes
        self._response_limit_bytes = response_limit_bytes
        self._request_handler = request_handler
        self._server: asyncio.AbstractServer | None = None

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
        with contextlib.suppress(FileNotFoundError):
            self._socket_path.unlink()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            payload = await reader.read(self._request_limit_bytes + 1)
            if len(payload) > self._request_limit_bytes:
                response = IpcResponse(
                    ok=False,
                    error={
                        "code": SupervisorErrorCode.IPC_REQUEST_TOO_LARGE.value,
                        "message": "IPC request exceeded maximum size",
                    },
                )
            else:
                try:
                    request = IpcRequest.model_validate_json(payload.decode("utf-8"))
                except Exception:
                    response = IpcResponse(
                        ok=False,
                        error={
                            "code": SupervisorErrorCode.IPC_PROTOCOL_ERROR.value,
                            "message": "IPC request was malformed",
                        },
                    )
                else:
                    maybe_response = self._request_handler(request)
                    if asyncio.iscoroutine(maybe_response):
                        response = await cast(Awaitable[IpcResponse], maybe_response)
                    else:
                        response = cast(IpcResponse, maybe_response)
            encoded = response.model_dump_json().encode("utf-8")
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
        reader, writer = await asyncio.open_unix_connection(str(self._socket_path))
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
            return IpcResponse.model_validate_json(payload.decode("utf-8"))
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
