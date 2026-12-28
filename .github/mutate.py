"""규칙을 하나씩 빼고 시험이 잡는지 본다. python mutate.py <번호>"""
import glob, os, subprocess, sys, xml.etree.ElementTree as E

UI = "app/src/main/java/com/openpickle/app/ui/"
CHAT, FIND, SKIP, LINE = UI + "ChatScreen.kt", UI + "FindScreen.kt", UI + "SkippedHistory.kt", UI + "ChatTimeline.kt"
M = [
    ("사이를 위에서 채우지 않음", SKIP, "    else -> firstVisible < at", "    else -> if (firstVisible < at) null else false"),
    ("사이를 아래에서 채우지 않음", SKIP, "    else -> firstVisible < at", "    else -> if (firstVisible < at) true else null"),
    ("빈 곳을 보이지 않음", CHAT, "skippedAfter = skipped?.after", "skippedAfter = null"),
    ("옛 글을 넣어도 앞의 자리를 바꾸지 않음", CHAT, "                olderCursor = past.olderCursor\n", ""),
    ("그린 뒤 옮기지 않음", CHAT, "        val index = drawnIndex(bubble)\n        if (!before", "        val index = rowIndex(bubble.rowKey).coerceAtLeast(0)\n        if (!before"),
    ("읽어 둔 글도 다시 부름", CHAT, "                if (bubbles.any { it.id == place.messageId }) return@withLock place.messageId\n", ""),
    ("옛 글을 읽어도 맨 아래를 따라감", CHAT, "        followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward\n        foundId", "        followLatest = true\n        foundId"),
    ("날짜 줄을 보이지 않음", CHAT, 'if (place.messageId == null) rowIndex("$DAY_KEY${bubble.id}") else -1', "-1"),
    ("알림의 답이 사이에 있어도 옛 글에 머묾", CHAT, "            if (gap != null && answer() == null) {", "            if (gap != null && answer() == null && olderCursor == \"x\") {"),
    ("승인을 알리지 않음", CHAT, "approvalWaiting = pendingApprovals.isNotEmpty()", "approvalWaiting = false"),
    ("옛 서버에서도 날짜로 가기를 보임", FIND, 'if (shared.problem != FIND_OLD_SERVER) line("date")', 'line("date")'),
    ("찾은 글을 이어 읽지 않음", FIND, "        while (!pages.ended) {", "        if (!pages.ended) {"),
    ("앞서 연 옛 글을 버리지 않음", SKIP, "if (skipped == null) bubbles else recentOnly(bubbles, skipped)", "bubbles"),
    ("채운 뒤 빈 곳의 자리를 옮기지 않음", SKIP, "skipped.copy(after = lastShown(merged, page) ?: skipped.after, newer = next)", "skipped.copy(newer = next)"),
    ("끝에 닿아도 빈 곳을 남김", SKIP, "        next == null || next == end || page.items.any { it.id == end } -> null\n", "        next == null -> null\n"),
    ("바로 앞까지 닿아도 빈 곳을 남김", SKIP, "newer == null || newer == older ||", "newer == null ||"),
    ("채우다 바로 앞까지 닿아도 빈 곳을 남김", SKIP, "next == null || next == end ||", "next == null ||"),
    ("빈 곳 뒤에 날짜를 다시 보이지 않음", LINE, "            add(ChatRow.Skipped)\n            day = null\n", "            add(ChatRow.Skipped)\n"),
    ("보일 글이 없는 쪽에서 목록을 바꿈", SKIP, "lastShown(merged, page) ?: return PastHistory(bubbles, skipped, olderCursor)", "lastShown(merged, page) ?: return PastHistory(merged, null, page.nextCursor)"),
    ("알림을 눌러도 찾기를 닫지 않음", CHAT, "        viewing = null\n        finding = false\n", "        viewing = null\n"),
    ("날짜 고르기를 닫지 않음", FIND, "onDispose { picker?.dismiss() }", "onDispose { }"),
    ("찾는 중 줄에 이름을 줌", FIND, "pages.items.isEmpty()) line(null) {", 'pages.items.isEmpty()) line("end") {'),
    ("맞은 부분의 둘레를 보이지 않음", FIND, "    var from = if (first <= SNIPPET_LEAD) 0 else first - SNIPPET_LEAD\n", "    var from = 0\n"),
    ("부르는 사이 온 카드를 보지 않음", CHAT, "if (!before.containsAll(asked())) {", "if (before.isEmpty() && asked().size > 99) {"),
    ("부르는 사이 온 직접 확인을 세지 않음", CHAT, "pendingApprovals.keys + handovers.waiting.map { it.id }", "pendingApprovals.keys"),
    ("옮기지 않은 뒤 최근 글을 따라가지 않음", CHAT, "            followLatest = following && pendingApprovals.isEmpty()\n", ""),
    ("직접 확인을 알리지 않음", CHAT, "handoverWaiting = handovers.waiting.isNotEmpty()", "handoverWaiting = false"),
    ("승인 안내를 눌러도 카드로 가지 않음", CHAT, "                pendingApprovals.keys.firstOrNull()?.let(::showCard)\n", ""),
    ("직접 확인 알림에 창을 닫지 않음", CHAT, "if (openTask == null && openApproval == null && openHandover == null)", "if (openTask == null && openApproval == null)"),
    ("승인 목록을 기다리지 않고 답으로 옮김", CHAT, "if (ready() && drawn == bubbles)", "if (drawn == bubbles)"),
]
if sys.argv[1] == "count":
    print(list(range(len(M)))); sys.exit()
name, path, a, b = M[int(sys.argv[1])]
s = open(path).read()
assert s.count(a) == 1, (name, s.count(a))
open(path, "w").write(s.replace(a, b))
log = open("mutant.log", "w")
code = subprocess.run(["bash", "./gradlew", "--no-daemon", ":app:testDebugUnitTest", "--tests", "*.ChatScreenTest", "--tests", "*.SkippedHistoryTest", "--tests", "*.FoundTextTest"], stdout=log, stderr=log).returncode
failed = [c.get("name") for p in glob.glob("app/build/test-results/testDebugUnitTest/*.xml") for c in E.parse(p).getroot().iter("testcase") if c.find("failure") is not None]
broken = [l for l in open("mutant.log") if l.startswith("e:")][:3]
verdict = "BROKEN" if broken else "CAUGHT" if failed else "MISSED"
print("####", verdict, "|", name, "|", failed[:3], broken)
sys.exit(verdict != "CAUGHT")
