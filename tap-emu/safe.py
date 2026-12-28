"""최근 앱에서 다시 열 때 처음의 알림 인텐트를 다시 읽지 않는다."""
p = "android/app/src/main/java/com/openpickle/app/MainActivity.kt"
s = open(p).read(); old = "    private fun readNotice(intent: Intent) {\n"
assert s.count(old) == 1
open(p, "w").write(s.replace(old, old + "        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return\n"))
