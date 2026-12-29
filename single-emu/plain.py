"""Scratch: 승인 카드에 적히는 쉬운 말(capy/plain-card, #204). 기억 지우기와 시험 가게의 주문으로 본다."""
from lib import *
from hands import SHOP, did
from waits import CARD, boot, has, memories, pending, settle_all, wait_pending
LONG = "봄 나들이 준비물을 적어 둔 글입니다. " + "돗자리와 물, 도시락, 모자, 바람막이를 챙기고 아침 일찍 떠납니다. " * 9 + "예약은 https://example.com/spring 에서 하고 문의는 trip@example.com 으로 합니다."


def remember(text):
    for m in api("GET", "/memories")["items"]: api("DELETE", "/memories/" + m["id"])
    m = api("POST", "/memories", dict(content=text)); return f"forget|{m['id']}|{text}"
def onto(pattern, t=3):
    """카드가 화면보다 길면 내리며 찾는다."""
    for _ in range(8):
        if (n := find(pattern, t)) is not None: return n
        swipe(.6, .4)


def plain():
    boot(); order = remember("지난달 장보기 목록"); api("POST", "/chat/messages", dict(text=order)); a = wait_pending(); ok = find(CARD, 15) is not None; time.sleep(1.5); s = seen(); shot("q01-forget"); card = (a[0].get("card") or {}) if a else {}
    log("쉬운 말: (전제) 서버가 카드에 적을 말을 준다", bool(card.get("effects")) and bool(card.get("lines")), card); log("쉬운 말: 제목, 일어나는 일, 지울 기억이 보인다", ok and card.get("title") in s and "기억이 지워짐, 되돌릴 수 없음" in s and "지울 기억" in s and "지난달 장보기 목록" in s, s[-12:]); log("쉬운 말: 도구 이름과 위험도와 id 는 접혀 있다", not has(s, "memory_forget") and not has(s, "위험도") and "기억 ID" not in s and "자세히" in s, s[-12:])
    tap("^자세히$"); time.sleep(1.5); s = seen(); shot("q02-details"); log("쉬운 말: 자세히를 누르면 도구, 위험도, id 가 나온다", {"도구", "memory_forget", "위험도", "기억 ID"} <= set(s), s[-16:]); tap("^자세히$"); time.sleep(1); log("쉬운 말: 다시 누르면 접힌다", "memory_forget" not in seen(), seen()[-10:]); tap("^승인$"); time.sleep(4); log("쉬운 말: 승인하면 그 일을 한다", memories() == [] and pending() == [], (memories(), seen()[-5:]))
    # 긴 글. 메일의 내용처럼 접어도 되는 줄은 앞부분만 보인다
    boot(); api("POST", "/_mail", dict(clear=True)); order = f"보내줘|김시험|{LONG}"; api("POST", "/chat/messages", dict(text=order)); wait_pending(); find(CARD, 15); time.sleep(2); n = onto("^나머지 [\\d,]+자 보기$"); s = seen(); shot("q03-long"); shown = next((x for x in s if x.startswith("봄 나들이 준비물")), ""); hidden = next((x for x in s if x.startswith("나머지 ")), "")
    log("긴 글: 앞부분만 보이고 남은 글자 수와 가려진 링크, 메일 주소를 알린다", n is not None and has(s, "가려진 링크 1개 · 메일 주소 1개") and 0 < len(shown) < len(LONG), (len(shown), len(LONG), hidden, s[-10:])); left = int(re.sub(r"\D", "", hidden) or 0); log("긴 글: 화면 읽기 프로그램이 읽는 글과 남은 글자 수를 더하면 전체와 맞다", abs(len(shown) + left - len(LONG.strip())) <= 3, (len(shown), left, len(LONG)))
    if n is not None: click(n); time.sleep(2)
    n = onto("^접기$"); s = seen(); shot("q04-unfolded"); log("긴 글: 펼치면 끝까지 보인다", n is not None and any(x.endswith("trip@example.com 으로 합니다.") and not x.startswith("보내줘|") for x in s), s[-8:]); n = onto("^승인$"); log("긴 글: 펼친 뒤에도 승인 버튼까지 내려갈 수 있다", n is not None and box(n)[3] <= H, n is not None and box(n)); settle_all(); sent = api("POST", "/_mail", {})["sent"]; log("긴 글: 거절하면 보내지 않는다", sent == [], len(sent))
    # 지울 기억은 길어도 접지 않는다
    boot(); order = remember(LONG); api("POST", "/chat/messages", dict(text=order)); a = wait_pending(); find(CARD, 15); time.sleep(2); s = seen(); shot("q09-forget-long"); whole = any(x.strip() == LONG.strip() for x in s); n = onto("^승인$"); s += seen(); shot("q10-forget-end"); whole = whole or any(x.strip() == LONG.strip() for x in s)
    log("긴 기억: 지울 글을 접지 않고 다 보이고 승인 버튼까지 내려갈 수 있다", len(a) == 1 and whole and not has(s, "자 보기") and n is not None and box(n)[3] <= H, (len(a), whole, n is not None and box(n), s[-12:])); settle_all(); log("긴 기억: 거절하면 그대로다", memories() == [LONG.strip()], len(memories()))
    # 시험 가게의 주문
    boot(); did(True); api("POST", "/chat/messages", dict(text=f"주문해 {SHOP}/order")); a = wait_pending(1, 60); find(CARD, 20); time.sleep(2); s = seen(); shot("q05-order"); card = (a[0].get("card") or {}) if a else {}; log("주문: 사이트, 적을 말, 누를 버튼, 돈이 들 수 있다는 말이 보인다", len(a) == 1 and "shop.example" in s and has(s, "'받는 사람' 칸에 \"김시험\"") and has(s, "'결제하기'") and has(s, "돈이 들 수 있음"), (card, s[-14:]))
    log("주문: 승인하기 전에는 주문되지 않는다", not any(x.startswith("POST") for x in did()), did()); n = onto("^승인$"); click(n) if n is not None else None; ok = find("^주문했습니다|승인하신 일을 했습니다", 40) is not None; time.sleep(3); log("주문: 승인하면 카드에 적힌 대로 한다", ok and "POST /order 김시험" in did(), (did(), seen()[-6:]))
    # 승인 연습
    boot(); api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기")); wait_pending(); find(CARD, 15); time.sleep(1.5); s = seen(); shot("q06-practice"); log("승인 연습: 실제로 바뀌는 것이 없다고 보인다", "승인 연습" in s and "연습이라 실제로 바뀌는 것 없음" in s and "합성 메일 보내기" in s, s[-10:]); settle_all()
    # 모양
    api("POST", "/chat/messages", dict(text=f"보내줘|김시험|{LONG}")); wait_pending(); find(CARD, 15); sh("cmd", "uimode", "night", "yes"); time.sleep(3); bottom(); shot("q07-dark"); sh("cmd", "uimode", "night", "no"); time.sleep(2); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); bottom(); found = nodes(); shot("q08-large"); both = [box(n) for n in found if n.get("text") in ("거절", "승인")]; log("글자 두 배: 거절과 승인이 화면 안에 나란히 있다", len(both) == 2 and all(b[0] >= 0 and b[2] <= W and b[3] <= H for b in both), both); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3); settle_all(); api("POST", "/_reset")
