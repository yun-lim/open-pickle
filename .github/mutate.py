"""고침을 하나씩 빼고 시험이 잡는지 본다. python mutate.py <server|android> <번호|check|all>"""
import glob, os, subprocess, sys, xml.etree.ElementTree as E
J, P, M = "app/jobs.py", "app/postgres_store.py", "app/store.py"
SERVER = [
    ("지운 대화의 일도 보임(메모리)", M, 'if t.kind == "background" and t.conversation_id]', 'if t.kind == "background"]'),
    ("지운 대화의 일도 보임(DB)", P, "WHERE kind = 'background' AND conversation_id IS NOT NULL", "WHERE kind = 'background'"),
    ("채팅의 답도 보임(DB)", P, "WHERE kind = 'background' AND conversation_id IS NOT NULL", "WHERE conversation_id IS NOT NULL"),
    ("기다리는 일이 밀려 빠짐(DB)", P, "ORDER BY ended, updated_at DESC LIMIT $1", "ORDER BY updated_at DESC LIMIT $1"),
    ("기다리는 일이 밀려 빠짐(메모리)", M, "        tasks.sort(key=lambda t: t.status in ended)\n", ""),
    ("보이는 차례가 없음(DB)", P, "            SELECT jobs.*, told.id AS message_id FROM jobs LEFT JOIN told ON told.task_id = jobs.id\n            ORDER BY ended, updated_at DESC\n", "            SELECT jobs.*, told.id AS message_id FROM jobs LEFT JOIN told ON told.task_id = jobs.id\n            ORDER BY updated_at\n"),
    ("툴 기록을 결과로 봄(DB)", P, "WHERE role = 'assistant' AND task_id IN (SELECT id FROM jobs)", "WHERE task_id IN (SELECT id FROM jobs)"),
    ("물어본 것을 나누지 않음", J, 'asks=(task.result or "").startswith(ASKED_HEAD)', "asks=False"),
    ("제목과 표를 한 줄로 보임", J, 'next((line for line in lines if line[0] not in "#|"), lines[0] if lines else None)', "lines[0] if lines else None"),
    ("머리 문단을 한 줄로 보임", J, '.partition("\\n\\n")[2] if', '.partition("\\n\\n")[0] if'),
    ("끝내지 못한 까닭을 보이지 않음", J, '        told = task.error or ""\n', "        pass\n"),
    ("하고 있는 일을 주지 않음", "app/main.py", "job_summary(rt.with_steps(task), message_id)", "job_summary(task, message_id)"),
]
R = "app/src/main/java/com/openpickle/app/"
SH, CL, SE, MA, CH = R + "ui/JobSheet.kt", R + "data/JobList.kt", R + "ui/SettingsSheets.kt", R + "MainActivity.kt", R + "ui/ChatScreen.kt"
ANDROID = [
    ("물어본 것을 마침으로 보임", SH, '    asks -> "물어보고 멈춤"\n', ""),
    ("스스로 다시 읽지 않음", SH, "        while (working) {\n", "        while (working && generation < 0) {\n"),
    ("읽지 못해도 하고 있는 것으로 보임", SH, "link = if (listed is JobListState.Available) LiveLink.Online else LiveLink.Connecting", "link = LiveLink.Online"),
    ("읽지 못하면 목록이 없어짐", SH, "        if (listed is JobListState.Available) state = listed\n", "        state = listed\n"),
    ("멈추지 못해도 멈추는 중으로 남음", SH, "                stopping -= job.id\n", ""),
    ("멈추는 중으로 보이지 않음", SH, "        stopping += job.id\n", ""),
    ("멈추지 못해도 알리지 않음", SH, '                notice = "멈추지 못했습니다. 다시 눌러 주세요."\n', ""),
    ("늦은 승인 카드가 답으로 되돌림", CH, "        if (openMessage == null) return@LaunchedEffect\n        returnTo = null\n", "        if (openMessage == null) return@LaunchedEffect\n"),
    ("결과의 글이 없어도 눌림", SH, "job.messageId?.let { id -> { onOpenResult(id) } }", "{ onOpenResult(job.messageId.orEmpty()) }"),
    ("알림을 눌러도 결과로 옮겨 감", MA, "            openedResult = null\n            noticesOpened++\n", "            noticesOpened++\n"),
    ("결과로 가지 않음", MA, "                                openedResult = it\n", ""),
    ("시트를 닫지 않음", MA, "                            onOpenResult = {\n                                page = null\n", "                            onOpenResult = {\n"),
    ("불러오지 못해도 알리지 않음", CH, "openFound(FoundPlace(openMessage, Instant.EPOCH))?.let { notice = it }", "openFound(FoundPlace(openMessage, Instant.EPOCH))"),
    ("한 번 가고도 비우지 않음", CH, "?.let { notice = it }\n        onMessageOpened()\n", "?.let { notice = it }\n"),
    ("옛 서버에도 줄을 보임", SE, "                        status.hasJobs = listed != JobListState.Unsupported\n", ""),
    ("모두 끝났다고 하지 않음", SE, 'else if (items.isEmpty()) "없음" else "모두 끝남"', 'else "없음"'),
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
open(path, "w").write(s.replace(a, b))
log = open("mutant.log", "w")
if where == "server":
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider", "--tb=line", "tests/test_background_jobs.py", "-k", "the_list"], stdout=log, stderr=log)
    said = open("mutant.log").read()
    failed = [l[7:110] for l in said.splitlines() if l.startswith("FAILED")]
    broken = [l for l in said.splitlines() if l.startswith("ERROR") or "SyntaxError" in l][:3]
else:
    subprocess.run("rm -rf app/build/test-results", shell=True)
    subprocess.run(["bash", "./gradlew", "--no-daemon", ":app:testDebugUnitTest", "--tests", "*JobSheetTest", "--tests", "*SettingsTest", "--tests", "*SettingsStatusTest", "--tests", "*ChatScreenTest*맡긴 일*"], stdout=log, stderr=log)
    failed = [c.get("name") for p in glob.glob("app/build/test-results/testDebugUnitTest/*.xml") for c in E.parse(p).getroot().iter("testcase") if c.find("failure") is not None]
    broken = [l for l in open("mutant.log") if l.startswith("e:")][:3]
print("####", "BROKEN" if broken else "CAUGHT" if failed else "MISSED", "|", name, "|", len(failed), failed[:3], broken, flush=True)
open(path, "w").write(s)
