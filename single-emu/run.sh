#!/usr/bin/env bash
cd "$(dirname "$0")"; mkdir -p out/smoke
adb wait-for-device; adb shell settings put global window_animation_scale 0; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
adb logcat -G 16M; adb logcat -c
adb install -r app.apk
timeout 1800 python3 drive.py out keyboard taps 2>&1 | tee run.log
adb logcat -d -s OPCHAT > out/opchat.log; adb logcat -d -b crash > out/crash.txt; adb logcat -d | grep -c "single-smoke-token" > out/token-in-log.txt; adb logcat -d | grep -iE "openpickle|AndroidRuntime" | tail -300 > out/app.log
cp run.log server.log old-server.log model.log out/
true
