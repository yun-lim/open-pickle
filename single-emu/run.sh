#!/usr/bin/env bash
cd "$(dirname "$0")"; mkdir -p out/smoke
adb wait-for-device; adb shell settings put global window_animation_scale 0; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
adb logcat -G 16M; adb logcat -c
adb install -r before.apk; timeout 900 python3 drive.py out/before fixes 2>&1 | tee run-before.log; mkdir -p out/before; cp run-before.log out/before/run.log; adb uninstall com.openpickle.app
adb install -r app.apk
timeout 2100 python3 drive.py out 2>&1 | tee run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d | grep -c "single-smoke-token" > out/token-in-log.txt; adb logcat -d | grep -iE "openpickle|AndroidRuntime" | tail -300 > out/app.log
cp run.log server.log old-server.log model.log out/
cd .. && timeout 900 python3 android/chat_ui_smoke.py emulator-5554 single-emu/out/smoke 2>&1 | tee single-emu/out/smoke/run.log
adb exec-out screencap -p > single-emu/out/smoke/99-last.png; adb logcat -d -b crash > single-emu/out/smoke/crash.txt; true
