"""Scratch: 넘겨받은 화면이 폼을 다시 보내려 할 때 '취소 / 다시 보내기' 를 폰에서 고르는지 본다(#220). 화면은 캡처가 막혀 있어 서버의 그림과 가게가 받은 주문으로 확인한다."""
from hands import *
ASK = "이 화면을 다시 열려면 앞에서 보낸 내용을 한 번 더 보내야 합니다"
NO, YES = (105, 520), (315, 520)  # 창의 두 단추(화면의 60~70% 높이)
BUTTON = (210, 145)


def asking(): return api("POST", "/_dialog")["dialogs"]
def wait_asking(want=True, t=15):
    end = time.time() + t
    while time.time() < end:
        if bool(asking()) == want: return True
        time.sleep(.4)
    return False
def orders(): return did().count("POST /cart")
def wait_orders(n, t=15):
    end = time.time() + t
    while time.time() < end and orders() != n: time.sleep(.4)
    return orders()
def settled(t=40):
    """폼을 보낸 뒤 새 그림이 늦으면(서버가 10초에 끊고 다시 그린다) 앱은 누른 것을 보내지 않는다. 다시 받을 때까지 기다린다."""
    end = time.time() + t; time.sleep(3)
    while time.time() < end:
        if not any(w in x for x in seen() for w in ("화면이 늦게 오고", "화면을 받지 못했습니다", "새 화면을 받고 있습니다")): return
        time.sleep(1)
AGES = []
def pick(where, a):
    """창의 단추를 누른다. 서버는 폰이 창을 본 지 0.7초가 지나야 받으므로 그때까지 기다린다. 2.5초 뒤에 몇 초였는지는 적어 둔다."""
    time.sleep(2.5); ages = api("POST", "/_dialog")["seen"]; AGES.append(ages); end = time.time() + 15
    while time.time() < end and not (ages and ages[0] is not None and ages[0] >= 1): time.sleep(.3); ages = api("POST", "/_dialog")["seen"]
    press(*where, a); time.sleep(1.5)


def resend():
    api("POST", "/_reset"); did(True); fresh(); launch(); find(re.escape(EMPTY)); ask("/cart"); find("^직접 확인 필요$", 40); time.sleep(1); ok = open_page(); a = area(); did(True)
    press(*BUTTON, a); n = wait_orders(1); settled(); picture("r01-sheet"); log("다시 보내기: (전제) 폼을 보내 주문서를 열었다", ok and n == 1 and asking() == [], (n, asking()))
    press(*BUTTON, a); ok = wait_asking(); picture("r02-asked"); s = seen(); log("다시 보내기: 화면이 스스로 다시 열리려 하면 먼저 묻는다", ok and has(asking(), ASK) and orders() == 1, (asking(), orders())); log("다시 보내기: 묻는 동안에도 화면이 닫히지 않는다", has(s, PAGE) and "끝났어요" in s, s[:10])
    pick((210, 300), a); log("다시 보내기: 창의 단추가 아닌 곳을 누르면 그대로 묻고 있다", len(asking()) == 1 and orders() == 1, (asking(), orders()))
    pick(NO, a); ok = wait_asking(False, 5); time.sleep(4); picture("r03-canceled"); log("취소: 주문이 늘지 않고 또 묻지 않는다", ok and orders() == 1 and asking() == [], (orders(), asking()))
    press(*BUTTON, a); ok = wait_asking(); log("취소한 뒤: 다시 누르면 다시 묻는다", ok and orders() == 1, (asking(), orders()))
    pick(YES, a); n = wait_orders(2); time.sleep(4); picture("r04-sent"); log("다시 보내기: 한 번만 더 간다", n == 2 and orders() == 2 and asking() == [], (orders(), asking()))
    tap("^끝났어요$"); ok = find("^결제를 확인했습니다$", 40) is not None; s = seen(); shot("r05-done"); log("다시 보내기: 비서가 넘어간 화면을 읽고 이어 간다", ok and waiting() == [] and orders() == 2, (s[-5:], orders()))
    # 답하지 않고 그만둔다
    did(True); ask("/cart"); find("^직접 확인 필요$", 40); time.sleep(1); open_page(); a = area(); did(True); press(*BUTTON, a); wait_orders(1); settled(); press(*BUTTON, a); ok = wait_asking(); tap("^그만두기$"); time.sleep(6); log("묻는 중에 그만두면: 보내지 않는다", ok and orders() == 1 and waiting() == [], (orders(), seen()[-5:]))
    # 묻는 중에 앱을 껐다 켠다
    did(True); ask("/cart"); find("^직접 확인 필요$", 40); time.sleep(1); open_page(); a = area(); did(True); press(*BUTTON, a); wait_orders(1); settled(); press(*BUTTON, a); ok = wait_asking(); restart(); find("^직접 확인 필요$", 30); time.sleep(1); open_page(); a = area(); time.sleep(2); still = asking(); picture("r06-reopened")
    log("묻는 중에 앱을 껐다 켜면: 다시 열어도 묻고 있고 주문은 그대로다", ok and has(still, ASK) and orders() == 1, (still, orders())); pick(YES, a); n = wait_orders(2); time.sleep(3); log("묻는 중에 앱을 껐다 켜면: 그 창에서 다시 보낼 수 있다", n == 2 and orders() == 2, orders())
    for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    # 창의 단추를 이어서 누르면 뒤의 것은 창 뒤의 결제 버튼에 떨어진다(#270). 3초 안에 끝나야 이어서 누른 것이다.
    time.sleep(5); ask("/again"); find("^직접 확인 필요$", 40); time.sleep(1); open_page(); a = area(); did(True); press(*BUTTON, a); settled(); picture("r07-behind"); press(*BUTTON, a); ok = wait_asking(); time.sleep(2.5)
    x, y = at(*NO, a); t = sh("date +%s%N; " + "; sleep .2; ".join([f"input tap {x} {y}"] * 4) + "; date +%s%N").split(); took = round((int(t[-1]) - int(t[0])) / 1e9, 2); time.sleep(6); picture("r08-behind-after")
    log("취소를 이어서 여러 번 누르면: 창만 닫히고 그 뒤의 결제는 눌리지 않는다", ok and asking() == [] and "POST /paid" not in did() and did().count("POST /again") == 1, (took, asking(), did()))
    press(*NO, a); time.sleep(4); picture("r09-paid"); log("쉬었다가 결제를 누르면: 한 번 나간다", did().count("POST /paid") == 1, did())
    for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    print("2.5초 뒤 폰이 창을 본 지 몇 초였는지:", AGES, flush=True)
    api("POST", "/_reset")
