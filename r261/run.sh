#!/usr/bin/env bash
cd "$(dirname "$0")/.."; d=r261/out; mkdir -p $d
adb wait-for-device; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 45
adb install -r r261/app.apk; adb logcat -G 16M; adb logcat -c
timeout 1800 python3 r261/phone.py $d 2>&1 | tee $d/run.log
adb logcat -d -b crash > $d/crash.txt; echo "#### crash lines $(grep -c . $d/crash.txt)"; adb logcat -d -s R261:I | tail -200 > $d/tail.txt
