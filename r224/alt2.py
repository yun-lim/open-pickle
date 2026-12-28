"""6번이 앞 리뷰에 적은 끌기 코드를 새 머리에 되돌려 넣는다. how: alt | noreturn | nof53 | nowide"""
import sys,re
D="android/app/src/main/java/com/openpickle/app/ui/"; how=sys.argv[1]
def edit(name,*pairs):
    s=open(D+name).read()
    for a,b in pairs:
        assert s.count(a)==1,(a,s.count(a)); s=s.replace(a,b)
    open(D+name,"w").write(s)
if how=="alt":
    s=open(D+"ChatScreen.kt").read()
    a=s.index("            var before = 0 to 0\n"); b=s.index("    val rows = remember(bubbles, skipped)")
    s=s[:a]+"""            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput && !listState.isScrollInProgress) {
                    answerWhenSent = null
                    followLatest = false
                }
                return Offset.Zero
            }

            override suspend fun onPostFling(consumed: androidx.compose.ui.unit.Velocity, available: androidx.compose.ui.unit.Velocity): androidx.compose.ui.unit.Velocity {
                followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward
                return androidx.compose.ui.unit.Velocity.Zero
            }
        }
    }
"""+s[b:]
    open(D+"ChatScreen.kt","w").write(s)
elif how=="noreturn": edit("ChatScreen.kt",("                    returnTo = null\n                    answerWhenSent = null\n","                    answerWhenSent = null\n"))
elif how=="nof53": edit("ChatScreen.kt",("        followLatest = whole && shownApprovals.isEmpty()\n","        followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward\n"),("        if (whole || !hadCards) followBeforeApproval = whole\n",""))
elif how=="nowide": edit("LiveBubble.kt",("Column(modifier.fillMaxWidth().then(room))","Column(modifier.then(room))"))
elif how=="nofollow": edit("ChatScreen.kt",("                .nestedScroll(dragged),\n","                .let { it },\n"))
