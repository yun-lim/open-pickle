"""임시: 고침을 하나씩 빼고 시험이 실패하는지 본다."""
import pathlib, re, subprocess, sys
H = pathlib.Path("app/tools/browser_handover.py")
METRICS = '''        await cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": PIXEL_RATIO, "mobile": True},
        )
        return cdp
'''
M = [
    ("그대로", "MOVING_SECONDS = 3", "MOVING_SECONDS = 3 "),
    ("넘어가도 기다림", "                moved.set()\n", "                pass\n"),
    ("오류면 그만둠", "if gone or loop.time() > gives_up:", "if True:"),
    ("배율을 처음 한 번만 맞춤", METRICS, METRICS.replace("        await", "        if not getattr(cdp, 'was', 0):\n          cdp.was = 1\n          await", 1)),
    ("그만둔 그림을 계속 그림", "                shooting.cancel()\n", "                pass\n"),
    ("창이 보일 때도 기다리라고 함", "0 if handover.dialogs else handover.wait_ms()", "handover.wait_ms()"),
    ("언제나 0", "return math.ceil(max(0, BEHIND_SECONDS - since) * 1000)", "return 0"),
    ("다시 세지 않음", "                handover.behind_at = math.inf\n            return", "                pass\n            return"),
]
for name, a, b in M:
    text = H.read_text()
    if text.count(a) != 1:
        print(f"== {name}: 바꾸지 못함 ({text.count(a)})", flush=True); continue
    H.write_text(text.replace(a, b))
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "2", "--tb=no", "-p", "no:cacheprovider", "tests/test_browser_handover.py", "-k", "moves_on or told_how_long"], capture_output=True, text=True).stdout
    H.write_text(text)
    failed = re.findall(r"^FAILED tests/test_browser_handover.py::(\S+)", out, re.M)
    print(f"== {name}: {'실패 ' + str(len(failed)) if failed else '!!! 통과함'} | {out.strip().splitlines()[-1]}", flush=True)
    for f in failed: print("     ", f, flush=True)
