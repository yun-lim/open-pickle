"""검토용: #187 의 막는 줄을 하나씩 없애고 이 PR 의 시험이 알아보는지 본다."""
import re
import subprocess
import sys
from pathlib import Path

S, A = Path("app/tools/browser_session.py"), Path("app/tools/addresses.py")
CUTS = {
    "로그인한 창": (S, "if window.sites or window.guarding or _is_delicate_address(element.frame.url):", "if window.guarding or _is_delicate_address(element.frame.url):"),
    "적거나 신청한 뒤": (S, "if window.sites or window.guarding or _is_delicate_address(element.frame.url):", "if window.sites or _is_delicate_address(element.frame.url):"),
    "이름 없는 버튼": (S, "if not element.label or step.action", "if step.action"),
    "확인 (첫 화면이 아닐 때)": (S, "if not window.from_home and CONSENT_BUTTON", "if False and CONSENT_BUTTON"),
    "메일 주소": (S, "if known is not None and known.was_sent(url):", "if False:"),
    "로그인한 창의 링크": (S, "elif window is not before:", "elif False:"),
    "302 로 거친 열쇠": (S, "if _is_delicate_address(request.url):", "if False:"),
    "지금 주소가 열쇠": (S, "if _is_delicate_address(page.url):", "if False:"),
    "로그인한 창을 떠난 뒤": (S, "        session.window.guard(_host(left.url))\n", ""),
    "POST 폼": (S, "if element.posts or (element.action", "if (element.action"),
    "폼의 주소": (S, "(element.action and _risky_address(element.action, logged_in=True))", "False"),
    "한 번에 여러 개": (S, "if len(plan) == 1 and self._only_picks", "if self._only_picks"),
    "돌아오면 다시 걸림": (S, "window.guarding = any(window.same_site(site, host) for site in window.guarded)", "window.guarding = False"),
    "짧은 막힘 글만": (Path("app/tools/browser_worker.py"), "if len(text) > MAX_BLOCK_CHARS:", "if False:"),
}
for name, (path, old, new) in CUTS.items():
    text = path.read_text()
    assert text.count(old) >= 1, name
    path.write_text(text.replace(old, new, 1))
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "--dist", "worksteal", "-p", "no:cacheprovider", "tests/test_browser_session.py", "tests/test_browser_login.py", "tests/test_browser_worker.py"], capture_output=True, text=True).stdout
    path.write_text(text)
    failed = sorted({re.sub(r"\[.*", "", line.split("::")[1].split(" ")[0]) for line in out.splitlines() if line.startswith("FAILED")})
    print("#### CUT", name, "|", out.strip().splitlines()[-1], "|", ", ".join(failed)[:400], flush=True)
