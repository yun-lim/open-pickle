#!/usr/bin/env bash
cd "$(dirname "$0")/.."; d=emu/out; mkdir -p $d
adb wait-for-device; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure immersive_mode_confirmations confirmed; sleep 45
timeout 1500 python3 emu/$1.py $d 2>&1 | tee $d/run.log
