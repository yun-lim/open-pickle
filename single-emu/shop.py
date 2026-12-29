"""Scratch: 넘겨받기 시험용 가게(https://shop.example:8444). 공용 주소처럼 보이게 하고 실제로는 이 기기의 시험 서버에 잇는다."""
import asyncio, os, ssl, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote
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


# 파일을 받는 가게(#215)와, 폼으로 연 화면이 스스로 새로 고치는 가게(#220)
ORDERS = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title><h1>주문 내역</h1>
<p><a href="/receipt">영수증</a></p><p><a href="/setup">설치 파일</a></p><p><a href="/late">확인서</a></p><form method=get action=/late><button>확인서 만들기</button></form><p><a href="/soon">증명서</a></p>"""
BIG = "position:absolute;left:20px;width:380px;height:50px;font-size:18px"
PAY = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title><style>body{{margin:0;font:18px sans-serif}}</style>
<h1 style="margin:30px 20px">장바구니</h1><form method=post action=/cart><button style="{BIG};top:120px">주문서로</button></form>"""
SHEET = PAY.replace("장바구니", "주문서").replace("<form method=post action=/cart>", "").replace("</form>", "").replace("<button ", "<button onclick='setTimeout(() => location.reload(), 2500)' ").replace("주문서로", "결제")
# 창의 단추 뒤에 결제 버튼이 있는 주문서(#270)
BEHIND = SHEET + f'<form method=post action=/paid><button style="{BIG};top:470px;height:110px">바로 결제</button></form>'
PAID = PAY.split("<form")[0].replace("장바구니", "결제 완료")
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n4 0 obj<</Length 44>>stream\nBT /F1 18 Tf 40 100 Td (Receipt 12345) Tj ET\nendstream endobj\n5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R/Size 6>>\n%%EOF"
FILES = {"/receipt": ("영수증.do", PDF, 0), "/setup": ("영수증 보기.pdf", b"MZ\x90\x00\x03" + b"\x00" * 60 + b"PE\x00\x00", 0), "/late": ("확인서.pdf", PDF, 18), "/soon": ("증명서.pdf", PDF, 8)}


CARD = LOGIN.split("<h1")[0] + '<h1 style="margin:30px 20px">주문서</h1><form method=post action=/paid><input class=at style="top:100px" name=number aria-label="카드번호" autocomplete=off>' + "".join(
    f'<select class=at style="top:170px;width:180px;left:{left}px" name={name} aria-label="{label}"><option>선택</option>' + "".join(f"<option>{n:02}{label}</option>" for n in range(*span)) + "</select>"
    for left, name, label, span in ((20, "month", "월", (1, 13)), (220, "year", "년", (2026, 2046)))) + """<input class=at style="top:240px" name=holder aria-label="명의" autocomplete=off>
<input class=at style="top:310px" type=password name=cvc aria-label="CVC"><button class=at style="top:380px">결제하기</button></form>
<script>document.querySelectorAll('input,select').forEach(e=>e.oninput=()=>fetch('/did?'+encodeURIComponent(e.name+'='+(e.options?e.value:e.value.length))))</script>"""


ASK_CODE = LOGIN.split("<h1")[0] + """<h1 style="margin:30px 20px">2단계 인증</h1><p style="margin:0 20px">HOW</p><form method=post action=/code>
<input class=at style="top:150px" name=code placeholder=인증번호 autocomplete=off><button class=at style="top:220px">확인</button></form>"""
def asks_code(path, form):
    """로그인한 뒤 인증번호를 묻는 화면. 앱의 코드는 시험용 키로 실제로 맞춰 본다."""
    import time
    from app.totp import read_key
    if path in ("/app", "/sms"): return LOGIN.replace("action=/login", "action=/in" + path)
    if path == "/in/app": return ASK_CODE.replace("HOW", "인증 앱에 표시된 코드를 입력하세요")
    if path == "/in/sms": return ASK_CODE.replace("HOW", "010-****-5678 문자로 인증번호를 보냈습니다")
    if path != "/code": return None
    totp = read_key("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"); turn = totp.turn(time.time()); code = form.get("code", [""])[0]
    right = code in [totp.code(turn + n) for n in (-1, 0, 1)]; SEEN.append("CODE " + ("맞음" if right else "틀림"))
    return ("<!doctype html><meta charset=utf-8><title>시험 가게</title><h1>환영합니다 " + code + "</h1>") if right else ASK_CODE.replace("HOW", "인증 앱의 코드가 틀렸습니다")


class Shop(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def answer(self):
        form, page = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()), LOGIN
        if self.path.rstrip("?") in FILES:
            name, data, wait = FILES[self.path.rstrip("?")]; SEEN.append(f"GET {self.path.rstrip('?')}"); time.sleep(wait); self.send_response(200); self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        if self.path == "/pay": page = CARD
        elif self.path == "/paid" and self.command == "POST":
            one = lambda k: form.get(k, [""])[0]
            SEEN.append(f"POST /paid {len(one('number'))} {one('month')} {one('year')} {one('holder')} {len(one('cvc'))}"); page = PAID
        elif self.path == "/orders": page = ORDERS
        elif self.path == "/cart":
            if self.command == "POST": SEEN.append("POST /cart")
            page = PAY if self.command == "GET" else SHEET if SEEN.count("POST /cart") == 1 else PAID
        elif self.path == "/again":
            if self.command == "POST": SEEN.append("POST /again")
            page = PAY.replace("/cart", "/again") if self.command == "GET" else BEHIND if SEEN.count("POST /again") == 1 else PAID
        elif self.path == "/paid": SEEN.append(f"{self.command} /paid"); page = PAID
        elif self.path in ("/lost", "/stall"):  # 주문은 받고 답을 잃는다. 바로 끊거나, 답하지 않고 붙든다
            if self.command == "POST":
                SEEN.append(f"POST {self.path}"); self.close_connection = True
                if self.path == "/stall": time.sleep(150)
                self.connection.close(); return
            page = ORDER.replace("/order", self.path)
        elif self.path.startswith("/did?"): SEEN.append(unquote(self.path[5:])); page = ""
        elif self.path == "/order": page = ORDER if self.command == "GET" else f"<!doctype html><meta charset=utf-8><title>시험 가게</title><h1>주문을 받았습니다 {form.get('id', [''])[0]}</h1>"; SEEN.append(f"{self.command} /order {form.get('id', [''])[0]}")
        elif self.command == "POST" and form.get("pw") == ["synthetic-pw-wrong"]: SEEN.append("POST /login 틀림"); page = LOGIN.replace("</h1>", "</h1><p>아이디나 비밀번호가 틀렸습니다</p>", 1)
        elif self.command == "POST":
            name, word = form.get("id", [""])[0], form.get("pw", [""])[0]; SEEN.append(f"POST {self.path} {name} {len(word)}")
            page = f'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>시험 가게</title><h1>환영합니다 {name}</h1>'
        page = asks_code(self.path, form) or page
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
