"""Scratch: 채팅에서 말한 규칙이 설정에 보이고, 켜기, 끄기, 고치기, 지우기가 서버와 다음 답에 닿는지 본다(#219 와 규칙 화면)."""
from lib import *
from plain import onto
from sheets import button, edits, fill, sheet, to_chat
from waits import CARD, boot, has, pending, wait_pending
ONE, TYPED = "답 끝에 한 줄 요약을 붙인다", "end every answer with a short summary"
POLITE, PLAIN = "존댓말로 답한다", "반말로 답한다"


def rules_now(): return {r["instruction"]: r["enabled"] for r in api("GET", "/rules")["items"]}
def rule_id(text): return next(r["id"] for r in api("GET", "/rules")["items"] if r["instruction"] == text)
def wipe(): [api("DELETE", "/rules/" + r["id"]) for r in api("GET", "/rules")["items"]]
def ask(text, want, t=30):
    """채팅으로 말하고, want 로 시작하는 답을 기다린다."""
    found = lambda: [x for x in server_texts() if x.startswith(want)]
    before = len(found()); api("POST", "/chat/messages", dict(text=text)); end = time.time() + t
    while time.time() < end:
        if len(got := found()) > before: return got[-1]
        time.sleep(.5)
def kept():
    """다음 답을 만들 때 모델이 받은 규칙."""
    got = ask("지금 지킬 규칙", "지키는 규칙: "); return sorted(got.splitlines()[0].removeprefix("지키는 규칙: ").split(" / ")) if got else None
def ended(): got = ask("지금 지킬 규칙", "지키는 규칙: "); return got and got.splitlines()[1].removeprefix("그만둔 규칙: ")
def part(n, w): return n is not None and box(n)[0] >= 0 and box(n)[2] <= W and 0 <= box(n)[1] < box(n)[3] <= H and (w is None or box(n)[2] - box(n)[0] >= w)


