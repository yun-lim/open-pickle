#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device
adb shell settings put secure show_ime_with_hard_keyboard 1
for n in 1 2; do
  for kind in smoke deep; do
    d=emu44/out/$kind-$n; mkdir -p "$d"
    adb uninstall com.openpickle.app >/dev/null 2>&1
    adb install -r emu44/apk/head.apk
    adb logcat -c
    if [ $kind = smoke ]; then
      timeout 600 python3 android/chat_ui_smoke.py emulator-5554 "$d" 2>&1 | tee "$d/run.log"
    else
      timeout 900 python3 emu44/deep.py emulator-5554 "$d" head 2>&1 | tee "$d/run.log"
    fi
    adb exec-out screencap -p > "$d/99-last.png"
    adb logcat -d -b crash > "$d/crash.txt"
  done
done
true
