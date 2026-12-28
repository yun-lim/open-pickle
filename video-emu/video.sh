#!/usr/bin/env bash
cd "$(dirname "$0")/.."
d=video-emu/out; mkdir -p $d
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; sleep 60
adb install -r video-emu/app.apk; adb logcat -c
timeout 900 python3 video-emu/video.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/last.png; adb logcat -d > $d/logcat.txt; adb logcat -d -b crash > $d/crash.txt
grep -c . $d/crash.txt; ! grep -E "^FAIL|Traceback" $d/run.log
