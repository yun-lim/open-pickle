"""pytest -p rev_nofix: REV_NOFIX 에 적은 고침을 뺀 채로 돌린다. 저장소의 파일은 고치지 않는다."""
import os
from app.tools import browser_session

off = set(filter(None, os.environ.get("REV_NOFIX", "").split(",")))
if off:
    from app.tools.browser_window import Window as W

if "nested" in off:
    # 33d7a49 의 _by_page
    W._by_page = lambda self, targets: bool(targets) and all(
        t.get("openerFrameId") == t.get("openerId") for t in targets
    )

if "strangers" in off:
    sign_in = W.sign_in

    async def plain(self, *hosts):
        await sign_in(self, *hosts)
        self.strangers.clear()

    W.sign_in = plain

if "closing" in off:
    # 링크로 다른 사이트에 갈 때 남은 창을 닫지 않는다. browser_visit 은 그대로 닫는다.
    goto = browser_session.BrowserSessions._goto

    async def keep(self, key, session, url, *sources, **how):
        if sources:
            session.window.touched = True
        return await goto(self, key, session, url, *sources, **how)

    browser_session.BrowserSessions._goto = keep


def pytest_report_header(config):
    return f"rev_nofix: {sorted(off)}"
