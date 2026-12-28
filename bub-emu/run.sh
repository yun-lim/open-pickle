#!/usr/bin/env bash
cd "$(dirname "$0")/.."
adb wait-for-device; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 15
d=bub-emu/out; mkdir -p $d/slow
adb install -r bub-emu/slow.apk; adb logcat -c
timeout 300 python3 bub-emu/bubble.py emulator-5554 $d/slow 2>&1 | tee $d/slow/run.log
ffmpeg -loglevel error -y -i $d/slow/slow.mp4 -vf "setpts=PTS/15,fps=30,scale=420:-1:flags=lanczos" -crf 18 -pix_fmt yuv420p $d/live-bubble.mp4
ffmpeg -loglevel error -y -i $d/slow/slow.mp4 -vf "setpts=PTS/15,fps=25,scale=420:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=none" $d/live-bubble.gif
adb uninstall com.openpickle.app; adb install -r bub-emu/app.apk
timeout 900 python3 bub-emu/bubble.py emulator-5554 $d 2>&1 | tee $d/run.log
adb logcat -d -b crash > $d/crash.txt
true
