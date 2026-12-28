"""검토용: 답장 동작을 기억해 두면 다시 그리지 않는지 보려고 BubbleRow 한 줄만 바꿔 본다."""
p = "android/app/src/main/java/com/openpickle/app/ui/ChatComponents.kt"
s = open(p).read(); a = "AssistantReplyText(bubble.text, arriving = bubble.live?.typing == true, onReply)"
assert s.count(a) == 1
s = s.replace(a, """val latest = androidx.compose.runtime.rememberUpdatedState(onReply)
                        val reply: (() -> Unit)? = androidx.compose.runtime.remember(onReply == null) {
                            if (latest.value == null) null else ({ latest.value?.invoke(); Unit })
                        }
                        AssistantReplyText(bubble.text, arriving = bubble.live?.typing == true, reply)""")
open(p, "w").write(s)
