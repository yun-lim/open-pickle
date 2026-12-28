"""Scratch: 시트가 닫히는 사이에 저장을 손가락으로 누른다. 앱의 애니메이션을 20배 늦춰 0.3초를 6초로 늘려 본다."""
from lib import *
from sheets import sheet, fill, to_chat
SLOW = 20


def saved(): return [m["content"] for m in api("GET", "/memories")["items"]]
def speed(n): sh("settings", "put", "global", "animator_duration_scale", str(n)); time.sleep(1.5)
def on_chat(t=3): return find("^지난 글 찾기$", t) is not None
def on_sheet():
    """닫히던 시트를 손가락이 잡아 다시 다 열린 것도 괜찮다. 저장 버튼까지 화면 안에 있어야 한다."""
    n = find("^저장$", 2); return n is not None and box(n)[3] <= H and find("^기억 추가$", 2) is not None
def editor(text):
    fresh(); launch(); find("^실시간 연결됨$", 30); sheet("기억"); tap("^추가$"); time.sleep(1); fill(0, text); return center(find("^저장$")), box(find("^기억 추가$"))[1]


def closing():
    ways = dict(바깥을_눌러=lambda top: sh("input", "tap", str(W // 2), "220"), 끌어내려=lambda top: sh("input", "swipe", str(W // 2), str(top - 45), str(W // 2), str(top + 260), "160"))
    for i, (way, start) in enumerate(ways.items()):
        text = f"while closing {i}"; (x, y), top = editor(text); hold("memory"); speed(SLOW)
        start(top); shot(f"k{i}-1-closing"); sh("input", "tap", str(x), str(y + 30)); shot(f"k{i}-2-tapped"); time.sleep(SLOW * .3 + 3); shot(f"k{i}-3-closed"); sent = text in saved(); chat, sheeted = on_chat(), on_sheet(); shown = chat or sheeted
        log(f"닫히는 시트({way}): 그사이 저장을 눌러도 빈 창이 남지 않는다", shown, dict(저장_요청이_감=sent, 채팅이_보임=chat, 시트가_다시_열림=sheeted, 화면=seen()[:8]))
        log(f"닫히는 시트({way}): 그사이 누른 저장은 받지 않는다", not sent, saved())
        free("memory"); time.sleep(3); late = on_chat() or on_sheet(); shot(f"k{i}-4-answered")
        if not late: sh("input", "keyevent", "4"); time.sleep(SLOW * .3 + 3)
        log(f"닫히는 시트({way}): 서버의 답이 온 뒤에도 채팅이나 시트가 보인다", late, dict(뒤로_누르면_풀림=on_chat())); speed(1)
    # 저장하는 동안에는 닫히지 않는다
    text = "keep open"; (x, y), top = editor(text); hold("memory"); sh("input", "tap", str(x), str(y)); time.sleep(1)
    for start in ways.values(): start(top); time.sleep(1.5)
    s = seen(); shot("k8-saving"); log("저장하는 동안에는 바깥을 누르거나 끌어내려도 닫히지 않는다", "저장 중…" in s, s); free("memory"); time.sleep(3)
    s = seen(); shot("k9-saved"); log("답이 오면 목록에 보인다", text in s and text in saved(), s); tap("^닫기$"); time.sleep(1.5); log("닫으면 설정이고 한 번 더 닫으면 채팅이다", SETTINGS in seen() and to_chat() and on_chat(), seen()[:5])
