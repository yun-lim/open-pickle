"""Scratch: 실제 서버로 받아쓰기를 에뮬레이터에서 처음부터 끝까지 써 본다."""
import io, json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E
from PIL import Image
PKG, TOKEN, OUT = "com.openpickle.app", "att-smoke-token-0123456789", sys.argv[1]
os.makedirs(OUT, exist_ok=True); R = []
def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(n): open(f"{OUT}/{n}.png", "wb").write(adb("exec-out", "screencap", "-p"))
def log(name, ok, note=""):
    R.append(dict(check=name, ok=bool(ok), note=str(note)[:900])); print("OK  " if ok else "FAIL", name, "|", str(note)[:900], flush=True)
    json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1)
def get(path, raw=False):
    q = urllib.request.Request("http://127.0.0.1:8000/api/v1" + path, headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(q, timeout=10) as r: b = r.read(); return b if raw else json.loads(b)
def nodes():
    for _ in range(8):
        sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node"))
            stuck = next((n.get("text") for n in found if "isn't responding" in (n.get("text") or "")), None)
            if stuck is None: return found
            # 느린 에뮬레이터의 다른 앱이 멈췄다는 창이다. 우리 앱이면 실패로 남긴다.
            print("dialog:", stuck, flush=True)
            if "Pickle" in stuck or "피클" in stuck: log("our app keeps responding", False, stuck)
            x, y = center(next(n for n in found if n.get("text") == "Wait")); sh("input", "tap", str(x), str(y))
        time.sleep(1)
    return []
def label(n): return n.get("text") or n.get("content-desc") or ""
def seen(): return [label(n) for n in nodes() if label(n)]
def find(pattern, t=20):
    end = time.time() + t
    while time.time() < end:
        for n in nodes():
            if re.search(pattern, n.get("text") or "") or re.search(pattern, n.get("content-desc") or ""): return n
        time.sleep(.5)
def center(n): a, b, c, d = map(int, re.findall(r"\d+", n.get("bounds"))); return (a + c) // 2, (b + d) // 2
def tap(pattern, t=20):
    n = find(pattern, t)
    if n is None: log(f"found {pattern}", False, seen()); shot("missing-" + re.sub(r"\W+", "", pattern)[:20]); return False
    x, y = center(n); sh("input", "tap", str(x), str(y)); time.sleep(1.2); return True
def say(text):
    tap("^오픈 피클에게 메시지$"); time.sleep(.6); sh("input", "text", text); time.sleep(.6); tap("^전송$"); time.sleep(.5)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4")
def messages():
    out = []
    for c in reversed(get("/conversations")["items"]): out += [m for m in get(f"/chat/messages?conversation_id={c['id']}")["items"] if m["role"] in ("user", "assistant")]
    return out
def wait_messages(n, t=25):
    end = time.time() + t
    while time.time() < end:
        m = messages()
        if len(m) >= n: return m
        time.sleep(.5)
    return messages()

def api(method, path, body=None):
    q = urllib.request.Request("http://127.0.0.1:8000/api/v1" + path, method=method, data=json.dumps(body).encode() if body else None, headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=10) as r: b = r.read(); return json.loads(b) if b else None
def start(token=TOKEN, keep=False):
    # 앱은 직접 마이크를 여는 인식기를 기기에 적어 두고 다시 켜도 기억한다. 흐름마다 처음 쓰는 폰에서 시작하려고 지운다.
    prefs = f'<map><string name="runtime_url">http://127.0.0.1:8000</string><string name="api_token">{token}</string></map>'
    sh("am", "force-stop", PKG); keep or sh("run-as", PKG, "rm", "-f", "shared_prefs/dictation.xml"); adb("shell", "-T", "run-as", PKG, "tee", "shared_prefs/connection.xml", data=prefs.encode())
    sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(4)
def fake(**extra):
    args = []
    for k, v in extra.items(): args += ["--ez", k, str(v).lower()] if isinstance(v, bool) else ["--es", k, "'" + str(v) + "'"]
    sh("am", "broadcast", "-n", "fake.voice/.Say", "-a", "fake.voice.SAY", *args); time.sleep(.4)
def heard(): return [l.split("FakeVoice:", 1)[1].strip() for l in sh("logcat", "-d", "-s", "FakeVoice").splitlines() if "FakeVoice:" in l]
def stamped():  # (하루 중 몇 초, 글)
    return [(sum(float(x) * k for x, k in zip(l.split()[1].split(":"), (3600, 60, 1))), l.split("FakeVoice:", 1)[1].strip()) for l in sh("logcat", "-d", "-s", "FakeVoice").splitlines() if "FakeVoice:" in l]
def wait_line(pattern, since, t=20):
    end = time.time() + t
    while time.time() < end:
        for l in heard()[since:]:
            if re.search(pattern, l): return l
        time.sleep(.4)
def users(): return [m["text"] for m in messages() if m["role"] == "user"]
def any_in(s, words): return any(words in x for x in s)
MIC, LISTENING, STOP, SEND, CANCEL, EMPTY = "^받아쓰기$", "듣고 있습니다", "^받아쓰기 중지$", "^전송$", "^받아쓰기 취소$", "^오픈 피클에게 메시지$"
def listen(label="ears"): n = len(heard()); tap(MIC); return wait_line(f"^{label} listen", n, 12)
def field(): return next((n.get("text") for n in nodes() if n.get("class") == "android.widget.EditText"), None)
def clear():
    """누른 자리에 커서가 남으면 뒤의 글이 지워지지 않는다. 앞뒤로 지우고, 빈 것을 볼 때까지 되풀이한다."""
    for _ in range(4):
        t = field() or ""
        if not t or t == "오픈 피클에게 메시지": return
        x, y = center(next(n for n in nodes() if n.get("class") == "android.widget.EditText")); sh("input", "tap", str(x), str(y)); time.sleep(.5); sh("input", "keyevent", "123"); [sh("input", "keyevent", *[k] * 20) for k in ("67", "112") for _ in range(len(t) // 20 + 1)]
        hide()
    log("(전제) 입력칸을 비운다", False, field())
def hide():
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1)
def now_recording(): x = sh("dumpsys", "audio"); return [l.strip()[:220] for l in x[x.find("RecordActivityMonitor"):].splitlines() if re.search(r"^\s*session:", l)]
def rec_log(): return [l.strip()[:200] for l in sh("dumpsys", "audio").splitlines() if re.search(r"rec (start|stop|update|release)", l)]
def ours(lines): return [l for l in lines if PKG in l]
def total(lines): return max([int(re.search(r"read (\d+)", l)[1]) for l in lines if re.search(r"ears read \d+", l)] + [0])
def ears(on): sh("settings", "put", "secure", "voice_recognition_service", on); time.sleep(1)
def temp_on_device(name):  # 1분 동안만 기기 안 인식기를 바꾼다
    r = sh("service", "call", "speech_recognition", "2", "i32", "1", "s16", "fake.voice", "s16", name); print("on-device:", r.strip()[:200], flush=True)
SHORT = os.environ.get("SHORT") == "1"
REAL = "com.google.android.tts/com.google.android.apps.speech.tts.googletts.service.GoogleTTSRecognitionService"

def real():
    """이 이미지의 Google 음성 인식(S25 와 같은 서비스)이 앱이 넘긴 소리를 읽는지."""
    print("tts version:", re.findall(r"versionName=\S+", sh("dumpsys", "package", "com.google.android.tts"))[:2], flush=True)
    for case, extra in (("segmented", []), ("plain", []), ("segmented on-device", ["--ez", "ondevice", "true"])):
        n = len(heard()); sh("am", "start", "-S", "-n", "fake.voice/.Probe", "--es", "case", case.split()[0], *extra); wait_line("^probe .*(closed|write failed|tts failed|tts status=-1)", n, 90); time.sleep(6); lines = [l for l in heard()[n:] if l.startswith("probe")]
        print("== probe", case); print("\n".join("   " + l[:400] for l in lines), flush=True)
        if case == "segmented": log("Google reads the pipe and transcribes Korean across 32 quiet seconds", any("segment " in l and "날씨" in l for l in lines) and any("segment " in l and "우산" in l for l in lines) and any("end of session" in l for l in lines), [l for l in lines if re.search("segment |error|results|end of session", l)])
    sh("am", "force-stop", "fake.voice")
    print("   recordings by Google:", [l for l in rec_log() if "google.android.tts" in l][-4:], flush=True)
    before = len(rec_log()); start(); tap(MIC); time.sleep(3); shot("00-real-listening"); a = now_recording(); time.sleep(32); s = seen(); b = now_recording(); shot("00-real-after-35s"); new = rec_log()[before:]
    log("the real recognizer still listens after 35 quiet seconds", any_in(s, LISTENING), s); log("only our app opened the microphone, so nothing beeps", ours(b) and not [l for l in new if "google" in l], (a, b, new[-6:]))
    sh("input", "keyevent", "3"); time.sleep(2); c = now_recording(); log("leaving the app frees the microphone (real)", not c, c); print("   log:", *[l[:240] for l in sh("logcat", "-d").splitlines() if re.search(r"SpeechRecogn|RecognitionServiceImpl|GoogleTTSRecog|SODA|Soda", l)][-60:], sep="\n      ", flush=True)

def review():
    """검토에서 나온 것: 덜 옮긴 글은 보내지 않는다, 말을 잃거나 두 번 넣지 않는다, 창 뒤에서 듣지 않는다."""
    LATE = "확인하고 보내 주세요"
    # 앱은 인식기가 직접 듣게 한 것을 기억한다. 새로 켜서 소리를 넘기는 길부터 본다.
    start(); fake(mode="silent=1"); before = users(); line = listen(); log("the review checks start with audio handed over", line and "audio=true" in line, line); fake(partial="내일 회의 취소"); tap(SEND); time.sleep(8); t = field(); s = seen(); shot("20-late"); log("send with an unfinished answer is left for the person", t == "내일 회의 취소" and users() == before and any_in(s, LATE) and not now_recording(), (t, users(), s)); fake(mode="silent=0"); hide(); tap(SEND); time.sleep(2); log("and sending it by hand works", users() == before + ["내일 회의 취소"], users())
    before = users(); fake(mode="silent=1"); listen(); fake(segment="떠나기 직전"); tap(SEND); sh("input", "keyevent", "3"); time.sleep(2); sh("am", "start", "-n", PKG + "/.MainActivity"); time.sleep(3); t = field(); s = seen(); shot("21-left-after-send"); log("leaving right after send says it was not sent", t == "떠나기 직전" and users() == before and any_in(s, LATE), (t, s)); fake(mode="silent=0"); clear(); hide()
    fake(mode="silent=1"); listen(); time.sleep(2); fake(partial="장보기 목록에 두부하고 우유"); temp_on_device("fake.voice.PhoneEars"); tap(SEND); n = len(heard()); fake(error="2"); line = wait_line("^phone-ears listen", n, 8); fake(partial="장보기"); time.sleep(8); t = field(); s = seen(); shot("22-late-on-device"); log("a late second recognizer does not shorten or send the words", line and t == "장보기 목록에 두부하고 우유" and users() == before and any_in(s, LATE), (line, t, users()[len(before):], s)); fake(mode="silent=0"); clear(); hide()
    fake(mode="silent=1"); listen(); time.sleep(2); fake(partial="장보기 목록"); temp_on_device("fake.voice.PhoneEars"); tap(SEND); n = len(heard()); fake(mode="silent=0"); fake(error="2"); line = wait_line("^phone-ears eof", n, 8); time.sleep(2); t = field(); s = seen(); shot("25-missed"); log("a second recognizer that hears nothing does not lose or send the words", line and t == "장보기 목록" and users() == before and any_in(s, LATE), (line, t, users()[len(before):], s)); clear(); hide()
    fake(mode="silent=1"); listen(); time.sleep(2); fake(partial="장보기 목록"); temp_on_device("fake.voice.PhoneEars"); tap(SEND); n = len(heard()); fake(error="2"); line = wait_line("^phone-ears listen", n, 8); fake(final="장보기 목록에 두부"); time.sleep(2.5); log("a second recognizer that finishes is sent", line and users() == before + ["장보기 목록에 두부"], (line, users()[len(before):], field())); before = users(); fake(mode="silent=0"); clear(); hide()
    listen(); time.sleep(2); fake(partial="끊겼다 이어"); n = len(heard()); fake(error="11"); line = wait_line("^ears listen", n, 6); time.sleep(1.5); again = total(heard()[n:]); fake(final="끊겼다 이어진 말"); time.sleep(1); tap(STOP); time.sleep(2.5); t = field(); log("a crashed recognizer hears it again, once", line and again >= 64_000 and t == "끊겼다 이어진 말", (line, again, t)); clear(); hide()
    fake(mode="pipe=0"); temp_on_device("fake.voice.PhoneEars"); n = len(heard()); listen(); time.sleep(1.2); fake(final="직접 들은 말"); fake(mode="pipe=1"); line = wait_line("^phone-ears listen", n, 12); time.sleep(2.5); got = stamped()[n:]; tap(STOP); time.sleep(2.5); t = field()
    began = next((at for at, l in got if l.startswith("ears listen")), 0); said = next((at for at, l in got if l.startswith("say final")), 0); reads = [(at, int(l.split()[-1]) / 32_000) for at, l in got if l.startswith("phone-ears read ")]
    extra = max([sound - (at - said) for at, sound in reads] + [-99]); log("sound from before the words it heard by itself is not played again", line and t == "직접 들은 말" and said - began > 1 and reads and extra < .5, (line, t, f"said {said - began:.1f}s after listening, replayed {extra:.1f}s from before it", [l for _, l in got])); clear(); hide()
    start(); listen(); fake(segment="설정 열기 전"); tap("^설정$"); time.sleep(1.5); r = now_recording(); shot("23-settings"); log("opening the settings frees the microphone", not r, (r, seen())); tap("^닫기$"); time.sleep(1.5); t = field(); shot("24-settings-closed"); log("and the words are in the field", t == "설정 열기 전" and users() == before, (t, seen())); clear(); hide()

def switched():
    """#126: 인식기가 바뀌어 다른 말만 들어도 앞서 받아쓴 글이 남는지."""
    start(); listen(); time.sleep(2); fake(partial="두부 사기"); temp_on_device("fake.voice.PhoneEars"); n = len(heard()); fake(error="2"); line = wait_line("^phone-ears listen", n, 8); fake(final="내일 아침에 병원 예약 전화하기"); time.sleep(1.5); tap(STOP); time.sleep(2.5); t = field(); shot("26-switched"); log("[#126] words written before the recognizer changed are kept", line and t == "두부 사기 내일 아침에 병원 예약 전화하기", (line, t)); clear(); hide()

def main():
    sh("pm", "clear", PKG); adb("reverse", "tcp:8000", "tcp:8000"); sh("run-as", PKG, "mkdir", "-p", "shared_prefs"); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG)
    sh("am", "start", "-W", "-n", "fake.voice/.Open"); sh("appops", "set", "--uid", "fake.voice", "RECORD_AUDIO", "allow"); time.sleep(1)
    ears(REAL); sh("pm", "grant", PKG, "android.permission.RECORD_AUDIO")
    try: os.environ.get("REAL") == "1" and real()
    except Exception as e: log("real part stopped", False, repr(e))
    sh("pm", "revoke", PKG, "android.permission.RECORD_AUDIO"); sh("pm", "clear-permission-flags", PKG, "android.permission.RECORD_AUDIO", "user-set", "user-fixed")
    ears("fake.voice/.Ears"); start(); shot("01-ready")
    if SHORT: sh("pm", "grant", PKG, "android.permission.RECORD_AUDIO"); review(); return
    # 거절과 허용
    tap(MIC); time.sleep(1); shot("02-permission"); tap("^Don.t allow$"); time.sleep(1.5); s = seen(); shot("03-denied"); log("a refused microphone is explained and typing still works", any_in(s, "마이크 사용을 허용해 주세요") and any_in(s, "받아쓰기"), s)
    n = len(heard()); tap(MIC); time.sleep(1); tap("^While using the app$"); line = wait_line("^ears listen", n, 10); log("audio is handed over in Korean, 16kHz mono PCM16, one session", line and "ko-KR" in line and "audio=true format=1,2,16000 segmented=android.speech.extra.AUDIO_SOURCE" in line, line)
    # 30초 조용히
    time.sleep(33); s = seen(); shot("04-quiet-33s"); got = heard()[n:]; log("33 quiet seconds: still the same session, still listening", any_in(s, LISTENING) and sum("listen lang" in l for l in got) == 1 and not any("cancel" in l for l in got), (s, got[-2:])); log("the recognizer really reads the pipe", total(got) >= 30 * 32_000, total(got)); r = now_recording(); log("our app holds the microphone", bool(ours(r)), r)
    # 조각 잇기와 중지
    n = len(heard()); fake(partial="내일 파주"); fake(segment="내일 파주 날씨"); time.sleep(3); fake(partial="알려"); fake(segment="알려 줘"); fake(partial="우산도"); tap(STOP); line = wait_line("^ears eof", n, 6); time.sleep(1.5); t = field(); shot("05-stopped"); before = users()
    log("stop joins the pieces into the field, unsent", t == "내일 파주 날씨 알려 줘 우산도" and before == [], (t, before, line)); log("stop closes the pipe and the microphone", line and not now_recording(), (line, now_recording()))
    hide(); listen(); fake(segment="챙겨"); n = len(heard()); tap(SEND); wait_line("^ears eof", n, 6); time.sleep(3); log("more dictation continues the text and send sends it", users() == ["내일 파주 날씨 알려 줘 우산도 챙겨"], users()); shot("06-sent"); log("the field is empty after sending", field() in (None, "", "오픈 피클에게 메시지"), field())
    n = len(heard()); listen(); fake(segment="바로 보내기"); fake(partial="지금"); tap(SEND); time.sleep(4); log("send sends confirmed and last words at once", users()[-1] == "바로 보내기 지금", users())
    # 취소
    before = users(); listen(); fake(segment="버릴 말"); n = len(heard()); tap(CANCEL); time.sleep(1.5); s = seen(); log("cancel throws the words away and frees the microphone", users() == before and not any_in(s, "버릴 말") and wait_line("ears (cancel|eof)", n, 3) and not now_recording(), (s, now_recording()))
    # 아무 말도 없이 중지, 대답 없는 인식기
    listen(); tap(STOP); time.sleep(2); s = seen(); shot("07-nothing"); log("stopping without words is explained", any_in(s, "말소리를 듣지 못했습니다"), s)
    fake(mode="silent=1"); listen(); fake(partial="대답 없는 인식기"); tap(STOP); time.sleep(1); shot("08-finishing"); time.sleep(6); t = field(); log("a recognizer that never answers does not hang", t == "대답 없는 인식기", t); fake(mode="silent=0"); clear()
    # 앱을 떠나기
    listen(); fake(segment="떠나기 전에"); fake(partial="한 말"); n = len(heard()); before = users(); sh("input", "keyevent", "3"); time.sleep(2); r = now_recording(); line = wait_line("ears (cancel|eof)", n, 5); log("leaving the app frees the microphone", line and not r, (line, r)); sh("am", "start", "-n", PKG + "/.MainActivity"); time.sleep(3); t = field(); shot("09-came-back"); log("coming back shows the words, unsent, not listening", t == "떠나기 전에 한 말" and users() == before and not any_in(seen(), LISTENING), (t, seen())); clear()
    # 인터넷 없음: 기기 안 한국어가 없을 때와 있을 때
    listen(); fake(partial="장보기 목록에 두부"); fake(error="2"); time.sleep(4); t = field(); s = seen(); shot("11-no-internet"); log("no internet is explained and keeps the words", any_in(s, "인터넷 연결을 확인해 주세요") and t == "장보기 목록에 두부" and not now_recording(), (t, s)); clear(); hide()
    listen(); time.sleep(3); fake(partial="처음"); n = len(heard()); temp_on_device("fake.voice.PhoneEars"); fake(error="2"); line = wait_line("^phone-ears listen", n, 10); time.sleep(1.5); got = heard()[n:]; log("no internet but Korean on the phone: goes on there and hears the beginning again", line and "audio=true" in line and total(got) >= 4 * 32_000, got)
    if line: fake(partial="처음 한 말"); fake(segment="처음 한 말부터 다시"); tap(STOP); time.sleep(2.5); t = field(); log("and the words are not doubled", t == "처음 한 말부터 다시", t)
    else: tap(CANCEL, 3)
    clear(); hide()
    # 조각을 모르는 인식기: 끝날 때마다 이어서 넘긴다
    fake(mode="segments=0"); n = len(heard()); listen(); time.sleep(2); fake(final="첫째 말"); wait_line("^ears listen", n + 6, 6); time.sleep(3); fake(error="7"); time.sleep(3); fake(final="둘째 말"); time.sleep(2); tap(STOP); time.sleep(2.5); t = field(); got = heard()[n:]; log("a recognizer without segments goes on in new sessions", t == "첫째 말 둘째 말" and sum("listen lang" in l for l in got) >= 4 and all("audio=true" in l for l in got if "listen lang" in l), (t, got)); fake(mode="segments=1"); clear(); hide()
    # 바쁜 인식기
    n = len(heard()); fake(mode="next=8"); listen(); time.sleep(2); got = heard()[n:]; log("a busy recognizer is asked again quietly", any_in(seen(), LISTENING) and sum("listen lang" in l for l in got) == 2, got); tap(CANCEL)
    fake(mode="stubborn=1,next=8"); tap(MIC); time.sleep(5); s = seen(); shot("12-busy"); log("a recognizer that stays busy is explained", any_in(s, "다른 곳에서 쓰이고 있습니다"), s); fake(mode="stubborn=0,next=0")
    # 소리를 읽지 않는 인식기: 직접 듣게 하고 이어 듣는다
    fake(mode="pipe=0"); n = len(heard()); listen(); line = wait_line("^ears listen.*audio=false", n, 12); time.sleep(1); r = now_recording(); log("a recognizer that ignores the pipe listens by itself", line and not ours(r) and any_in(seen(), LISTENING), (line, r))
    fake(rms="6"); fake(final="스스로"); time.sleep(1); fake(error="6"); time.sleep(1); fake(final="듣는 말"); time.sleep(1); fake(partial="끝"); tap(STOP); time.sleep(2); t = field(); log("and goes on joining until stopped", t == "스스로 듣는 말 끝", (t, heard()[n:])); clear(); hide()
    n = len(heard()); line = listen(); log("the next time it is asked to listen by itself at once", line and "audio=false" in line, line); tap(CANCEL)
    start(keep=True); line = listen(); log("a restarted app still asks it to listen by itself at once", line and "audio=false" in line, line); tap(CANCEL); fake(mode="pipe=1")
    review(); switched()
    # 1분 조용히
    start(); listen(); fake(segment="일 분 전에 한 말"); time.sleep(66); t = field(); s = seen(); shot("13-one-minute"); log("one quiet minute ends it, says so, keeps the words", t == "일 분 전에 한 말" and any_in(s, "1분 동안 말소리가 없어") and not now_recording(), (t, s)); clear(); hide()
    # 어두운 화면, 큰 글씨
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); start(); listen(); time.sleep(1); shot("14-dark"); tap(CANCEL); sh("cmd", "uimode", "night", "no")
    sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); start(); listen(); time.sleep(1); shot("15-large"); tap(CANCEL); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    # 인식기가 없는 폰
    packages = sorted(set(re.findall(r"packageName=(\S+)", sh("pm", "query-services", "-a", "android.speech.RecognitionService")))); [print("disable", p, sh("pm", "disable-user", "--user", "0", p).strip() or sh("pm", "uninstall", "--user", "0", p).strip(), flush=True) for p in packages]
    sh("pm", "uninstall", "fake.voice"); start(); tap(MIC); time.sleep(1.5); s = seen(); shot("16-no-recognizer"); log("a phone without a recognizer says so, no dead end", any_in(s, "음성 인식 앱이 없어") and not any_in(s, LISTENING), (s, sh("pm", "query-services", "-a", "android.speech.RecognitionService")[:200]))
try: main()
except Exception as e: log("script stopped", False, repr(e)); shot("99-stopped")
bad = [r["check"] for r in R if not r["ok"]]; print(f"TOTAL {len(R)} FAIL {len(bad)} {bad}", flush=True)
