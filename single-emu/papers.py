"""Scratch: 만든 워드와 파워포인트(#188)를 파일 카드에서 받아 여는 데까지 본다. 여는 앱은 에뮬레이터에 없다."""
import hashlib, io, zipfile
from lib import *
from waits import boot, has
NO_APP, NOT_GOT = "이 파일을 열 앱이 없습니다", "파일을 받지 못했습니다"
SAVED = "cache/attachments"


def raw(i):
    q = urllib.request.Request(f"http://127.0.0.1:8000/api/v1/files/{i}", headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(q, timeout=20) as r: return r.read()
def on_phone():
    """폰에 받아 둔 파일: {이름: (크기, sha256)}. exec-out 은 빈칸이 든 이름을 스스로 묶으므로 따옴표를 넣지 않는다."""
    out = {}
    for path in sh("run-as", PKG, "find", SAVED, "-type", "f").splitlines():
        data = adb("exec-out", "run-as", PKG, "cat", path); out[path.split("/")[-1]] = (len(data), hashlib.sha256(data).hexdigest())
    return out
def words(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z: return "".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf8", "ignore")) for n in z.namelist() if re.search(r"word/document\.xml|slides/slide\d+\.xml|notesSlide\d+\.xml", n))
def front(): m = re.search(r"mCurrentFocus=Window\{\S+ \S+ (\S+)\}", sh("dumpsys", "window")); return m[1] if m else ""


def papers():
    boot()
    for k, (name, kind, said) in enumerate((("봄 나들이 회의록.docx", "워드", ("봄 나들이 준비", "2번 안건", "2400원", "도시락 고르기")), ("봄 나들이 발표.pptx", "파워포인트", ("봄 나들이 준비", "2번 안건", "2400원", "비 소식을 먼저 말한다")), ("동네 도서관 휴관일과 주차장 이용 방법을 한데 모아 견준 아주 긴 이름의 보고서 최종본.docx", "워드", ("1번 안건",))), 1):
        api("POST", "/chat/messages", dict(text=f"make|{name}")); ok = find("^" + re.escape(name) + "$", 40) is not None; time.sleep(1.5); s = seen(); shot(f"p{k}-card")
        got = [a for m in api("GET", "/conversations/conv_main/messages?limit=5")["items"] for a in m.get("attachments", []) if a["name"] == name]; log(f"파일 {k}. (전제) 서버가 {kind} 파일을 붙였다", len(got) == 1 and got[0]["mime"].endswith("wordprocessingml.document" if kind == "워드" else "presentationml.presentation"), got)
        if not got: continue
        data = raw(got[0]["id"]); size = f"{kind} · {(len(data) + 1023) // 1024}KB"; log(f"파일 {k}. 카드에 이름, 종류, 크기가 맞게 보인다", ok and name in s and size in s and got[0]["size"] == len(data), (size, s[-8:]))
        text = words(data); log(f"파일 {k}. 파일 안에 쓴 글이 모두 있다", all(w in re.sub(r"\s+", " ", text) or w in re.sub(r"\s+", "", text) or re.sub(r"\s", "", w) in re.sub(r"\s", "", text) for w in said), text[:300])
        before = on_phone(); log(f"파일 {k}. 누르기 전에는 받지 않는다", name not in before, before)
        tap("^" + re.escape(name) + "$"); note = find(NO_APP, 15) is not None; where = front(); shot(f"p{k}-opened"); phone = on_phone(); same = [v for v in phone.values() if v == (len(data), hashlib.sha256(data).hexdigest())]
        log(f"파일 {k}. 누르면 서버의 것과 똑같은 파일을 받는다", len(same) == 1, dict(server=len(data), phone=phone)); log(f"파일 {k}. 받은 이름의 확장자가 그대로다", any(n.endswith(name[-5:]) and n[:20] == name[:20] for n in phone), list(phone))
        log(f"파일 {k}. 열 앱이 없으면 그렇게 알린다", note or PKG not in where, (note, where))
        if PKG not in where: sh("input", "keyevent", "4"); time.sleep(1.5)
        tap("^" + re.escape(name) + " 다른 앱으로 보내기$"); time.sleep(4); s = seen(nodes(True)); shot(f"p{k}-share"); where = front(); log(f"파일 {k}. 다른 앱으로 보내기 창이 그 파일과 함께 뜬다", PKG not in where and any(name[:12] in x for x in s), (where, s[:12])); sh("input", "keyevent", "4"); time.sleep(2)
    # 받지 못한 때. 연결을 끊고 누른 뒤, 다시 이어 받는다
    api("POST", "/chat/messages", dict(text="make|끊긴 동안.docx")); find("^끊긴 동안\\.docx$", 40); time.sleep(1); target(1); time.sleep(1); tap("^끊긴 동안\\.docx$"); ok = find(NOT_GOT, 40) is not None; s = seen(); shot("p4-offline"); log("파일: 받지 못하면 그렇게 알리고 반쪽 파일을 남기지 않는다", ok and "끊긴 동안.docx" not in on_phone(), (s[-6:], on_phone()))
    target(8000); find("^실시간 연결됨$", 60); time.sleep(2); tap("^끊긴 동안\\.docx$"); time.sleep(5); log("파일: 다시 이어지면 받는다", "끊긴 동안.docx" in on_phone(), on_phone())
    # 찾기의 파일에도 있다
    tap("^지난 글 찾기$"); time.sleep(3)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1)
    tap("^파일$"); ok = find("^봄 나들이 회의록\\.docx$", 15) is not None; s = seen(); shot("p5-find"); log("파일: 지난 글 찾기의 파일에도 워드와 파워포인트가 있다", ok and "봄 나들이 발표.pptx" in s, s[:14]); sh("input", "keyevent", "4"); time.sleep(1)
    sh("cmd", "uimode", "night", "yes"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); shot("p6-dark-large"); sh("settings", "put", "system", "font_scale", "1.0"); sh("cmd", "uimode", "night", "no"); time.sleep(3); api("POST", "/_reset")
