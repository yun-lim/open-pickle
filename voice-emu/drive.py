"""Scratch: 실제 서버로 말로 묻고 소리로 듣기를 에뮬레이터에서 처음부터 끝까지 써 본다."""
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
def start(token=TOKEN):
    prefs = f'<map><string name="runtime_url">http://127.0.0.1:8000</string><string name="api_token">{token}</string></map>'
    sh("am", "force-stop", PKG); adb("shell", "-T", "run-as", PKG, "tee", "shared_prefs/connection.xml", data=prefs.encode())
    sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(4)
def fake(**extra):
    args = []
    for k, v in extra.items(): args += ["--ez", k, str(v).lower()] if isinstance(v, bool) else ["--es", k, "'" + str(v) + "'"]
    sh("am", "broadcast", "-n", "fake.voice/.Say", "-a", "fake.voice.SAY", *args); time.sleep(.4)
def heard(): return [l.split("FakeVoice:", 1)[1].strip() for l in sh("logcat", "-d", "-s", "FakeVoice").splitlines() if "FakeVoice:" in l]
def wait_line(pattern, since, t=20):
    end = time.time() + t
    while time.time() < end:
        for l in heard()[since:]:
            if re.search(pattern, l): return l
        time.sleep(.4)
def model(): return [json.loads(l) for l in open("model.log") if l.startswith("{")]
def users(): return [m["text"] for m in messages() if m["role"] == "user"]
def any_in(s, words): return any(words in x for x in s)
MIC = "^말로 입력$"
def listen(): n = len(heard()); tap(MIC); return wait_line("^listen", n, 10)
def recording(): return [l.strip()[:200] for l in sh("dumpsys", "audio").splitlines() if re.search(r"^\s*(session:|.*rec (start|stop|update|release).*src:)", l)][-6:]
def away(name):
    print("== away", name, "| top:", re.findall(r"topResumedActivity=.*", sh("dumpsys", "activity", "activities"))[:1], "| ours:", [l.strip()[:160] for l in sh("dumpsys", "activity", "activities").splitlines() if "mStopped" in l or "openpickle" in l and "state=" in l][:4], flush=True)
    print("   recording:", recording(), flush=True); print("   ops:", sh("appops", "get", PKG, "RECORD_AUDIO").strip()[:200], flush=True)
    print("   log:", [l[:220] for l in sh("logcat", "-d").splitlines() if re.search(r"SpeechRecogn|RecognitionServ", l)][-12:], flush=True)
