import os, sys
here, T = os.path.dirname(os.path.abspath(__file__)), "android/app/src/test/java/com/openpickle/app/"
M = "android/app/src/main/java/com/openpickle/app/ui/"
def sub(p, a, b):
    s = open(p).read(); assert s.count(a) == 1, (p, a, s.count(a)); open(p, "w").write(s.replace(a, b))
p = T + "NoticeOverSheetTest.kt"; s = open(p).read().rstrip(); assert s.endswith("}")
open(p, "w").write(s[:-1] + open(os.path.join(here, "tests.kt")).read() + "}\n")
sub(T + "ui/ChatScreenTest.kt", "    fun disconnect() { live?.close(); live = null }\n", "    fun disconnect() { live?.close(); live = null }\n    fun loginLatch() = login!!\n    fun freeLogin() { login = null }\n    fun failLogin() { loginFails = true }\n")
how = sys.argv[1]
if how == "anytask": sub(M + "HandoverSession.kt", "else if (expected.value == taskId) expected.value = null", "else expected.value = null")
if how == "whilesending": sub(M + "LoginCards.kt", "logins.problem(login).takeIf { sending == null }", "logins.problem(login)")
if how == "gone": sub(M + "LoginCards.kt", "if (!caller.isActive && waiting.any { it.id == login.id })", "if (!caller.isActive)")
if how == "keep": sub(M + "LoginCards.kt", "        lost -= client.settings to login.id\n", "")
if how == "base":
    import subprocess
    for f in ("android/app/src/main/java/com/openpickle/app/data/LoginClient.kt", M + "HandoverSession.kt", M + "LoginCards.kt"):
        open(f, "wb").write(subprocess.check_output(["git", "show", "origin/main:" + f]))
