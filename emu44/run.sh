#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device
adb shell settings put secure show_ime_with_hard_keyboard 1
for v in head fix base; do
  d=emu44/out/$v; mkdir -p "$d"
  adb uninstall com.openpickle.app >/dev/null 2>&1
  adb install -r emu44/apk/$v.apk
  adb logcat -c
  timeout 900 python3 emu44/deep.py emulator-5554 "$d" $v 2>&1 | tee "$d/run.log"
  adb exec-out screencap -p > "$d/99-last.png"
  adb logcat -d -b crash > "$d/crash.txt"
done
true
