"""Scratch: 한 반복에 여러 번 이어서 손대고, 그때마다 카드에 적힌 것과 캘린더를 견준다."""
import random, re
import pytest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from app.tools.registry import ToolError
from .test_calendar_series import ACCOUNT, SEOUL, approve, card, connected, google, instant, shown_time  # noqa: F401
from .test_google_calendar import FakeGoogle, attach, open_link
ALWAYS = (datetime(2030, 1, 1, tzinfo=SEOUL), datetime(2041, 1, 1, tzinfo=SEOUL))
SOON = (ALWAYS[0], datetime(2038, 6, 1, tzinfo=SEOUL))
def days_of(google, sid, span=ALWAYS):
    e = google.events[ACCOUNT][sid]
    if e["status"] == "cancelled": return []
    return [x for x in google.occurrences(ACCOUNT, e, *span) if x["status"] != "cancelled"]
def when(x): return instant(x["start"]).astimezone(SEOUL)
@pytest.mark.parametrize("seed", range(1, 25))
def test_fuzz2(connected, seed):
    rnd = random.Random(seed); ok = 0; why = {}
    for n in range(40):
        google = FakeGoogle(); google.page_size = rnd.choice([3, 250]); attach(connected, google); open_link(connected, google)
        zone = ZoneInfo(rnd.choice(["Asia/Seoul", "Asia/Seoul", "UTC"]))
        begins = datetime(2037, rnd.randint(1, 6), rnd.randint(1, 28), rnd.randint(0, 22), tzinfo=zone)
        freq = rnd.choice(["DAILY", "WEEKLY", "WEEKLY", "MONTHLY"]); finite = rnd.random() < .6
        rule = f"FREQ={freq}" + (f";COUNT={rnd.randint(6, 30)}" if finite else "")
        sid = google.add("모임", begins.isoformat(), (begins + timedelta(hours=1)).isoformat(), zone=zone.key, recurrence=["RRULE:" + rule])
        log = [rule, str(begins)]
        for step in range(5):
            live = [k for k, e in google.events[ACCOUNT].items() if "recurrence" in e and days_of(google, k, SOON)]
            if not live: break
            sid = rnd.choice(live); near = days_of(google, sid, SOON)[:10]; x = rnd.choice(near); t = when(x)
            scope = rnd.choice(["this", "this", "following", "all"]); delete = rnd.random() < (.1 if scope == "all" else .4)
            far = [90, -90, 200] if scope == "this" else []
            at = (t + timedelta(days=rnd.choice([0, 0, 1, 7, -1, *far]))).replace(hour=rnd.randint(0, 23))
            args = {"event_id": x["id"], "title": "모임", "scope": scope, "start": f"{t if delete else at:%Y-%m-%dT%H:%M}"}
            others = {k: [when(e) for e in days_of(google, k)] for k in live}
            before = others.pop(sid); known = set(google.events[ACCOUNT])
            log.append((scope, delete, str(t), args["start"]))
            try: text = card(connected, "calendar_delete_event" if delete else "calendar_update_event", **args).summary
            except ToolError as e:
                key = re.sub(r"[\d()가-힣]*\([^)]*\)+", "", str(e))[:40]; why[key] = why.get(key, 0) + 1
                assert [when(e) for e in days_of(google, sid)] == before; continue
            approve(connected, "calendar_delete_event" if delete else "calendar_update_event", text, **args); ok += 1
            for e in google.events[ACCOUNT].values():
                # EXDATE 로 뺀 것 가운데 다른 날로 옮겨 둔 회차가 있으면 안 된다.
                for line in e.get("recurrence", [])[1:]:
                    out = {datetime.fromisoformat(v).replace(tzinfo=zone) for v in line.split(":")[1].split(",")}
                    alive = {instant(o["originalStartTime"]) for o in google.events[ACCOUNT].values() if o.get("recurringEventId") == e["id"] and o["status"] != "cancelled"}
                    assert not out & alive, (seed, n, log, line)
            for k, v in others.items(): assert [when(e) for e in days_of(google, k)] == v, log
            after = [when(e) for e in days_of(google, sid)]
            fresh = [k for k, e in google.events[ACCOUNT].items() if k not in known and "recurrence" in e]
            if scope == "this": continue
            if delete:
                if m := re.search(r"남는 회차: (\d+)회. 마지막은 (.*)", text): assert int(m[1]) == len(after), (seed, n, log, text)
                else: assert "전체: " in text and not after, (seed, n, log, text, after[:5])
                continue
            made = [when(e) for e in days_of(google, fresh[0])] if fresh else after
            assert f"바뀐 뒤: {shown_time(made[0])}" in text, (seed, n, log, text, [str(d) for d in made[:4]])
            if m := re.search(r"모두 (\d+)회, 마지막은 (.*?)\)\n", text + "\n"):
                assert int(m[1]) == len(made) and m[2] == shown_time(made[-1]), (seed, n, log, text, len(made), str(made[-1]))
            if fresh:
                m = re.search(r"그 앞의 (\d+)회", text); assert int(m[1]) == len(after), (seed, n, log, text, len(after))
    print("OK", ok, "거절", why); open(f"/tmp/fuzz-{seed}.txt", "w").write(f"OK {ok} 거절 {why}\n")
