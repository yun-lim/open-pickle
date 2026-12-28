"""Scratch: 넘겨받기 시험용 가게(https://shop.example:8444). 공용 주소처럼 보이게 하고 실제로는 이 기기의 시험 서버에 잇는다."""
import asyncio, os, ssl, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote
from app.main import app
from app.tools import browser_worker
from fastapi import Request

SEEN, PUBLIC = [], "93.184.215.14"
LOGIN = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title>
<style>body{margin:0;font:18px sans-serif;height:2600px} .at{position:absolute;left:20px;width:380px;height:50px;box-sizing:border-box;font-size:18px}</style>
<h1 style="margin:30px 20px">시험 가게 로그인</h1><form method=post action=/login><input class=at style="top:120px" id=u name=id placeholder=아이디 autocomplete=off>
<input class=at style="top:190px" id=p type=password name=pw placeholder=비밀번호><button class=at style="top:260px">로그인</button></form>
<div id=bar style="position:absolute;left:20px;top:360px;width:380px;height:60px;background:#ddd;border-radius:30px"><div id=knob style="width:60px;height:60px;border-radius:30px;background:#36c"></div></div>
<p style="position:absolute;top:430px;left:20px">막대를 오른쪽 끝까지 밀어 주세요</p><button style="position:absolute;left:290px;top:550px;width:60px;height:60px">표적</button>
<script>const say=k=>fetch('/did?'+encodeURIComponent(k));addEventListener('click',e=>say('click='+e.clientX+','+e.clientY));
u.oninput=()=>say('id='+u.value);p.oninput=()=>say('pw='+p.value.length);let from=null,late;
bar.onmousedown=e=>{from=e.clientX;e.preventDefault()};onmousemove=e=>{if(from!==null)knob.style.marginLeft=Math.max(0,Math.min(320,e.clientX-from))+'px'};
onmouseup=e=>{if(from!==null&&e.clientX-from>250)say('slid');from=null};addEventListener('scroll',()=>{clearTimeout(late);late=setTimeout(()=>say('scroll='+Math.round(scrollY)),300)})</script>"""


ORDER = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title>
<h1>주문서</h1><form method=post action=/order><input name=id aria-label="받는 사람"><button>결제하기</button></form>"""


class Shop(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def answer(self):
        form, page = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()), LOGIN
        if self.path.startswith("/did?"): SEEN.append(unquote(self.path[5:])); page = ""
        elif self.path == "/order": page = ORDER if self.command == "GET" else f"<!doctype html><meta charset=utf-8><title>시험 가게</title><h1>주문을 받았습니다 {form.get('id', [''])[0]}</h1>"; SEEN.append(f"{self.command} /order {form.get('id', [''])[0]}")
        elif self.command == "POST" and form.get("pw") == ["synthetic-pw-wrong"]: SEEN.append("POST /login 틀림"); page = LOGIN.replace("</h1>", "</h1><p>아이디나 비밀번호가 틀렸습니다</p>", 1)
        elif self.command == "POST":
            name, word = form.get("id", [""])[0], form.get("pw", [""])[0]; SEEN.append(f"POST {self.path} {name} {len(word)}")
            page = f'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title><h1>환영합니다 {name}</h1>'
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers(); self.wfile.write(page.encode())
    do_GET = do_POST = answer


tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain(os.environ["EMU_DIR"] + "/tls.pem", os.environ["EMU_DIR"] + "/tls.key")
server = ThreadingHTTPServer(("127.0.0.1", 8444), Shop); server.socket = tls.wrap_socket(server.socket, server_side=True)
threading.Thread(target=server.serve_forever, daemon=True).start()


async def resolve(host, port): return [PUBLIC]
async def connect(address, port):
    if address != PUBLIC: raise OSError("시험 가게가 아니다")
    return await asyncio.open_connection("127.0.0.1", port)
browser_worker.CHROMIUM_ARGS = [*browser_worker.CHROMIUM_ARGS, "--ignore-certificate-errors"]
reader = app.state.runtime.browser_reader; reader._resolver, reader._connect = resolve, connect


@app.post("/_shop")
async def shop(req: Request):
    if (await req.json())["clear"]: SEEN.clear()
    return {"seen": list(SEEN)}
