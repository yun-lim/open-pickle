#!/usr/bin/env bash
cd "$(dirname "$0")"; mkdir -p out
adb wait-for-device; sleep 40; adb shell df -h /data | tail -1
adb shell mkdir -p /data/local/tmp/rv; adb push clips/. /data/local/tmp/rv/ | tail -1; adb shell chmod -R 755 /data/local/tmp/rv
adb install -r -t app.apk; adb install -r -t test.apk; adb logcat -G 16M; adb logcat -c
C=loc.mp4,ok1080.mp4,cuthalf.mp4,cut5.mp4,flipped.mp4,zeroed.mp4,badindex.mp4,random.mp4,empty.mp4,text.mp4,nomoov.mp4,audio.mp4,oneframe.mp4,frag.mp4,tall.mp4,clip.webm,old.mkv,8k.mp4,gop10s.mp4,onekey.mp4,4k20m.mp4
timeout 2700 adb shell am instrument -w -e clips $C com.openpickle.app.test/androidx.test.runner.AndroidJUnitRunner > out/instrument.txt 2>&1
adb logcat -d > out/logcat.txt; adb logcat -d -b crash > out/crash.txt
grep -E " RV +:" out/logcat.txt | sed -E 's/^.* RV +: //'; tail -5 out/instrument.txt; echo "crash $(grep -c FATAL out/crash.txt)"; grep -A6 FATAL out/crash.txt | head -30
