from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp


class TrustedProxyHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, *, trusted_proxy_count: int) -> None:
        super().__init__(app)
        self._trusted_proxy_count = trusted_proxy_count

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if self._trusted_proxy_count > 0:
            forwarded_proto = _forwarded_value(
                request.headers.get("x-forwarded-proto"),
                trusted_proxy_count=self._trusted_proxy_count,
            )
            forwarded_host = _forwarded_value(
                request.headers.get("x-forwarded-host"),
                trusted_proxy_count=self._trusted_proxy_count,
            )
            if forwarded_proto is not None:
                request.scope["scheme"] = forwarded_proto
            if forwarded_host is not None:
                host, port = _split_host_port(forwarded_host)
                request.scope["server"] = (host, port)
                request.scope["headers"] = [
                    (key, value) for key, value in request.scope["headers"] if key != b"host"
                ] + [(b"host", forwarded_host.encode("latin-1"))]
        return await call_next(request)


def _forwarded_value(raw_value: str | None, *, trusted_proxy_count: int) -> str | None:
    if raw_value is None:
        return None
    values = [item.strip() for item in raw_value.split(",") if item.strip()]
    if len(values) < trusted_proxy_count:
        return None
    return values[-trusted_proxy_count]


def _split_host_port(host_header: str) -> tuple[str, int]:
    if host_header.startswith("[") and "]" in host_header:
        host, _, port = host_header[1:].partition("]")
        if port.startswith(":") and port[1:].isdigit():
            return host, int(port[1:])
        return host, 443
    host, separator, port = host_header.rpartition(":")
    if separator and port.isdigit():
        return host, int(port)
    return host_header, 443
