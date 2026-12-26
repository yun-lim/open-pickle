"""브라우저가 내부 주소로 나갈 수 없는지 확인한다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.tools.browser_worker import WebPageReader, _UrlGuard
from app.tools.egress_proxy import EgressProxy

PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def serve():
    servers = []

    def start(respond):
        """respond(호스트, 경로) -> (Content-Type, 본문). 받은 요청 목록을 함께 돌려준다."""
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                host = self.headers["Host"].split(":")[0]
                seen.append(host + self.path)
                content_type, body = respond(host, self.path)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_port, seen

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


async def public_resolver(host, port):
    return [PUBLIC_IP]


async def connect_public_to_local(address, port):
    """공용 IP 로 가는 연결만 로컬 시험 서버로 보낸다. 다른 주소는 연결되면 안 된다."""
    assert address == PUBLIC_IP
    return await asyncio.open_connection("127.0.0.1", port)


async def exchange(port, request):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    async with asyncio.timeout(5):
        response = await reader.read()
    writer.close()
    return response


async def test_proxy_checks_every_connection_and_pins_the_address(serve):
    web, seen = serve(lambda host, path: ("text/plain", "hello"))
    answers = [[PUBLIC_IP], ["10.0.0.5"]]

    async def rebinding(host, port):
        return answers.pop(0)

    async def authorize(url):
        return await _UrlGuard((), resolver=rebinding).check(url, fresh=True)

    proxy = EgressProxy(authorize, connect_public_to_local)
    port = await proxy.start("127.0.0.1", 0)
    try:
        get = f"GET http://a.site:{web}/x?y=1 HTTP/1.1\r\nHost: a.site:{web}\r\n\r\n".encode()
        # 한 연결에 요청 두 개를 이어 보내도 두 번째는 검사 없이 지나가지 못한다.
        assert (await exchange(port, get)).endswith(b"hello")
        assert (await exchange(port, get)).startswith(b"HTTP/1.1 403")
        for target in ("127.0.0.1", "169.254.169.254", "[::1]", "localhost"):
            connect = f"CONNECT {target}:{web} HTTP/1.1\r\n\r\n".encode()
            assert (await exchange(port, connect)).startswith(b"HTTP/1.1 403")
            plain = f"GET http://{target}:{web}/ HTTP/1.1\r\n\r\n".encode()
            assert (await exchange(port, plain)).startswith(b"HTTP/1.1 403")
        assert seen == ["a.site/x?y=1"]
    finally:
        await proxy.close()


@pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)
async def test_hostile_page_cannot_reach_internal_addresses(serve):
    internal, internal_seen = serve(lambda host, path: ("text/plain", "INTERNAL"))
    target = f"127.0.0.1:{internal}"
    ports = {}

    def respond(host, path):
        probe = (
            f"fetch('http://{target}/{host}-fetch').catch(() => 0);"
            f"new WebSocket('ws://{target}/{host}-ws');"
        )
        if path == "/worker.js":
            return "text/javascript", probe.replace(f"/{host}-", "/worker-")
        frame = f"<iframe src='http://b.other:{ports['web']}/'></iframe>" if host == "a.site" else ""
        return "text/html; charset=utf-8", (
            f"<p>본문 {host}</p><img src='http://{target}/{host}-img'>"
            f"<iframe src='http://{target}/{host}-frame'></iframe>{frame}"
            f"<script>new Worker('/worker.js');{probe}</script>"
        )

    web, web_seen = serve(respond)
    ports["web"] = web
    reader = WebPageReader(resolver=public_resolver, connect=connect_public_to_local)
    try:
        page = await reader.read(f"http://a.site:{web}/")
        await asyncio.sleep(0.5)
    finally:
        await reader.close()
    assert page.status_code == 200
    assert "본문 a.site" in page.text
    assert {"a.site/", "b.other/", "a.site/worker.js"} <= set(web_seen)
    assert internal_seen == []
