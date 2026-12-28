#!/usr/bin/env bash
cd "$(dirname "$0")/.."
d=job-emu/out; mkdir -p $d
python3 job-emu/server.py > $d/server.log 2>&1 &
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; sleep 60
adb install -r job-emu/app.apk; adb logcat -c
timeout 1500 python3 job-emu/phone.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/last.png; adb logcat -d > $d/logcat.txt; adb logcat -d -b crash > $d/crash.txt
echo "crash lines $(grep -c . $d/crash.txt)"
! grep -E "^FAIL|Traceback" $d/run.log
