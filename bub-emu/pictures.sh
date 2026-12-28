#!/usr/bin/env bash
cd "$(dirname "$0")/.."
d=bub-emu/pictures; mkdir -p $d
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; adb shell settings put global hide_error_dialogs 1; sleep 20
adb install -r bub-emu/app.apk; adb logcat -c
timeout 600 python3 bub-emu/pictures.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/last.png; adb logcat -d > $d/logcat.txt; adb logcat -d -b crash > $d/crash.txt
true
