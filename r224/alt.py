"""고침의 안: 한 일의 목록을 말풍선 너비로 넓히고, 그 안에서 끈 것도 채팅이 알게 한다."""
D="android/app/src/main/java/com/openpickle/app/ui/"
def edit(name,*pairs):
    s=open(D+name).read()
    for a,b in pairs:
        assert s.count(a)==1,(a,s.count(a)); s=s.replace(a,b)
    open(D+name,"w").write(s)
edit("LiveBubble.kt",("Column(modifier.height((line + 6.dp)","Column(modifier.fillMaxWidth().height((line + 6.dp)"))
edit("ChatScreen.kt",
("    val rows = remember(bubbles, skipped) {","""    // 펼친 '지금까지 한 일' 안에서 끌면 목록이 함께 움직여도 isScrollInProgress 는 그대로다.
    val dragged = remember(listState) {
        object : androidx.compose.ui.input.nestedscroll.NestedScrollConnection {
            override fun onPostScroll(
                consumed: androidx.compose.ui.geometry.Offset, available: androidx.compose.ui.geometry.Offset,
                source: androidx.compose.ui.input.nestedscroll.NestedScrollSource,
            ): androidx.compose.ui.geometry.Offset {
                if (source == androidx.compose.ui.input.nestedscroll.NestedScrollSource.UserInput && !listState.isScrollInProgress) {
                    answerWhenSent = null
                    followLatest = false
                }
                return androidx.compose.ui.geometry.Offset.Zero
            }

            override suspend fun onPostFling(consumed: androidx.compose.ui.unit.Velocity, available: androidx.compose.ui.unit.Velocity): androidx.compose.ui.unit.Velocity {
                followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward
                return androidx.compose.ui.unit.Velocity.Zero
            }
        }
    }
    val rows = remember(bubbles, skipped) {"""),
("""                .weight(1f)
                .fillMaxWidth(),
            contentPadding = PaddingValues(start = 20.dp""","""                .weight(1f)
                .fillMaxWidth()
                .then(with(androidx.compose.ui.Modifier) { nested(dragged) }),
            contentPadding = PaddingValues(start = 20.dp"""))
s=open(D+"ChatScreen.kt").read()
s=s.replace(".then(with(androidx.compose.ui.Modifier) { nested(dragged) }),",".nestedScroll(dragged),").replace("import androidx.compose.ui.Modifier\n","import androidx.compose.ui.Modifier\nimport androidx.compose.ui.input.nestedscroll.nestedScroll\n",1)
open(D+"ChatScreen.kt","w").write(s)
