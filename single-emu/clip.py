"""Scratch: 영상을 올리는 동안 몇 번째 장면인지 보이고, 빼면 정말 멈추는지 본다(#223). 손가락으로 고르는 화면까지 지난다."""
from lib import *
from waits import boot, has
HOWTO = "/sdcard/Movies"


def everyone(): return nodes(True)
def words(): return [t for n in everyone() for t in (n.get("text"), n.get("content-desc")) if t]
def put(name):
    sh("rm", "-f", f"{HOWTO}/*.mp4"); sh("mkdir", "-p", HOWTO); adb("push", f"clips/{name}.mp4", f"{HOWTO}/{name}.mp4"); sh("content", "call", "--uri", "content://media/", "--method", "scan_volume", "--arg", "external_primary"); time.sleep(4)
def pick(name):
    put(name); tap("^파일 첨부$"); time.sleep(1); tap("^파일 고르기$"); time.sleep(4); n = find(f"^{name}\\.mp4", 15, True)
    if n is None: log(f"(전제) 고르는 화면에 {name}.mp4 가 있다", False, words()[:20]); sh("input", "keyevent", "4"); return False
    click(n); return True
def sent(): return len(open("got-video").read()) if os.path.exists("got-video") else 0
def videos(): return api("GET", "/conversations/conv_main/files?kind=video")["items"]
def scenes(s=None): return [int(m[1]) for x in (words() if s is None else s) if (m := re.search(r"올리는 중, 장면 (\d+)/24", x))]
def load():
    """앱과 영상을 푸는 시스템 프로세스들이 5초 동안 쓴 CPU(%)."""
    def ticks():
        found = {}
        for line in sh("for p in $(ps -A -o PID,NAME | grep -iE 'media|codec|openpickle' | while read a b; do echo $a; done); do cat /proc/$p/stat 2>/dev/null; done; true").splitlines():
            if ")" in line: head, rest = line.rsplit(")", 1); part = rest.split(); found[head] = int(part[11]) + int(part[12])
        return found
    began, a = time.monotonic(), ticks(); time.sleep(5); b = ticks(); return round(sum(v - a.get(k, 0) for k, v in b.items() if v > a.get(k, 0)) / (time.monotonic() - began), 1)


def clip():
    boot(); base = sent()
    if not pick("big"): return
    got, end = [], time.time() + 90
    while time.time() < end and len(set(got)) < 3: got += scenes()
    shot("z01-counting"); s = words(); log("영상 올리기: 몇 번째 장면인지 보이고 늘어난다", len(set(got)) >= 3 and got == sorted(got), (sorted(set(got)), s[-8:])); log("영상 올리기: 올리는 동안에는 보낼 수 없다", sent() == base and videos() == [], (sent() - base, len(videos())))
    during = load(); began = time.time(); tap("^big\\.mp4 빼기$"); gone = find("^big\\.mp4", 1) is None; shot("z02-removed"); log("영상 빼기: 칸이 바로 사라진다", gone, (round(time.time() - began, 1), seen()[-6:]))
    after = [load() for _ in range(4)]; log("영상 빼기: 휴대폰이 남은 장면을 뽑지 않는다", after[-1] < during / 4, dict(전=during, 뒤=after)); time.sleep(100); log("영상 빼기: 서버로 아무것도 가지 않는다", sent() == base and videos() == [], (sent() - base, len(videos())))
    # 다 뽑고 보내는 중에 뺀다. 서버의 답을 붙들어 둔다
    hold("video")
    if pick("walk"):
        end = time.time() + 90
        while time.time() < end and sent() == base: time.sleep(.5)
        time.sleep(1); s = words(); shot("z03-sending"); log("보내는 중: 장면 수 대신 올리는 중이라고 보인다", sent() == base + 1 and "올리는 중" in s and scenes(s) == [], (sent() - base, s[-8:])); tap("^walk\\.mp4 빼기$"); time.sleep(1); log("보내는 중에 빼기: 칸이 바로 사라진다", find("^walk\\.mp4", 1) is None, seen()[-6:])
    free("video"); time.sleep(5); api("POST", "/chat/messages", dict(text="뺀 뒤에 한 말")); find("^받은 글: 뺀 뒤에 한 말$", 20); s = seen(); log("보내는 중에 빼기: 답이 온 뒤에도 칸이 다시 생기지 않고 대화에 붙지 않는다", not has(s, "walk.mp4") and videos() == [], (len(videos()), s[-6:]))
    # 뺀 뒤 다시 고르면 끝까지 올라간다
    if pick("walk"):
        ok = find("(^|, )올림$", 90) is not None; shot("z04-ready"); tap("^전송$"); ok2 = find("영상 · 0:24", 30) is not None; time.sleep(2); v = videos(); s = seen(); shot("z05-sent"); one = v[0]["file"] if v else {}
        log("뺀 뒤 다시 고르기: 끝까지 올라가 하나만 붙는다", ok and ok2 and len(v) == 1 and len(one.get("scenes_ms", [])) == 24, (len(v), one, s[-5:]))
    # 큰 글씨
    sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4)
    if pick("big"):
        end = time.time() + 60
        while time.time() < end and not scenes(): time.sleep(.3)
        found = nodes(); shot("z06-large"); x = next((box(n) for n in found if (n.get("content-desc") or "") == "big.mp4 빼기"), None); log("글자 두 배: 장면 수와 빼기가 화면 안에 있다", x is not None and x[2] <= W and x[3] <= H, (x, seen(found)[-6:])); tap("^big\\.mp4 빼기$")
    sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3); api("POST", "/_reset")
