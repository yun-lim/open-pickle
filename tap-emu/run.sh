#!/usr/bin/env bash
# run.sh <묶음>. 에뮬레이터 하나에서 묶음 하나를 돌리고 결과를 out/ 에 남긴다.
cd "$(dirname "$0")"; mkdir -p out
adb wait-for-device; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
adb logcat -G 16M; adb logcat -c; cp $BUILD.apk app.apk; adb install -r app.apk; adb install -r -g ctl.apk
for p in 8000 8001 8443; do adb reverse tcp:$p tcp:$p > /dev/null; done
( while sleep 1; do have="$(adb reverse --list 2>/dev/null)"; for p in 8000 8001 8443; do case "$have" in *"tcp:$p tcp:$p"*) ;; *) adb reverse tcp:$p tcp:$p > /dev/null 2>&1 ;; esac; done; done ) &
KEEP=$!; trap 'kill $KEEP' EXIT
export APP_URL=https://localhost:8443; timeout 3000 python3 -u drive.py out "$@" 2>&1 | tee out/run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d | gzip > out/logcat.txt.gz; cp *.log out/ 2>/dev/null; true