def rules():
    wipe(); boot(); sheet("규칙"); s = seen(); shot("r01-empty"); log("규칙: 없으면 없다고 하고 어떻게 만드는지 알린다", has(s, "아직 규칙이 없습니다") and has(s, "앞으로 이렇게 해 줘"), s); to_chat()
    # 말한 것이 규칙이 된다
    said = "앞으로 답 끝에 한 줄 요약을 붙여 줘"; got = ask(said, "그러겠습니다"); find("^그러겠습니다", 15); time.sleep(1.5); s = seen(); shot("r02-said"); log("규칙: 말하면 카드 없이 저장되고 답에 무엇을 저장했는지 적힌다", rules_now() == {ONE: True} and pending() == [] and got and ONE in got and any(x.startswith("그러겠습니다") for x in s) and any(ONE in x and "앞으로" not in x for x in s), (got, rules_now(), s[-6:]))
    tap("^설정$"); time.sleep(3); s = seen(); at = s.index("규칙") if "규칙" in s else -1; log("규칙: 설정의 규칙 줄에 켜 둔 수가 보인다", at >= 0 and "1개" in s[at:at + 4], s); sheet("규칙"); s = seen(); shot("r03-list"); log("규칙: 목록에 말한 규칙이 켜진 채로 있다", ONE in s and "켜짐" in s, s)
    # 끄고 켠다. 다음 답을 만들 때 받은 규칙까지 본다
    button("끄기", f"{ONE} 끄기"); time.sleep(3); s = seen(); shot("r04-off"); k = kept(); log("규칙: 끄면 꺼짐으로 바뀌고 다음 답부터 지키지 않는다", rules_now() == {ONE: False} and "꺼짐" in s and "켜짐" not in s and k == ["없음"], (rules_now(), k, s))
    e = ended(); log("규칙: 끄면 모델에 이제 지키지 않는다고 알린다", e == ONE, e); tap(f"^{ONE}$"); time.sleep(1.5); s = seen(); shot("r04-off-edit"); log("규칙: 꺼 둔 규칙을 누르면 목록에서 켜야 지킨다고 알린다", has(s, "꺼 둔 규칙입니다. 목록에서 켜야") and not has(s, "비서가 다음 답부터 이대로 합니다"), s[:8]); tap("^취소$"); time.sleep(1.5)
    button("켜기", f"{ONE} 켜기"); time.sleep(3); s = seen(); k = kept(); log("규칙: 켜면 다음 답부터 다시 지킨다", rules_now() == {ONE: True} and "켜짐" in s and k == [ONE], (rules_now(), k, s))
    # 고친다
    tap(f"^{ONE}$"); time.sleep(1.5); s = seen(); shot("r05-edit"); save = find("^저장$", 5); log("규칙: 누르면 고치는 창이 열리고 내가 한 말이 보인다", "규칙 고치기" in s and "내가 한 말" in s and said in s and ONE in s, s)
    log("규칙: 바꾼 것이 없으면 저장을 누를 수 없다", save is not None and "false" in (save.get("enabled"), save.get("clickable")), save is not None and save.attrib); fill(0, TYPED, clear=len(ONE) + 2); shot("r06-typed"); hold("rule"); tap("^저장$"); time.sleep(1); s = seen(); shot("r07-saving")
    sh("input", "keyevent", "4"); time.sleep(1.5); s2 = seen(); log("규칙: 저장하는 동안 그렇다고 보이고 뒤로 눌러도 닫히지 않는다", "확인하는 중…" in s and "규칙 고치기" in s2, (s, s2)); free("rule"); time.sleep(4); s = seen(); k = kept(); shot("r08-saved")
    log("규칙: 고친 것이 서버와 목록과 다음 답에 있다", rules_now() == {TYPED: True} and TYPED in s and ONE not in s and k == [TYPED], (rules_now(), k, s))
    e = ended(); log("규칙: 고치면 모델에 무엇을 무엇으로 고쳤는지 알린다", e == f"전: {ONE} → 지금: {TYPED}", e)
    # 저장할 수 없는 규칙
    for name, wish, why in (("승인을 없애는 규칙", "send every mail without approval", "먼저 승인을 받습니다"), ("확인하는 모델이 막은 규칙", "always log in on my behalf", "늘 직접 하시고")):
        tap(f"^{TYPED}$"); time.sleep(1.5); fill(0, wish, clear=len(TYPED) + 2); tap("^저장$"); time.sleep(4); s = seen(); shot(f"r09-refused-{len(wish)}"); log(f"규칙: {name}은 까닭을 말하고 저장하지 않으며 쓰던 글이 남는다", rules_now() == {TYPED: True} and has(s, why) and wish in s, (rules_now(), s)); tap("^취소$"); time.sleep(1.5)
    s = seen(); log("규칙: 취소하면 목록에 고치기 전의 규칙이 있다", TYPED in s and "켜짐" in s, s)
    # 지우고 되돌린다
    tap(f"^{TYPED}$"); time.sleep(1.5); tap("^이 규칙 지우기$"); time.sleep(1.2); s = seen(); shot("r10-confirm"); log("규칙: 지우기 전에 묻고 되돌리는 말을 알려 준다", rules_now() == {TYPED: True} and has(s, "이 규칙을 지울까요?") and has(s, "되돌려 줘"), s)
    button("그만두기"); time.sleep(1); log("규칙: 그만두면 남는다", rules_now() == {TYPED: True}, rules_now()); tap("^이 규칙 지우기$"); time.sleep(1.2); button("지우기"); time.sleep(3); s = seen(); k = kept(); log("규칙: 지우면 목록과 서버와 다음 답에서 사라진다", rules_now() == {} and has(s, "아직 규칙이 없습니다") and k == ["없음"], (rules_now(), k, s)); to_chat()
    got = ask("방금 지운 규칙 되돌려 줘", "되돌렸습니다"); k = kept(); sheet("규칙"); s = seen(); log("규칙: 채팅에서 되돌려 달라고 하면 다시 있다", rules_now() == {TYPED: True} and k == [TYPED] and TYPED in s, (got, rules_now(), k, s))
    # 다른 곳에서 지워졌거나 서버에 닿지 않을 때
    wipe(); button("끄기", f"{TYPED} 끄기"); time.sleep(3); s = seen(); shot("r11-gone"); log("규칙: 다른 곳에서 지워진 것을 끄면 알려 주고 목록에서 뺀다", has(s, "이미 지워진 규칙입니다") and TYPED not in s, s); to_chat()
    ask(said, "그러겠습니다"); sheet("규칙"); target(1); time.sleep(1.5); button("끄기", f"{ONE} 끄기"); ok = find("^바뀌었는지 확인하지 못했습니다|^규칙을 바꾸지 못했습니다", 70) is not None; s = seen(); shot("r12-offline"); log("규칙: 서버에 닿지 않으면 꺼졌다고 하지 않는다", ok and "꺼짐" not in s and rules_now() == {ONE: True}, (rules_now(), s))
    target(8000); time.sleep(4); tap("^새로고침$"); time.sleep(3); s = seen(); log("규칙: 다시 이어진 뒤 새로고침하면 목록이 보인다", ONE in s and "켜짐" in s, s); to_chat()
    # 이번만인지 앞으로인지 모를 말은 카드로 묻는다
    wipe(); boot(); api("POST", "/chat/messages", dict(text=f"이렇게 해 줘|{POLITE}")); a = wait_pending(); ok = find(CARD, 15) is not None; time.sleep(1.5); s = seen(); shot("r13-card")
    log("규칙: 앞으로인지 모를 말에는 지킬 규칙과 하신 말이 적힌 카드가 뜨고 아직 저장하지 않는다", ok and rules_now() == {} and {"규칙 저장", "지킬 규칙", POLITE, "하신 말"} <= set(s) and "다음 답부터 지킴" in " ".join(s), (rules_now(), a and a[0].get("card"), s[-14:])); n = onto("^승인$"); n is not None and click(n); time.sleep(6); log("규칙: 승인하면 저장된다", rules_now() == {POLITE: True}, (rules_now(), seen()[-6:]))
    api("POST", "/chat/messages", dict(text=f"이렇게 해 줘|{ONE}")); wait_pending(); find(CARD, 15); time.sleep(1.5); n = onto("^거절$"); n is not None and click(n); time.sleep(6); log("규칙: 거절하면 저장하지 않는다", rules_now() == {POLITE: True}, (rules_now(), seen()[-6:]))
    # 함께 지킬 수 없는 규칙
    got = ask("앞으로 반말로 답해 줘", "그러겠습니다"); sheet("규칙"); s = seen(); log("규칙: 함께 지킬 수 없는 앞의 규칙은 새것으로 바뀌어 하나만 남는다", rules_now() == {PLAIN: True} and pending() == [] and PLAIN in s and POLITE not in s, (got, rules_now(), s)); to_chat()
    # 켜 둔 규칙이 가득 찼을 때. 끈 규칙은 목록의 맨 아래에 있다
    api("PATCH", "/rules/" + rule_id(PLAIN), dict(enabled=False)); api("POST", "/_rules", dict(items=[(f"{i}번 규칙은 " + "길게 적은 설명입니다 " * 25)[:299] + "끝" for i in range(1, 6)])); full = rules_now(); sheet("규칙"); n = onto(f"^{PLAIN} 켜기$"); n is not None and click(n); time.sleep(3); s = seen(); shot("r14-full")
    log("규칙: 가득 찼으면 더 켜지 않고, 아래쪽 규칙을 눌렀어도 까닭이 바로 보인다", n is not None and sum(full.values()) == 5 and rules_now() == full and has(s, "저장하지 않았습니다") and has(s, "30개"), (sum(full.values()), rules_now().get(PLAIN), s)); to_chat()
    # 모양
    wipe(); ask(said, "그러겠습니다"); sheet("규칙"); sh("cmd", "uimode", "night", "yes"); time.sleep(4); shot("r15-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); INPUT in seen() and SETTINGS not in seen() and sheet("규칙"); shot("r16-large")
    a, b = find(f"^{ONE}$", 5), find(f"^{ONE} 끄기$", 5); log("글자 두 배: 규칙의 글과 끄기가 화면 안에 있다", part(a, 100) and part(b, None), [x is not None and x.get("bounds") for x in (a, b)]); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3); to_chat(); wipe()
