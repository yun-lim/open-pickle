import pathlib, subprocess, re, glob, html
root = pathlib.Path("app/src/main/java/com/openpickle/app/ui")
cases = [
 ("답장 동작을 붙들기", "ChatComponents.kt", "val reply = steadyReply(onReply)", "val reply = onReply"),
 ("칸 사이 글의 높이", "ReplyBody.kt", ".size(1.dp, cellHeight)", ".size(1.dp, 1.dp)"),
 ("답장 동작의 최신 값", "ReplyQuote.kt", "({ latest?.invoke() })", "onReply"),
]
for name, file, old, new in cases:
    p = root/file; src = p.read_text()
    if src.count(old) != 1: print("MUT", name, "| 찾지 못함", src.count(old), flush=True); continue
    p.write_text(src.replace(old, new))
    subprocess.run("rm -rf app/build/test-results; bash ./gradlew --no-daemon -q :app:testDebugUnitTest --tests '*ReplyMenuTest*' --tests '*ReplyCopyTest*' --tests '*ChatScreenTest*' > /tmp/out.txt 2>&1", shell=True)
    failed = []
    for f in glob.glob("app/build/test-results/**/*.xml", recursive=True):
        failed += [html.unescape(m) for m in re.findall(r'<testcase name="([^"]*)"[^>]*>\s*<failure', open(f).read())]
    print("MUT", name, "|", len(failed), "실패:", "; ".join(failed) or open("/tmp/out.txt").read()[-300:], flush=True)
    p.write_text(src)
