#!/usr/bin/env bash
cd "$(dirname "$0")/.."; d=r224-emu/out; mkdir -p $d
adb wait-for-device; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; sleep 45
adb install -r r224-emu/app.apk; adb logcat -c
timeout 1500 python3 r224-emu/phone.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/last.png; adb logcat -d -b crash > $d/crash.txt; echo "crash lines $(grep -c . $d/crash.txt)"
