#!/usr/bin/env bash
cd "$(dirname "$0")/.."
d=find-emu/out; mkdir -p $d
python3 find-emu/server.py > $d/server.log 2>&1 &
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; sleep 60
adb install -r find-emu/app.apk; adb logcat -c
timeout 2400 python3 find-emu/find.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/last.png; adb logcat -d > $d/logcat.txt; adb logcat -d -b crash > $d/crash.txt
echo "crash lines $(grep -c . $d/crash.txt)"; echo "search lines in the access log: $(grep -c messages/search $d/server.log), with the words: $(grep -c KTX $d/server.log)"
! grep -E "^FAIL|Traceback" $d/run.log
