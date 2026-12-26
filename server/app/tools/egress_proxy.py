"""브라우저의 모든 통신이 지나는 검사 프록시.

페이지 안에서 요청을 가로채는 방식은 WebSocket 과 일부 하위 프레임을 놓친다. 그래서 브라우저를
이 프록시로만 나가게 하고, 연결할 때마다 주소를 검사한다. 검사한 IP 로 바로 연결하므로 검사
뒤에 DNS 응답을 바꾸는 방법(DNS 리바인딩)도 통하지 않는다.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from urllib.parse import urlsplit

logger = logging.getLogger("open_pickle.browser")

MAX_HEADER_BYTES = 64 * 1024
HEADER_TIMEOUT_SECONDS = 10
CONNECT_TIMEOUT_SECONDS = 10
IDLE_TIMEOUT_SECONDS = 60

# URL 을 검사하고 연결해도 되는 IP 를 돌려준다. 막아야 하면 예외를 던진다.
Authorize = Callable[[str], Awaitable[Sequence[str]]]
Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def _open(address: str, port: int) -> Streams:
    return await asyncio.open_connection(address, port)


class EgressProxy:
    def __init__(
        self,
        authorize: Authorize,
        connect: Callable[[str, int], Awaitable[Streams]] = _open,
    ) -> None:
        self._authorize = authorize
        self._connect = connect
        self._server: asyncio.Server | None = None
        self._clients: set[asyncio.Task[None]] = set()

    async def start(self, host: str, port: int) -> int:
        self._server = await asyncio.start_server(self._accept, host, port, limit=MAX_HEADER_BYTES)
        return self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        clients = list(self._clients)
        for client in clients:
            client.cancel()
        await asyncio.gather(*clients, return_exceptions=True)

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._clients.add(task)
        try:
            await self._handle(reader, writer)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("egress proxy connection failed: %s", type(exc).__name__)
        finally:
            self._clients.discard(task)
            await _close(writer)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with asyncio.timeout(HEADER_TIMEOUT_SECONDS):
            head = await reader.readuntil(b"\r\n\r\n")
        request_line, _, headers = head.partition(b"\r\n")
        method, target, version = request_line.decode("latin-1").split(" ")
        tunnel = method == "CONNECT"
        url = f"https://{target}/" if tunnel else target
        try:
            parsed = urlsplit(url)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            addresses = await self._authorize(url)
        except Exception:
            await _refuse(writer, b"403 Forbidden")
            return
        upstream = await self._connect_first(addresses, port)
        if upstream is None:
            await _refuse(writer, b"502 Bad Gateway")
            return
        upstream_reader, upstream_writer = upstream
        try:
            if tunnel:
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
            else:
                path = parsed.path or "/"
                if parsed.query:
                    path += f"?{parsed.query}"
                upstream_writer.write(
                    f"{method} {path} {version}\r\n".encode("latin-1") + _single_use(headers)
                )
                await upstream_writer.drain()
            await _relay(reader, writer, upstream_reader, upstream_writer)
        finally:
            await _close(upstream_writer)

    async def _connect_first(self, addresses: Sequence[str], port: int) -> Streams | None:
        for address in addresses:
            with suppress(OSError, TimeoutError):
                async with asyncio.timeout(CONNECT_TIMEOUT_SECONDS):
                    return await self._connect(address, port)
        return None


def _single_use(headers: bytes) -> bytes:
    """연결을 재사용하면 다음 요청이 검사 없이 지나가므로 요청마다 연결을 닫게 한다."""
    kept = [
        line
        for line in headers.split(b"\r\n")
        if line
        and line.split(b":", 1)[0].strip().lower()
        not in (b"connection", b"proxy-connection", b"keep-alive", b"proxy-authorization")
    ]
    return b"\r\n".join([*kept, b"Connection: close", b"", b""])


async def _refuse(writer: asyncio.StreamWriter, status: bytes) -> None:
    writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    await writer.drain()


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with suppress(Exception):
        await writer.wait_closed()


async def _pump(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
    while True:
        async with asyncio.timeout(IDLE_TIMEOUT_SECONDS):
            data = await source.read(64 * 1024)
        if not data:
            break
        sink.write(data)
        await sink.drain()
    if sink.can_write_eof():
        sink.write_eof()


async def _relay(
    client: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    upload = asyncio.create_task(_pump(client, upstream_writer))
    try:
        # 응답이 끝나면 연결도 끝낸다. 요청 쪽이 먼저 끝나도 응답은 끝까지 받는다.
        await _pump(upstream, client_writer)
    finally:
        upload.cancel()
        await asyncio.gather(upload, return_exceptions=True)
