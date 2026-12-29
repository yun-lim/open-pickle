"""Scratch: 볼트를 쓴 기록(#269). 실제로 로그인한 뒤 볼트에서 언제 어느 사이트에 무엇을 넣었는지 본다."""
from lib import *
from sheets import SECRET, black, has, sheet, button, to_chat
from logins import BOTH, NEED, ask, clean, items, open_sheet, write
MORE, NONE, LOST = "쓴 기록 보기", "아직 쓴 적이 없습니다", "쓴 기록을 확인하지 못했습니다"


def used(): return api("GET", "/vault/uses")["items"]
def into(): ok = tap(f"^{MORE}$") and find("^쓴 기록$", 10) is not None; time.sleep(2); return ok
def uses():
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(6); before = used()
    sheet("볼트"); ok = into(); s = seen(); log("쓴 기록: 쓴 적이 없으면 그렇다고 한다", ok and before == [] and has(s, NONE), (before, s))
    tap("^닫기$"); time.sleep(1.5); s = seen(); log("쓴 기록: 닫으면 볼트로 돌아온다", "볼트" in s and MORE in s, s); to_chat()
    ask(); find(NEED, 40); time.sleep(1); open_sheet(); write("tester", SECRET); tap(f"^{BOTH}$"); ok = find("^로그인했습니다\\.", 40) is not None; got = used()
    log("쓴 기록: (전제) 로그인한 뒤 서버에 기록이 하나 있다", ok and len(got) == 1 and got[0]["host"] == "shop.example" and sorted(got[0]["fields"]) == ["password", "username"], got)
    sheet("볼트"); ok = into(); s = seen(); dark, note = black("v01-uses-black"); log("쓴 기록: 이름, 사이트, 넣은 칸, 때가 보인다", ok and s.count("shop.example") == 2 and has(s, "로그인 ID") and has(s, "비밀번호") and "때" in s and not has(s, "확인할 수 없음"), s)
    log("쓴 기록: 넣은 값은 보이지 않고 화면은 캡처에 찍히지 않는다", not has(s, SECRET) and not has(s, "tester") and SECRET not in json.dumps(got) and "tester" not in json.dumps(got) and dark, note)
    target(1); tap("^새로고침$"); time.sleep(4); s = seen(); log("쓴 기록: 서버에 닿지 않으면 쓴 적이 없다고 하지 않는다", has(s, LOST) and not has(s, NONE), s)
    target(8000); time.sleep(3); tap("^새로고침$"); time.sleep(4); s = seen(); log("쓴 기록: 다시 이어진 뒤 새로고침하면 보인다", "shop.example" in s and not has(s, LOST), s)
    tap("^닫기$"); time.sleep(2); button("지우기", "shop.example 지우기"); time.sleep(1.2); button("지우기"); time.sleep(3); ok = items() == [] and into(); s = seen(); log("쓴 기록: 항목을 지워도 기록은 남고 '지운 항목'으로 보인다", ok and "지운 항목" in s and "shop.example" in s, s)
    to_chat(); clean()
