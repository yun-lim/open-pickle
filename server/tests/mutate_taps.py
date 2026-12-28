"""임시: 고침을 하나씩 빼고 시험이 실패하는지 본다."""
import pathlib, re, subprocess, sys
H, W, S = (pathlib.Path("app/tools") / f for f in ("browser_handover.py", "browser_window.py", "browser_session.py"))
M = [
    ("다시 세지 않음", H, "if sent_at - handover.answered_at < REPEAT_SECONDS:", "if False:"),
    ("언제나 다시 셈", H, "if sent_at - handover.answered_at < REPEAT_SECONDS:", "if True:"),
    ("0.7초만", H, "BEHIND_SECONDS = 1.5", "BEHIND_SECONDS = 0.7"),
    ("화면을 보내기 전에 셈", H, "asyncio.get_running_loop().time(), math.inf\n", "(now := asyncio.get_running_loop().time()), now\n"),
    ("창이 또 떠도 버림", H, "early = not handover.dialogs and ", "early = "),
    ("주소를 연 표시를 안 지움", S, "            window.opening = None\n", "            pass\n"),
    ("다시 넘겨도 안 비움", H, "        session.window.reopened.clear()\n", ""),
]
for name, file, a, b in M:
    text = file.read_text()
    if text.count(a) != 1:
        print(f"== {name}: 바꾸지 못함 ({text.count(a)})", flush=True); continue
    file.write_text(text.replace(a, b))
    k = "what_follows or again_and_again or pressing_slowly or the_user_left or page_that_opened_it or dialog"
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "2", "--tb=no", "-p", "no:cacheprovider", "tests/test_browser_handover.py", "-k", k], capture_output=True, text=True).stdout
    file.write_text(text)
    failed = re.findall(r"^FAILED tests/test_browser_handover.py::(\S+)", out, re.M)
    print(f"== {name}: {'실패 ' + str(len(failed)) if failed else '!!! 통과함'} | {out.strip().splitlines()[-1]}", flush=True)
    for f in failed[:5]: print("     ", f, flush=True)
