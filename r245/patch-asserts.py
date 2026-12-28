"""r245 의 시험을 끼워 넣는다. alt 면 알림으로 연 때도 다시 여는 중으로 본다."""
import os, sys
here, T = os.path.dirname(os.path.abspath(__file__)), "android/app/src/test/java/com/openpickle/app/"
for name, extra in (("NoticeOverSheetTest.kt", "asserts.kt"), ("service/NotificationServiceTest.kt", "service.kt")):
    s = open(T + name).read().rstrip()
    assert s.endswith("}")
    open(T + name, "w").write(s[:-1] + open(os.path.join(here, extra)).read() + "}\n")
if sys.argv[1] == "alt":
    p = "android/app/src/main/java/com/openpickle/app/ui/ChatScreen.kt"
    s = open(p).read()
    a = "mutableStateOf(handovers.opening || logins.opening)"
    assert s.count(a) == 1
    open(p, "w").write(s.replace(a, "mutableStateOf(handovers.opening || logins.opening || openHandover != null || openLogin != null)"))
    s = open(p).read()
    a = """            launch { syncHistory() }
            launch { handovers.sync() }
            launch { logins.sync() }
            try {
                pendingApprovals = readSettled({ approvalEvents }) { apiClient.listPendingApprovals() }.items
                    .filter { it.status == "pending" }
                    .associateBy { it.id }
                approvalsSynced = true
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
            }
        }
        reopening = false
"""
    b = """            launch { syncHistory() }
            coroutineScope {
                launch { handovers.sync() }
                launch { logins.sync() }
                try {
                    pendingApprovals = readSettled({ approvalEvents }) { apiClient.listPendingApprovals() }.items
                        .filter { it.status == "pending" }
                        .associateBy { it.id }
                    approvalsSynced = true
                } catch (error: Exception) {
                    if (error !is IOException && error !is IllegalArgumentException) throw error
                }
            }
            reopening = false
        }
"""
    assert s.count(a) == 1
    open(p, "w").write(s.replace(a, b))
