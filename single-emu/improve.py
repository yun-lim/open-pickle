"""Scratch: 채팅에서 고쳐 달라고 한 것을 승인한 글만 밖으로 보내고, 어떻게 됐는지 알리는지 본다(#209)."""
from lib import *
from plain import onto
from waits import CARD, boot, has, pending, settle_all, wait_pending
KEY = "synthetic-improve-token-0123456789abcdef"  # serve.sh 의 시험 열쇠
TITLE, BODY = "전송 단추를 더 크게", "전송 단추가 작아 누르기 어렵다. 한 손으로 쓸 때 옆의 마이크가 자주 눌린다. 손가락으로 한 번에 누를 수 있게 커지고, 글씨를 키워도 다른 단추와 겹치지 않아야 한다. 답을 기다리는 동안에도 자리가 그대로여야 한다."
NEWS = "개선을 올렸어요"


def sent(**body): return api("POST", "/_improve", body)["sent"]
def tell(i, **body):
    q = urllib.request.Request(f"http://127.0.0.1:8000/api/v1/improvements/{i}", method="POST", data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=15) as r: return json.loads(r.read())
def wish(title=TITLE, body=BODY, kind="화면"): api("POST", "/chat/messages", dict(text=f"고쳐 줘|{kind}|{title}|{body}"))


def improve():
    boot(); sent(clear=True, answer=202); wish(); a = wait_pending(); ok = find(CARD, 15) is not None; time.sleep(2); s = seen(); shot("v01-card")
    log("개선 요청: 공개된다는 말과 종류, 제목이 카드에 보인다", ok and "개선 요청 남기기" in s and has(s, "공개 저장소에 올라가 누구나 볼 수 있음") and "화면" in s and TITLE in s, s[-16:])
    log("개선 요청: 나갈 글이 접히지 않고 끝까지 보인다", any(x == BODY for x in s if "고쳐 줘|" not in x) and not has(s, "보기"), s[-16:]); log("개선 요청: 승인하기 전에는 나가지 않는다", sent() == [], sent())
    n = onto("^승인$"); log("개선 요청: 승인 버튼까지 내려갈 수 있다", n is not None, seen()[-6:]); n is not None and click(n); ok = find("^개선 요청을 보냈습니다", 30) is not None; time.sleep(1.5); got = sent(); s = seen(); shot("v02-sent")
    one = got[0]["body"] if got else {}; log("개선 요청: 승인하면 카드의 글 그대로 한 번만 나간다", ok and len(got) == 1 and {k: one.get(k) for k in ("kind", "title", "body")} == dict(kind="화면", title=TITLE, body=BODY) and set(one) == {"id", "kind", "title", "body"} and got[0]["key"] == one["id"], got)
    if not got: return
    # 거절
    wish("둘째 요청"); wait_pending(); find(CARD, 15); time.sleep(1.5); n = onto("^거절$"); n is not None and click(n); time.sleep(5); log("개선 요청: 거절하면 나가지 않는다", len(sent()) == 1 and pending() == [], (len(sent()), seen()[-5:]))
    # 공개하면 안 되는 것
    wish("셋째 요청", "010-1234-5678 로 전화하면 답해 주세요", "기능"); ok = find("^보내지 못했습니다", 30) is not None; time.sleep(1); s = seen(); log("개선 요청: 전화번호가 들어 있으면 카드를 띄우지 않는다", ok and pending() == [] and len(sent()) == 1 and not has(s, "승인 필요"), (len(pending()), s[-5:]))
    # 어떻게 됐는지
    tell(one["id"], status="received"); time.sleep(4); log("개선 요청: 받았다는 것만으로는 알리지 않는다", not has(seen(), "말씀하신 개선"), seen()[-4:])
    home(); time.sleep(1); tell(one["id"], status="shipped", note="다음 판에 들어갑니다", pr_url="https://github.com/yun-lim/open-pickle/pull/9"); ok = wait_note(NEWS, 30); log("개선 요청: 서버에 올라가면 폰 알림이 온다", ok and TITLE in posted().get(NEWS, ""), posted())
    tap_note(NEWS, "v03-shade"); ok = find("^말씀하신 개선을 서버에 올렸습니다", 25) is not None; time.sleep(1); s = seen(); shot("v04-news"); log("개선 요청: 알림을 누르면 무엇이 올라갔는지 보인다", ok and has(s, TITLE) and has(s, "앱이 바뀌는 것이면 새 앱을 깔아야 보입니다") and has(s, "다음 판에 들어갑니다"), s[-5:])
    time.sleep(2); log("개선 요청: 열어 본 알림은 남지 않는다", NEWS not in posted(), posted())
    # 받는 쪽이 받지 않을 때
    sent(answer=400); wish("넷째 요청"); wait_pending(); find(CARD, 15); time.sleep(1.5); n = onto("^승인$"); n is not None and click(n); ok = find("보내지 못했습니다", 30) is not None; time.sleep(1); s = seen(); shot("v05-refused"); sent(answer=202); log("개선 요청: 받는 쪽이 받지 않으면 보냈다고 하지 않는다", ok and server_texts(2)[-1].startswith("보내지 못했습니다") and has(s, "받는 쪽이 받지 않아 보내지 못했습니다"), s[-6:])
    # 모양
    boot(); wish(); wait_pending(); find(CARD, 15); time.sleep(1.5); sh("cmd", "uimode", "night", "yes"); time.sleep(4); shot("v06-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); n = onto("^승인$"); found = nodes(); shot("v07-large"); b = [box(x) for w in ("거절", "승인") for x in found if x.get("text") == w]
    log("글자 두 배: 긴 카드에서도 거절과 승인이 화면 안에 있다", n is not None and len(b) == 2 and all(x[2] <= W and x[3] <= H for x in b), (b, seen(found)[-6:])); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3); settle_all()
