"""고침을 하나씩 빼고 시험이 잡는지 본다. python mutate.py <server|android> <번호|check|all>"""
import glob, os, subprocess, sys, xml.etree.ElementTree as E
D, C, G, M = "app/tools/google_drive.py", "app/connectors.py", "app/tools/google_api.py", "app/main.py"
SERVER = [
    ("역슬래시를 막지 않음", D, r'''text.replace("\\", "\\\\").replace("'", "\\'")''', r'''text.replace("'", "\\'")'''),
    ("따옴표를 막지 않음", D, r'''.replace("'", "\\'")''', ""),
    ("큰따옴표를 빼지 않음", D, '''query.replace('"', " ").split()''', "query.split()"),
    ("휴지통도 보임", D, '{condition} and trashed = false" if condition else "trashed = false"', '{condition}" if condition else "trashed = false"'),
    ("본문 찾기에 차례를 청함", D, '(("name", latest), ("fullText", ""))', '(("name", latest), ("fullText", latest))'),
    ("이름 찾기에 차례가 없음", D, '(("name", latest), ("fullText", ""))', '(("name", ""), ("fullText", ""))'),
    ("본문에서 찾은 것을 늘어놓지 않음", D, '            inner.sort(key=lambda file: str(file.get("modifiedTime")), reverse=True)\n', ""),
    ("더 있다고 알리지 않음", D, "        if more:\n            result", "        if False:\n            result"),
    ("덜 채운 쪽에서 멈춤", D, "MAX_PAGES = 3", "MAX_PAGES = 1"),
    ("바로가기를 따라가지 않음", D, "        return file\n    return {**file, \"id\"", "        return file\n    return file\n    return {**file, \"id\""),
    ("같은 파일을 두 번 보임", D, 'shown.setdefault(file["id"], _shown(file, self._redact))', 'shown.setdefault(str(len(shown)), _shown(file, self._redact))'),
    ("폴더를 가리지 않음", D, "        if mime == FOLDER:\n", "        if False:\n"),
    ("막아 둔 파일을 받음", D, '        if (file.get("capabilities") or {}).get("canDownload") is False:\n', "        if False:\n"),
    ("큰 파일을 받음", D, "        if int(file.get(\"size\") or 0) > MAX_FILE_BYTES and mime not in EXPORTS:\n", "        if False:\n"),
    ("이어 읽을 때마다 다시 받음", D, "if page != 1 and self._last is not None and", "if False and"),
    ("고친 파일을 옛 글로 읽음", D, 'self._last[:2] == (file["id"], version)', 'self._last[0] == file["id"]'),
    ("사용자만 볼 사진을 모델에 보임", D, "            received.images.clear()\n", "            pass\n"),
    ("10MB 거절을 잠시 막은 것으로 말함", D, 'if reason_of(response) == "exportSizeLimitExceeded":', "if False:"),
    ("외부 글로 보지 않음", D, "returns_untrusted=True", "returns_untrusted=False"),
    ("읽기만 해도 붙음", D, '''        text, more = read_pages(''', '''        made_files.get().append(received.info)
        text, more = read_pages('''),
    ("다섯 개가 넘어도 붙음", D, "made = room_for_file()", "made = __import__('app.tools.files', fromlist=['x']).made_files.get()"),
    ("붙인 것을 없다고 함", "app/agent.py", "(tool.returns_screen or call.name == DRIVE_ATTACH)", "tool.returns_screen"),
    ("붙인 것을 다른 일을 한 것으로 봄", "app/agent.py", "ONLY_ATTACHES = (PAGE_PHOTO, DRIVE_ATTACH)", "ONLY_ATTACHES = (PAGE_PHOTO,)"),
    ("다시 켜면 붙인 파일을 잃음", "app/resume.py", "(tool.returns_screen or outcome.name == DRIVE_ATTACH)", "tool.returns_screen"),
    ("붙이다 끊기면 다시 붙이지 않음", "app/resume.py", "running not in (*FILE_TOOLS, DRIVE_ATTACH)", "running not in FILE_TOOLS"),
    ("쪽 사이에 걸친 볼트 값이 남음", D, "read_pages(received, page, READ_MAX_CHARS, self._redact)", "read_pages(replace(received, pages=[self._redact(text) for text in received.pages]), page, READ_MAX_CHARS, lambda text: text)"),
    ("주인 이름의 볼트 값이 남음", D, "redact(_owner(file))", "_owner(file)"),
    ("이름의 빗금에서 앞을 잃음", D, '.replace("/", "-")', ""),
    ("찾은 이름의 볼트 값이 남음", D, '"name": _name(file, redact)', '"name": _name(file, str)'),
    ("읽은 파일 이름의 볼트 값이 남음", D, 'f"{_name(file, self._redact)} (', 'f"{_name(file, str)} ('),
    ("붙인 파일 이름의 볼트 값이 남음", D, 'HIDDEN.sub("○○○", _name(file, self._redact))', '_name(file, str)'),
    ("긴 이름을 자른 뒤에 가림", D, 'HIDDEN.sub("○○○", _name(file, self._redact)).replace("/", "-")', 'HIDDEN.sub("○○○", self._redact(_name(file, str)[:116])).replace("/", "-")'),
    ("파일 이름에 가린 표시가 그대로 남음", D, 'HIDDEN.sub("○○○", _name(file, self._redact))', '_name(file, self._redact)'),
    ("풀린 자모를 모으지 않음", D, 'unicodedata.normalize("NFC", str(file.get("name") or ""))', 'str(file.get("name") or "")'),
    ("쓰지 않은 낱말을 알리지 않음", D, "        if unused:\n", "        if False:\n"),
    ("점을 파일 id 로 보냄", D, ' or not file_id.strip(".")', ""),
    ("매크로가 든 문서도 붙임", D, "_about(_file_id(arguments)), read_download)", "_about(_file_id(arguments)), read_upload)"),
    ("권한이 없는 거절을 가르지 않음", G, 'if reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):', "if False:"),
    ("빠진 권한의 이름을 말하지 않음", C, ": {self.service.scopes[scope]}. 이 권한을", ". 이 권한을"),
    ("드라이브가 없으면 브리핑도 없음", M, "needed.isdisjoint(google.missing_scopes)", "not google.missing_scopes"),
    ("메일 권한이 없어도 브리핑을 만듦", M, "needed.isdisjoint(google.missing_scopes)", "True"),
    ("드라이브가 없으면 연결되지 않은 것으로 봄", C, "if scope not in record.scopes:", "if set(self.service.scopes) - set(record.scopes):"),
    ("비서가 빠진 권한을 모름", "app/tools/about.py", "                    if a.missing_scopes\n", "                    if False\n"),
]
R = "app/src/main/java/com/openpickle/app/"
ANDROID = [
    ("설정 줄이 권한 부족으로 보임", R + "ui/SettingsSheets.kt", '        onlyDriveMissing -> "드라이브 빠짐"\n', ""),
    ("나머지는 된다고 알리지 않음", R + "ui/GoogleSheet.kt", "if (google.onlyDriveMissing) {", "if (false) {"),
    ("다른 권한이 빠져도 된다고 함", R + "data/ConnectorClient.kt", "missingScopes.all {", "missingScopes.any {"),
    ("권한을 주소의 끝 이름으로 보임", R + "data/ConnectorClient.kt", '    "drive.readonly" -> "드라이브 파일 보기"\n', ""),
]
where, n = sys.argv[1], sys.argv[2]
L = SERVER if where == "server" else ANDROID
if n == "check":
    bad = [(name, open(path).read().count(a)) for name, path, a, b in L if open(path).read().count(a) != 1]
    print(len(L), "bad", bad); sys.exit(bool(bad))
