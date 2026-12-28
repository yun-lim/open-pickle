import sys
base = "android/app/src/main/java/com/openpickle/app/ui/"
def put(name, start, line):
    p = base + name; s = open(p).read(); assert s.count(start) == 1, (name, start, s.count(start))
    at = s.index("{\n", s.index(start)) + 2
    open(p, "w").write(s[:at] + line + "\n" + s[at:])
put("ReplyBody.kt", "internal fun AssistantReplyText(", "    ReviewCount.body++")
put("ReplyBody.kt", "private fun ReplyTable(", "    ReviewCount.table++")
put("ChatComponents.kt", ") = ReplyMenu(onReply) {", "    ReviewCount.bubble++")
