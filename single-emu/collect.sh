#!/usr/bin/env bash
# collect.sh <폴더> <실행>…. 묶음이 끝날 때마다 내려받아 실패, 끝까지 돌았는지, 크래시, 로그의 비밀값, 끊긴 연결을 적는다.
O="$1"; shift; mkdir -p "$O"; R="--repo yun-lim/open-pickle"; left=" $* "; seen=" "
while [ -n "${left// }" ]; do
  for run in $left; do
    J="$(gh run view "$run" $R --json status,jobs -q '"RUN \(.status) -",(.jobs[]|"\(.name) \(.status) \(.conclusion)")' 2>/dev/null)" || continue
    while read -r n s c; do
      [ "$s" = completed ] && [ "$n" != RUN ] || continue; case "$seen" in *" $run/$n "*) continue ;; esac; seen="$seen$run/$n "
      echo "$(date +%T) $n $c"; case "$n" in build|summary) continue ;; esac
      for a in full joined; do D="$O/$a-$n"; gh run download "$run" $R -n "$a-$n" -D "$D" 2>/dev/null || continue
        grep -hE '^FAIL|Traceback|script stopped' "$D/run.log" | cut -c1-700; grep -h '^TOTAL' "$D/run.log" || { python3 -c "import json;r=json.load(open('$D/results.json'));r=r if isinstance(r,list) else r.get('checks',[]);print('TOTAL',len(r),'FAIL',sum(not x['ok'] for x in r))" 2>/dev/null || echo "끝까지 돌지 않았다"; }
        echo "  크래시 $(cat "$D/crash.txt" "$D/smoke/crash.txt" 2>/dev/null | grep -c com.openpickle.app), 로그의 비밀값 $(cat "$D/token-in-log.txt" 2>/dev/null || echo '-'), 끊긴 연결 $(cat "$D/tunnel-lost.txt" 2>/dev/null | wc -l)"
        [ "$n" = chat ] && tail -1 "$D/smoke/run.log"
      done
    done <<< "$J"
    case "$J" in "RUN completed"*) left="${left/ $run / }" ;; esac
  done
  [ -n "${left// }" ] && sleep 20
done; echo ALL DONE
