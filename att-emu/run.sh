#!/usr/bin/env bash
cd "$(dirname "$0")"
adb wait-for-device; adb shell settings put global window_animation_scale 0; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
python3 samples.py samples
adb shell mkdir -p /sdcard/Pictures /sdcard/Download
for f in samples/*.jpg samples/*.png; do adb push "$f" /sdcard/Pictures/; done
for f in samples/*.pdf samples/*.txt samples/*.docx; do adb push "$f" /sdcard/Download/; done
adb shell content call --uri content://media --method scan_volume --arg external_primary; sleep 5
adb install -r app.apk; adb logcat -c
timeout 1500 python3 drive.py out 2>&1 | tee run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d | grep -c "att-smoke-token" > out/token-in-log.txt
cp run.log server.log model.log out/; true
