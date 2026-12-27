#!/usr/bin/env bash
cd "$(dirname "$0")"
adb wait-for-device; adb shell settings put global window_animation_scale 0; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
mkdir -p out; { echo "recognizer: $(adb shell settings get secure voice_recognition_service)"; echo "tts: $(adb shell settings get secure tts_default_synth)"; adb shell pm query-services -a android.speech.RecognitionService | grep -E 'name=|packageName='; adb shell pm query-services -a android.intent.action.TTS_SERVICE | grep -E 'name=|packageName='; } > out/phone.txt 2>&1
adb install -r app.apk; adb install -r -g fake.apk; adb logcat -G 16M; adb logcat -c
SHORT=1 timeout 1500 python3 drive.py out 2>&1 | tee run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d | grep -c "att-smoke-token" > out/token-in-log.txt; adb logcat -d -s FakeVoice > out/fakevoice.txt; adb logcat -d | gzip > out/logcat.txt.gz
cp run.log server.log model.log out/; true