def main():
    sh("pm", "clear", PKG); adb("reverse", "tcp:8000", "tcp:8000"); sh("run-as", PKG, "mkdir", "-p", "shared_prefs"); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG)
    sh("am", "start", "-W", "-n", "fake.voice/.Open"); sh("appops", "set", "--uid", "fake.voice", "RECORD_AUDIO", "allow"); time.sleep(1); print("appops", sh("appops", "get", "fake.voice", "RECORD_AUDIO"), flush=True)
    # 1. 이 에뮬레이터에 원래 있는 음성 인식 (조용한 마이크)
    if "null" not in sh("settings", "get", "secure", "voice_recognition_service"):
        start(); sh("pm", "grant", PKG, "android.permission.RECORD_AUDIO"); tap(MIC); time.sleep(3); shot("00-real-listening"); time.sleep(9); shot("00-real-after"); log("the phone's own recognizer ends without a crash", find("^오픈 피클에게 메시지$", 10) is not None, seen())
        start(); tap(MIC); time.sleep(1.5); before = recording(); away("real listening"); sh("input", "keyevent", "3"); time.sleep(2.5); away("real home"); after = recording(); log("leaving the app frees the real microphone", before and before != after, (before, after))
        sh("pm", "revoke", PKG, "android.permission.RECORD_AUDIO")
    sh("settings", "put", "secure", "voice_recognition_service", "fake.voice/.Ears"); time.sleep(1)
    # 원래 있는 읽어 주기 (한국어 음성이 있으면 읽고, 없으면 없다고 말해야 한다)
    sh("pm", "grant", PKG, "android.permission.RECORD_AUDIO"); start(); listen(); fake(final="날씨 알려 줘"); time.sleep(4); shot("00-real-mouth"); s = seen(); log("the phone's own voice reads or says it cannot", any_in(s, "답을 읽고 있습니다") or any_in(s, "읽지 못했습니다") or any_in(s, "음성이 없어"), s); time.sleep(25); s = seen(); log("and it ends", not any_in(s, "답을 읽고 있습니다"), s)
    sh("pm", "revoke", PKG, "android.permission.RECORD_AUDIO"); sh("pm", "clear-permission-flags", PKG, "android.permission.RECORD_AUDIO", "user-set", "user-fixed"); base = len(users())
    sh("settings", "put", "secure", "tts_default_synth", "fake.voice"); time.sleep(1)
    start(); shot("01-ready"); s = seen(); log("the microphone button is there", "말로 입력" in s, s)
    tap("^오픈 피클에게 메시지$"); sh("input", "text", "typed"); time.sleep(1); s = seen(); log("typing hides the microphone", "말로 입력" not in s, s); shot("02-typed")
    for _ in range(5): sh("input", "keyevent", "67")
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1)
    # 2. 권한
    tap(MIC); time.sleep(1); shot("03-permission"); tap("^Don.t allow$"); time.sleep(1.5); s = seen(); shot("04-denied"); log("a refused microphone is explained", any_in(s, "마이크 사용을 허용해 주세요"), s)
    n = len(heard()); tap(MIC); time.sleep(1); tap("^While using the app$"); line = wait_line("^listen", n, 10); log("allowing starts listening in Korean", line and "ko-KR" in line, line); shot("05-listening")
    # 3. 묻고 듣기
    fake(rms="8"); fake(partial="내일 파주"); time.sleep(.6); s = seen(); shot("06-partial"); log("words appear while speaking", any_in(s, "내일 파주"), s)
    fake(partial="내일 파주 날씨 알려 주고 우산이 필요한지도 말해 줘"); time.sleep(.6); shot("07-partial-long"); n = len(heard())
    fake(final="내일 파주 날씨 알려 줘"); line = wait_line("^read lang", n); time.sleep(.5); shot("08-reading"); s = seen()
    log("the question is sent as said", users()[base:] == ["내일 파주 날씨 알려 줘"], users()); log("the server knows it was spoken", model()[-1]["spoken"], model()[-1])
    log("the answer is read without links or marks", line and "내일 오후 3시에서 6시에 비가 옵니다" in line and "우산을 챙기세요" in line and "네이버 날씨에서" in line and not re.search(r"http|naver|열어 보지|[*]|☔|근거", line), line)
    log("the screen says it is reading and shows the full answer", any_in(s, "답을 읽고 있습니다") and any_in(s, "근거"), s)
    wait_line("^read end", n, 15); listen(); n = len(heard()); fake(final="길게 말해 줘"); wait_line("^read lang", n); n = len(heard()); tap("^멈추기$"); line = wait_line("hush|stopped=true", n, 6); s = seen(); log("reading stops at once", line and not any_in(s, "답을 읽고 있습니다"), (line, s[-6:])); tap("^새 대화$"); time.sleep(1)
    # 4. 끝까지 읽으면 줄이 사라진다
    listen(); n = len(heard()); fake(final="고마워"); line = wait_line("^read end stopped=false", n, 30); time.sleep(2); s = seen(); log("the reading line goes away at the end", line and not any_in(s, "답을 읽고 있습니다"), (line, s))
    # 5. 먼저 보내기, 취소
    listen(); fake(partial="천천히 답해 줘"); n = len(heard()); tap("^말을 마치고 보내기$"); wait_line("^stop", n, 5); time.sleep(2); log("the button sends what was heard", users()[-1] == "천천히 답해 줘", users()); shot("09-waiting"); line = wait_line("^read lang", n, 25); log("a slow answer is read too", line and "네, 알겠습니다" in line, line)
    before = users(); listen(); fake(partial="보내면 안 되는 말"); tap("^듣기 취소$"); time.sleep(1.5); s = seen(); log("cancel throws the words away", users() == before and not any_in(s, "보내면 안 되는 말") and "말로 입력" in s, (users(), s))
    fake(silent=True); listen(); fake(partial="대답 없는 인식기"); tap("^말을 마치고 보내기$"); time.sleep(8); log("a recognizer that never answers does not hang", users()[-1] == "대답 없는 인식기", users()); fake(silent=False)
    # 6. 못 들었을 때
    before = users(); listen(); fake(error="7"); time.sleep(1.5); s = seen(); shot("10-not-heard"); log("silence is explained", any_in(s, "말소리를 듣지 못했습니다") and users() == before, s)
    listen(); fake(partial="장보기 목록에 두부"); fake(error="2"); time.sleep(1.5); s = seen(); shot("11-network"); log("a lost connection keeps the words", any_in(s, "인터넷 연결을 확인해 주세요") and any_in(s, "장보기 목록에 두부") and users() == before, s)
    tap("^전송$"); time.sleep(3); log("kept words are sent as typed", users()[-1] == "장보기 목록에 두부" and not model()[-1]["spoken"], (users()[-1], model()[-1]))
    # 7. 글로 물으면 읽지 않는다
    n = len(heard()); say("weather"); time.sleep(5); log("a typed question is not read aloud", not [l for l in heard()[n:] if l.startswith("read")] and not model()[-1]["spoken"], heard()[n:])
    # 8. 승인
    listen(); n = len(heard()); fake(final="!demo-approval 회비 보내기"); line = wait_line("^read lang", n); time.sleep(1); shot("12-approval"); log("an approval is announced, not decided", line and "승인이 필요합니다" in line and len(get("/approvals")["items"]) == 1, line)
    n = len(heard()); tap("^승인$"); time.sleep(1.5)
    line = wait_line("^read lang", n, 15); shot("13-approved"); log("the result after approving is read", line and "실행했습니다" in line, (line, seen()))
    # 8-1. 도는 툴 한 줄과 승인 카드의 단계 (#91)
    tap("^새 대화$"); time.sleep(1); listen(); fake(final="지금 몇 시인지 찾아봐"); line = find("^지금 .", 12); shot("20-progress"); log("a running tool is shown in one line", line is not None, (label(line) if line is not None else None, seen())); time.sleep(10); s = seen(); shot("21-progress-done"); log("the line goes away with the answer", not any(x.startswith("지금 ") and "찾아봐" not in x for x in s) and any_in(s, "네, 알겠습니다"), s)
    tap("^새 대화$"); time.sleep(1); listen(); fake(final="실패하게 찾아봐"); find("^지금 .", 12); time.sleep(13); s = seen(); shot("22-progress-failed"); log("the line goes away on failure", not any(re.match("^지금 ", x) for x in s), s)
    tap("^새 대화$"); time.sleep(1); listen(); n = len(heard()); fake(final="식당 예약해 줘"); wait_line("^read lang", n); time.sleep(1.5); s = seen(); shot("23-steps"); log("steps are lines a person can read", all(any_in(s, w) for w in ("'이름' 칸에 \"홍길동\" 입력", "'비밀번호' 칸에 볼트의 '네이버' 비밀번호 입력", "'인원'에서 \"2명\" 고르기", "'개인정보 동의' 체크", "'예약하기' 누르기")), s); tap("^거절$"); time.sleep(2); s = seen(); shot("24-rejected"); log("a refusal is explained", any_in(s, "거절") or any_in(s, "멈췄습니다"), s)
    tap("^새 대화$"); time.sleep(1); listen(); n = len(heard()); fake(final="낯선 예약해 줘"); wait_line("^read lang", n); time.sleep(1.5); s = seen(); shot("25-steps-unknown"); log("an unknown step shows everything as before", any_in(s, "drag") and any_in(s, "홍길동") and any_in(s, "예약하기"), s); tap("^거절$"); time.sleep(2)
    # 9. 긴 답, 말 끊고 다시 묻기, 화면을 떠나기
    tap("^새 대화$"); time.sleep(1); listen(); n = len(heard()); fake(final="길게 말해 줘"); wait_line("^read lang", n); time.sleep(1); n = len(heard()); line = listen(); log("speaking again interrupts the reading", line and wait_line("hush|stopped=true", n, 5), heard()[n:])
    before = users(); n = len(heard()); sh("input", "keyevent", "3"); time.sleep(2); away("fake"); log("leaving the app stops listening", wait_line("^cancel", n, 5), heard()[n:]); sh("am", "start", "-n", PKG + "/.MainActivity"); time.sleep(3); print("after coming back", heard()[n:], flush=True); s = seen(); log("coming back shows the normal input", "말로 입력" in s and users() == before, s)
    # 10. 새 대화로 가면 앞 대화의 답을 읽지 않는다
    listen(); n = len(heard()); fake(final="천천히 날씨 알려 줘"); time.sleep(1); tap("^새 대화$"); time.sleep(9); log("an answer to a left conversation is not read", not [l for l in heard()[n:] if l.startswith("read")], heard()[n:])
    # 11. 한국어 음성이 없는 폰
    fake(korean=False); start(); listen(); fake(final="날씨 알려 줘"); time.sleep(5); s = seen(); shot("14-no-korean"); log("a phone without a Korean voice says so and still answers", any_in(s, "한국어로 읽어 주는 음성이 없어") and any_in(s, "우산을 챙기세요"), s); fake(korean=True)
    # 12. 어두운 화면, 큰 글씨
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); start(); listen(); fake(rms="9"); fake(partial="어두운 화면에서도 잘 보이는지 확인하는 조금 긴 문장입니다"); time.sleep(.5); shot("15-dark-listening"); n = len(heard()); fake(final="날씨 알려 줘"); wait_line("^read lang", n); time.sleep(.5); shot("16-dark-reading"); sh("cmd", "uimode", "night", "no")
    sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); start(); shot("17-large"); listen(); fake(partial="큰 글씨에서도 잘 보이는지 확인하는 조금 긴 문장입니다"); time.sleep(.5); shot("18-large-listening"); tap("^듣기 취소$"); sh("settings", "put", "system", "font_scale", "1.0")
try: main()
except Exception as e: log("script stopped", False, repr(e)); shot("99-stopped"); raise
