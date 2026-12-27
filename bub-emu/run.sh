#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 20
d=bub-emu/out; mkdir -p $d
adb install -r bub-emu/app.apk; adb logcat -c
timeout 1200 python3 bub-emu/bubble.py emulator-5554 $d 2>&1 | tee $d/run.log
adb exec-out screencap -p > $d/99-last.png
adb logcat -d -b crash > $d/crash.txt
for f in $d/*.mp4; do ffmpeg -loglevel error -y -i $f -vf "fps=12,scale=400:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse" ${f%.mp4}.gif; done
adb uninstall com.openpickle.app; adb install -r bub-emu/app.apk
mkdir -p $d/smoke; timeout 600 python3 android/chat_ui_smoke.py emulator-5554 $d/smoke 2>&1 | tee $d/smoke/run.log
true
