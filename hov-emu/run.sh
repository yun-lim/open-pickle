#!/usr/bin/env bash
# run.sh [흐름…]. 에뮬레이터 하나가 떠 있을 때 네 흐름을 돌리고 out/ 에 남긴다.
# 같은 폴더에 app.apk 와, 그 APK 가 믿는 localhost 인증서 tls.pem, tls.key 가 있어야 한다.
cd "$(dirname "$0")"; mkdir -p out; PY="${PY:-python3}"
"$PY" server.py tls.pem tls.key > server.log 2>&1 & trap "kill $!" EXIT
for _ in $(seq 30); do curl -sf http://127.0.0.1:8450/log > /dev/null && break; sleep 1; done
adb wait-for-device; adb logcat -G 16M; adb install -r app.apk
timeout 900 python3 drive.py out "$@" 2>&1 | tee out/run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d | grep -c hov-smoke-token > out/token-in-log.txt; cp server.log out/
