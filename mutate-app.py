import pathlib, subprocess, re, glob, html
root = pathlib.Path("app/src/main/java/com/openpickle/app/ui")
cases = [
 ("옮기는 중에 읽던 자리로 되돌리지 않기", "ChatScreen.kt", "going[0]?.let { VisibleRow(it, 0) } ?: rowToHold", "rowToHold"),
 ("맡긴 일의 줄을 답으로 세지 않기", "LiveAnswer.kt", "waiting && (createdAt == null || live?.job != null)", "waiting && createdAt == null"),
 ("이어진 답 뒤로 맡긴 일의 줄이 밀리지 않기", "ChatTimeline.kt", "partition { it.preparing && it.createdAt == null }", "partition { it.preparing }"),
 ("인용을 셀 때 맡긴 일 빼기", "ReplyQuote.kt", " && it.live?.job == null", ""),
]
for name, file, old, new in cases[:1]:
    p = root/file; src = p.read_text()
    if src.count(old) != 1: print("MUT", name, "| 찾지 못함", src.count(old), flush=True); continue
    p.write_text(src.replace(old, new))
    subprocess.run("rm -rf app/build/test-results; bash ./gradlew --no-daemon -q :app:testDebugUnitTest --tests '*LiveAnswerTest*' --tests '*LiveBubbleTest*' --tests '*ChatScreenTest*' > /tmp/out.txt 2>&1", shell=True)
    failed = []
    for f in glob.glob("app/build/test-results/**/*.xml", recursive=True):
        failed += [html.unescape(m) for m in re.findall(r'<testcase name="([^"]*)"[^>]*>\s*<failure', open(f).read())]
    print("MUT", name, "|", len(failed), "실패:", "; ".join(failed) or open("/tmp/out.txt").read()[-300:], flush=True)
    p.write_text(src)
