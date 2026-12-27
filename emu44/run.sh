#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device
adb shell settings put secure show_ime_with_hard_keyboard 1
mkdir -p emu44/out
for v in head base; do
  for n in 1 2; do
    d=emu44/out/$v-$n; mkdir -p "$d"
    adb uninstall com.openpickle.app >/dev/null 2>&1
    adb install -r emu44/apk/$v.apk
    adb logcat -c
    timeout 600 python3 android/chat_ui_smoke.py emulator-5554 "$d" 2>&1 | tee "$d/run.log"
    adb exec-out screencap -p > "$d/99-last.png"
    adb logcat -d -b crash > "$d/crash.txt"
  done
done
true
