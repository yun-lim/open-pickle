import sys
p = sys.argv[1] + "/android/app/src/main/java/com/openpickle/app/ui/ChatScreen.kt"
s = open(p).read()
for a, b in (
    ("import kotlinx.coroutines.delay\n", "import kotlinx.coroutines.delay\nimport kotlinx.coroutines.flow.first\n"),
    ("if (!scrolling && listState.layoutInfo.totalItemsCount > 0) {", "if (!scrolling && listState.layoutInfo.totalItemsCount > 0 && pendingApprovals.isEmpty()) {"),
    ("    var followBeforeApproval by remember { mutableStateOf(true) }\n", "    var followBeforeApproval by remember { mutableStateOf(true) }\n    var readingBeforeApproval by remember { mutableStateOf<Pair<Any, Int>?>(null) }\n"),
    ("        if (arrived && shownApprovals.isEmpty()) followBeforeApproval = followLatest\n", """        if (arrived && shownApprovals.isEmpty()) {
            followBeforeApproval = followLatest
            readingBeforeApproval = null
        }
"""),
    ("""            if (!listState.isScrollInProgress) listState.requestScrollToItem(0)
        } else if (settled && followBeforeApproval && !listState.isScrollInProgress) {
            followLatest = true
        }
""", """            // 끌거나 미끄러지는 중이면 멈춘 뒤에 카드로 간다. 건너뛰면 승인 요청이 화면 밖에서 만료된다.
            snapshotFlow { listState.isScrollInProgress }.first { !it }
            if (readingBeforeApproval == null) {
                readingBeforeApproval = listState.layoutInfo.visibleItemsInfo
                    .firstOrNull { it.key.toString().startsWith("chat:") }
                    ?.let { it.key to it.offset }
            }
            listState.requestScrollToItem(0)
        } else if (settled && followBeforeApproval) {
            followLatest = true
        } else if (settled && listState.firstVisibleItemIndex == 0) {
            readingBeforeApproval?.let { (key, offset) ->
                val index = bubbles.indexOfFirst { "chat:${it.id}" == key }
                if (index >= 0) listState.requestScrollToItem(index, -offset)
            }
        }
"""),
):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, "w").write(s)
