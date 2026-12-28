"""Scratch: 웹페이지에서 내려받은 파일이 답에 붙고 폰에서 받아지는지 본다(#215). 시험 가게의 주문 내역에서 받는다."""
import hashlib
from hands import SHOP, did
from lib import *
from papers import NO_APP, front, on_phone, raw
from waits import boot, has, pending, settle_all


def answers(): return [m for m in api("GET", "/conversations/conv_main/messages?limit=6")["items"] if m["role"] == "assistant"]
def bring(name, t=90):
    """이번 말의 답이 새로 올 때까지 기다린다. 앞 답에도 같은 글이 있어 화면의 글로는 알 수 없다."""
    before = {m["id"] for m in answers()}; api("POST", "/chat/messages", dict(text=f"받아줘 {SHOP}/orders {name}")); end = time.time() + t
    while time.time() < end and not [m for m in answers() if m["id"] not in before]: time.sleep(1)
    time.sleep(3); new = [m for m in answers() if m["id"] not in before]; return new[-1] if new else {}


def webfiles():
    boot(); did(True); m = bring("영수증"); a = m.get("attachments", []); s = seen(); shot("y01-card")
    log("웹에서 받은 파일: 승인 없이 받고 답에 하나 붙는다", [x["name"] for x in a] == ["영수증.pdf"] and pending() == [] and did() == ["GET /receipt"], (a, did(), len(pending())))
    if not a: return
    data = raw(a[0]["id"]); size = f"{(len(data) + 1023) // 1024}KB"; log("웹에서 받은 파일: (전제) 가게가 보낸 그 파일이다", data.startswith(b"%PDF") and b"Receipt 12345" in data and a[0]["mime"] == "application/pdf", (len(data), a[0]))
    log("웹에서 받은 파일: 카드에 고친 이름, 종류, 크기가 보인다", "영수증.pdf" in s and any("PDF" in x and size in x for x in s) and not has(s, "영수증.do"), (size, s[-7:]))
    log("웹에서 받은 파일: 누르기 전에는 폰에 받지 않는다", "영수증.pdf" not in on_phone(), on_phone()); tap("^영수증\\.pdf$"); note = find(NO_APP, 15) is not None; where = front(); shot("y02-opened"); phone = on_phone()
    log("웹에서 받은 파일: 누르면 서버의 것과 똑같은 파일을 받는다", (len(data), hashlib.sha256(data).hexdigest()) in phone.values(), (len(data), phone)); log("웹에서 받은 파일: 열거나, 열 앱이 없으면 그렇게 알린다", note or PKG not in where, (note, where))
    if PKG not in where: sh("input", "keyevent", "4"); time.sleep(1.5)
    tap("^영수증\\.pdf 다른 앱으로 보내기$"); time.sleep(4); s = seen(nodes(True)); shot("y03-share"); where = front(); log("웹에서 받은 파일: 다른 앱으로 보내기 창이 그 파일과 함께 뜬다", PKG not in where and has(s, "영수증"), (where, s[:10])); sh("input", "keyevent", "4"); time.sleep(2)
    restart(); ok = find("^영수증\\.pdf$", 25) is not None; log("웹에서 받은 파일: 앱을 껐다 켜도 답에 붙어 있다", ok, seen()[-5:])
    # 이름만 PDF 인 실행 파일
    did(True); m = bring("설치 파일"); s = seen(); shot("y04-refused"); log("웹에서 받은 파일: 이름만 PDF 인 실행 파일은 붙이지 않는다", did() == ["GET /setup"] and not m.get("attachments") and not has(s, "영수증 보기"), (did(), m, s[-5:]))
    # 만드는 데 오래 걸리는 파일
    did(True); m = bring("확인서 만들기", 120); s = seen(); shot("y05-late"); log("웹에서 받은 파일: 늦게 오는 파일도 다시 누르지 않고 이어서 붙인다", [x["name"] for x in m.get("attachments", [])] == ["확인서.pdf"] and did() == ["GET /late"] and "확인서.pdf" in s, (did(), m, s[-5:]))
    # 지난 글 찾기의 파일
    tap("^지난 글 찾기$"); time.sleep(3)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1)
    tap("^파일$"); ok = find("^영수증\\.pdf$", 15) is not None; s = seen(); shot("y06-find"); log("웹에서 받은 파일: 지난 글 찾기의 파일에도 있다", ok and "확인서.pdf" in s, s[:12]); sh("input", "keyevent", "4"); time.sleep(1); settle_all(); api("POST", "/_reset")
