"""Scratch: 폰과 서버 사이의 TCP 프록시. target 파일의 포트로 잇고, cut 파일이 생기면 이은 것을 모두 끊는다."""
import asyncio, os, ssl
LIVE = set()


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data); await w.drain()
    except Exception: pass
    finally:
        try: w.close()
        except Exception: pass


async def handle(r, w):
    try: ur, uw = await asyncio.open_connection("127.0.0.1", int(open("target").read()))
    except (OSError, ValueError): w.close(); return
    LIVE.update((w, uw))
    await asyncio.gather(pipe(r, uw), pipe(ur, w)); LIVE.difference_update((w, uw))


async def main():
    await asyncio.start_server(handle, "127.0.0.1", 8001)
    if os.path.exists("tls.pem"):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain("tls.pem", "tls.key"); await asyncio.start_server(handle, "127.0.0.1", 8443, ssl=tls)
    while True:
        if os.path.exists("cut"):
            os.remove("cut")
            for w in list(LIVE): w.close()
        await asyncio.sleep(.2)
asyncio.run(main())