if n == "all":
    for k in range(len(L)): subprocess.run([sys.executable, __file__, where, str(k)])
    sys.exit()
name, path, a, b = L[int(n)]
s = open(path).read()
changed = s.replace(a, b)
if "made_files.get().append" in b:
    changed = changed.replace("from .files import room_for_file", "from .files import made_files, room_for_file")
open(path, "w").write(changed)
log = open("mutant.log", "w")
if where == "server":
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider", "--tb=line", "tests/test_google_drive.py"], stdout=log, stderr=log)
    said = open("mutant.log").read()
    failed = [l[7:120] for l in said.splitlines() if l.startswith("FAILED")]
    broken = [l for l in said.splitlines() if l.startswith("ERROR") or "SyntaxError" in l][:3]
else:
    subprocess.run("rm -rf app/build/test-results", shell=True)
    subprocess.run(["bash", "./gradlew", "--no-daemon", ":app:testDebugUnitTest", "--tests", "*GoogleSheetTest", "--tests", "*SettingsStatusTest", "--tests", "*ConnectorClientTest"], stdout=log, stderr=log)
    failed = [c.get("name") for p in glob.glob("app/build/test-results/testDebugUnitTest/*.xml") for c in E.parse(p).getroot().iter("testcase") if c.find("failure") is not None]
    broken = [l for l in open("mutant.log") if l.startswith("e:")][:3]
print("####", "BROKEN" if broken else "CAUGHT" if failed else "MISSED", "|", name, "|", len(failed), failed[:3], broken, flush=True)
open(path, "w").write(s)
