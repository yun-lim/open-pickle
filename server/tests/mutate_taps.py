"""임시: 고침을 하나씩 빼고 시험이 실패하는지 본다."""
import pathlib, re, subprocess, sys
H, W, S = (pathlib.Path("app/tools") / f for f in ("browser_handover.py", "browser_window.py", "browser_session.py"))
M = [
    ("다시 세지 않음", H, "if sent_at - handover.answered_at < REPEAT_SECONDS:", "if False:"),
    ("언제나 다시 셈", H, "if sent_at - handover.answered_at < REPEAT_SECONDS:", "if True:"),
    ("0.7초만", H, "BEHIND_SECONDS = 1.5", "BEHIND_SECONDS = 0.7"),
    ("화면을 보내기 전에 셈", H, "asyncio.get_running_loop().time(), math.inf\n", "(now := asyncio.get_running_loop().time()), now\n"),
    ("창이 또 떠도 버림", H, "early = not handover.dialogs and ", "early = "),
    ("물을 때 누른 것을 안 지움", H, "            self.session.window.pressed_at = -math.inf\n", ""),
    ("창이 떠도 누른 것으로 침", H, "if presses and not handover.dialogs:", "if presses:"),
    ("그대로", W, "unsent: dict[str, float] = {}", "unsent: dict[str, float] = {} "),
    ("새 창이 열린 때를 모름", W, 'opened = {target["targetId"]: time.monotonic()}', "opened = {}"),
    ("쓰지 않은 답을 버림", W, "answered, form = agreed.pop(frame, meant.pop(frame, (-math.inf, None)))", "meant.pop(frame, None); answered, form = agreed.pop(frame, (-math.inf, None))"),
    ("누른 것을 돌려주지 않음", W, "self.pressed_at = max(self.pressed_at, unused)", "pass"),
    ("보낸 뒤에도 누른 것을 돌려줌", W, "            unsent.pop(frame, None)\n", ""),
    ("큰 화면이 열려도 안 닫음", W, 'if "parentId" in frame else list(asking))', 'if "parentId" in frame else [])'),
    ("프레임이 바뀌어도 안 닫음", W, 'gone(*([frame["id"]] if "parentId" in frame', 'gone(*([] if "parentId" in frame'),
    ("프레임을 지워도 안 닫음", W, 'event["reason"] == "remove" and gone', 'False and gone'),
    ("창을 닫아도 안 닫음", W, 'page.once("close", lambda _: gone(*list(asking)))', 'pass'),
    ("끊는 사이 열려도 물음", W, "            if opened.get(frame, -math.inf) != began:\n                return\n            leaves", "            leaves"),
    ("닫히는 사이 누른 것을 전함", H, "if asked or handover.dialogs:", "if handover.dialogs:"),
    ("주소를 연 표시를 안 지움", S, "            window.opening = None\n", "            pass\n"),
    ("다시 넘겨도 안 비움", H, "        session.window.reopened.clear()\n", ""),
]
for name, file, a, b in M:
    text = file.read_text()
    if text.count(a) != 1:
        print(f"== {name}: 바꾸지 못함 ({text.count(a)})", flush=True); continue
    file.write_text(text.replace(a, b))
    k = "what_follows or again_and_again or pressing_slowly or the_user_left or page_that_opened_it or dialog or around_the_question or as_the_user_agrees or as_the_user_presses or comes_late or little_later or keeps_reloading or question or was_stopped or by_itself or moved_on"
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "2", "--tb=no", "-p", "no:cacheprovider", "tests/test_browser_handover.py", "-k", k], capture_output=True, text=True).stdout
    file.write_text(text)
    failed = re.findall(r"^FAILED tests/test_browser_handover.py::(\S+)", out, re.M)
    print(f"== {name}: {'실패 ' + str(len(failed)) if failed else '!!! 통과함'} | {out.strip().splitlines()[-1]}", flush=True)
    for f in failed[:5]: print("     ", f, flush=True)
