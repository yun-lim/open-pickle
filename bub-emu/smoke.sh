#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 40
adb install -r bub-emu/app.apk; mkdir -p bub-emu/smoke/1 bub-emu/smoke/2; adb logcat -c
for n in 1 2; do
  timeout 600 python3 android/chat_ui_smoke.py emulator-5554 bub-emu/smoke/$n 2>&1 | tee bub-emu/smoke/$n/run.log
  adb exec-out screencap -p > bub-emu/smoke/$n/last.png; adb logcat -d > bub-emu/smoke/$n/logcat.txt; adb logcat -c
done
true
