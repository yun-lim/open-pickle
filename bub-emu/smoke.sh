#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep "${SETTLE:-15}"
adb install -r bub-emu/app.apk; mkdir -p bub-emu/smoke; adb logcat -c
timeout 600 python3 android/chat_ui_smoke.py emulator-5554 bub-emu/smoke 2>&1 | tee bub-emu/smoke/run.log
adb exec-out screencap -p > bub-emu/smoke/last.png; adb logcat -d > bub-emu/smoke/logcat.txt
adb shell uiautomator dump /sdcard/last.xml >/dev/null; adb exec-out cat /sdcard/last.xml > bub-emu/smoke/last.xml
true
