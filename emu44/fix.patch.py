import sys
p = sys.argv[1] + "/android/app/src/main/java/com/openpickle/app/ui/ChatScreen.kt"
s = open(p).read()
for a, b in (
    ("if (!scrolling && listState.layoutInfo.totalItemsCount > 0) {", "if (!scrolling && listState.layoutInfo.totalItemsCount > 0 && pendingApprovals.isEmpty()) {"),
    ("            if (!listState.isScrollInProgress) listState.requestScrollToItem(0)\n", "            snapshotFlow { listState.isScrollInProgress }.first { !it }\n            listState.requestScrollToItem(0)\n"),
    ("import kotlinx.coroutines.delay\n", "import kotlinx.coroutines.delay\nimport kotlinx.coroutines.flow.first\n"),
):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, "w").write(s)
