#!/usr/bin/env bash
# run.sh <묶음>. 묶음 하나를 에뮬레이터 하나에서 돌리고 결과를 out/ 에 남긴다.
cd "$(dirname "$0")"; GROUP="$1"; [ "$GROUP" = voice ] && cd ../voice-emu; [ "$GROUP" = finish ] && cd ../hov-emu; [ "$GROUP" = quote ] && cd ../quote-emu; mkdir -p out
# 고친 앱(fix.patch)이 아니라 커밋 그대로의 앱으로 보는 묶음
case "$GROUP" in *-now|handover|turn|paying|logins) cp plain.apk app.apk ;; esac
adb wait-for-device; adb shell settings put global window_animation_scale 0; adb shell settings put global hide_error_dialogs 1; adb shell settings put secure show_ime_with_hard_keyboard 1; sleep 30
adb logcat -G 16M; adb logcat -c; adb install -r app.apk
# 에뮬레이터와 이어진 adb 가 저절로 끊겼다 이어지면 폰에서 시험 서버로 가는 길이 사라진다. 없어진 길을 바로 다시 만들고 적어 둔다.
for p in 8000 8001 8443 8451 8452 18745; do adb reverse tcp:$p tcp:$p > /dev/null; done
( while sleep 1; do [ -e /tmp/no-tunnel ] && continue; have="$(adb reverse --list 2>/dev/null)"; for p in 8000 8001 8443 8451 8452 18745; do case "$have" in *"tcp:$p tcp:$p"*) ;; *) adb reverse tcp:$p tcp:$p > /dev/null 2>&1 && echo "$(date +%T) $p" ;; esac; done; done >> /tmp/tunnel-lost.txt ) &
KEEP=$!; trap 'kill $KEEP; for o in ../quote-emu/out ../voice-emu/out ../hov-emu/out ../single-emu/out; do [ -d $o ] && cp /tmp/tunnel-lost.txt $o/; done; true' EXIT
if [ "$GROUP" = find ]; then
  cd ..; adb shell settings put secure immersive_mode_confirmations confirmed; O=find-emu/out; mkdir -p $O; adb install -r single-emu/app.apk
  timeout 2400 python3 -u find-emu/find.py emulator-5554 $O 2>&1 | tee $O/run.log
  adb logcat -d -b crash > $O/crash.txt; adb logcat -d > /tmp/logcat.txt; grep -c "synthetic-ui-smoke-only" /tmp/logcat.txt > $O/token-in-log.txt; gzip -c /tmp/logcat.txt > $O/logcat.txt.gz; cp find-emu/server.log $O/; grep -c "KTX" $O/server.log > $O/words-in-server-log.txt; cp /tmp/tunnel-lost.txt $O/; exit 0
fi
if [ "$GROUP" = finish ]; then PY=/tmp/v/bin/python bash run.sh; cp out/run.log run.log; adb logcat -d | gzip > out/logcat.txt.gz; exit 0; fi
case "$GROUP" in
  chat) PARTS="old_server one_chat history during_answer looks fixes" ;;
  approvals) PARTS="keyboard ready approvals" ;;
  notices) PARTS="ready notices taps fingers" ;;
  vault) PARTS="vault uses"; export APP_URL=https://localhost:8443 ;;
  settings) PARTS="connection rule_looks"; export APP_URL=https://localhost:8443 ;;
  sheets) PARTS="connection memory vault schedules"; export APP_URL=https://localhost:8443 ;;
  race-now|race-fixed) PARTS="race"; export APP_URL=https://localhost:8443 ;;
  close-now|close-fixed) PARTS="closing"; export APP_URL=https://localhost:8443 ;;
  cards) PARTS="carded" ;;
  waits|answers|restarts) PARTS="$GROUP" ;;
  stopping) PARTS="stopping jobs midway" ;;
  papers) PARTS="papers" ;;
  closing|race) PARTS="$GROUP"; export APP_URL=https://localhost:8443 ;;
  twice) PARTS="twice"; export APP_URL=https://localhost:8443 ;;
  turn) PARTS="turned"; export APP_URL=https://localhost:8443 ;;
  logins|plain) PARTS="$GROUP"; export APP_URL=https://localhost:8443 ;;
  behind|unsure|improve|webfiles|resend|steady|clip|rules|wide|low) PARTS="$GROUP"; export APP_URL=https://localhost:8443 ;;
  exporting) PARTS="exporting rule_looks"; export APP_URL=https://localhost:8443 ;;
  codes|codelook|paying|paylook) PARTS="$GROUP"; export APP_URL=https://localhost:8443 ;;
  handover) PARTS="covered handover"; export APP_URL=https://localhost:8443 ;;
  voice) adb install -r -g fake.apk ;;
esac
timeout 2100 python3 drive.py out $PARTS 2>&1 | tee run.log
adb logcat -d -b crash > out/crash.txt; adb logcat -d > /tmp/logcat.txt; grep -cE "smoke-token|synthetic-pw" /tmp/logcat.txt > out/token-in-log.txt; gzip -c /tmp/logcat.txt > out/logcat.txt.gz
[ "$GROUP" = voice ] && grep FakeVoice /tmp/logcat.txt > out/fakevoice.txt
cp *.log out/
if [ "$GROUP" = chat ]; then
  # 첫 글이 보이자마자 멈추면 바로 위의 날짜 줄이 몇 픽셀 차이로 가려진다. 날짜 줄까지 올린 뒤에 센다.
  sed -i 's/if rows\[0\] == 1:/if rows[0] == 1 and len(days) == 2:/' ../android/chat_ui_smoke.py; grep -c 'rows\[0\] == 1 and len(days) == 2:' ../android/chat_ui_smoke.py
  mkdir -p out/smoke; (cd .. && timeout 900 python3 android/chat_ui_smoke.py emulator-5554 single-emu/out/smoke > single-emu/out/smoke/run.log 2>&1; echo "exit $?" >> single-emu/out/smoke/run.log)
  tail -5 out/smoke/run.log; adb exec-out screencap -p > out/smoke/99-last.png; adb logcat -d -b crash > out/smoke/crash.txt
fi
true
