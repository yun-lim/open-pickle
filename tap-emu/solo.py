"""승인과 직접 확인 알림에 저마다 다른 묶음 이름을 준다. 시스템이 저절로 묶지 않는지 본다."""
p = "android/app/src/main/java/com/openpickle/app/service/PhoneNotifications.kt"
s = open(p).read(); old = "            .setGroup(group)\n            .apply"
assert s.count(old) == 1
open(p, "w").write(s.replace(old, "            .setGroup(group ?: notice.approvalId ?: notice.handoverId)\n            .apply"))
