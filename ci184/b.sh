. ci184/lib.sh
sudo $oci/install.sh 2>&1 | tail -3
docker inspect -f 'RES api StopTimeout={{.Config.StopTimeout}} Restart={{.HostConfig.RestartPolicy.Name}}' "$(docker ps -q --filter label=com.docker.compose.service=api)"
mkdir -p /tmp/fake && cat > /tmp/fake/docker <<'S'
#!/bin/bash
line="$*"
if [ -n "${FAIL_ON:-}" ] && [ ! -e /tmp/hit ] && [[ "$line" =~ $FAIL_ON ]]; then
  touch /tmp/hit
  case "$HOW" in
    fail) echo "시험: 실패시킴" >&2; exit 1 ;;
    lost) /usr/bin/docker "$@"; echo "시험: 됐지만 답을 잃음" >&2; exit 1 ;;
    slow) sleep 20 ;;
    done-slow) /usr/bin/docker "$@"; sleep 20; exit 0 ;;
  esac
fi
exec /usr/bin/docker "$@"
S
chmod 755 /tmp/fake/docker
git show origin/main:deploy/oci/restore.sh > /tmp/old-restore.sh; cp /tmp/old-restore.sh $oci/restore-main.sh; chmod 755 $oci/restore-main.sh
chat; sudo $oci/backup.sh | tail -1; dump=$(sudo sh -c "ls $bdir/*.dump"); M=$(count); chat; N=$(count)
sudo sh -c "head -c \$((\$(stat -c %s $dump) * 2 / 3)) $dump > /root/cut.dump"
res "백업의 대화 $M, 지금 대화 $N"
state() { local a; a=$(docker ps -aq --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=api); echo "api 실행 $(docker inspect -f '{{.State.Running}}' $a), health $(health), 대화 $(count), DB $(dbs)"; }
repair() { sudo rm -f /tmp/hit
  local d; d=$(dbs)
  if [[ ",$d," != *,openpickle,* ]]; then psql_ -d postgres -c "ALTER DATABASE \"$(tr , '\n' <<<"$d" | grep before_restore | head -1)\" RENAME TO openpickle"; fi
  for x in $(dbs | tr , '\n' | grep -v '^openpickle$'); do psql_ -d postgres -c "DROP DATABASE \"$x\" WITH (FORCE)"; done
  (cd $oci && sudo docker compose start api >/dev/null 2>&1); health >/dev/null
}
one() { # 이름, 스크립트, FAIL_ON, HOW, 신호, 파일
  sudo rm -f /tmp/hit /tmp/pid; N=$(count)
  sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON="$3" HOW="$4" bash -c 'echo $$ > /tmp/pid; exec "$@"' _ $oci/$2 --apply --yes "${6:-$dump}" >/tmp/out.txt 2>&1 &
  local p=$!
  if [ -n "$5" ]; then for _ in $(seq 300); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep ${WAIT:-2}; sudo kill -$5 -- -$(cat /tmp/pid); fi
  wait $p; local rc=$?; sleep 1
  local s; s=$(state); local ok=나쁨; [[ "$s" == "api 실행 true, health ok, 대화 $N, DB openpickle" ]] && ok=되돌아옴
  res "② [$2] $1: 종료 $rc → $ok ($s)"; [ $ok = 나쁨 ] && tail -5 /tmp/out.txt; repair
}
for s in restore.sh; do
  one "api 멈추기 실패" $s '(^| )stop ' fail ''
  one "api 는 멈췄지만 답을 잃음" $s '(^| )stop ' lost ''
  one "임시 DB 만들기 실패" $s 'CREATE DATABASE' fail ''
  one "복원 실패" $s 'pg_restore' fail ''
  one "잘린 백업" $s '' '' '' /root/cut.dump
  one "개수 세기 실패" $s 'FROM public' fail ''
  one "연결 끊기 실패" $s 'pg_terminate_backend' fail ''
  one "첫 이름 바꾸기 실패" $s 'ALTER DATABASE "openpickle" RENAME' fail ''
  one "첫 이름은 바뀌었지만 답을 잃음" $s 'ALTER DATABASE "openpickle" RENAME' lost ''
  one "이름은 다 바뀌었지만 답을 잃음" $s 'openpickle_restore_swap" RENAME' lost ''
  one "둘째 이름 바꾸기 실패" $s 'openpickle_restore_swap" RENAME' fail ''
  one "복원하는 동안 TERM" $s 'pg_restore' slow TERM
  one "복원하는 동안 HUP" $s 'pg_restore' slow HUP
  one "두 이름 바꾸기 사이에 TERM" $s 'openpickle_restore_swap" RENAME' slow TERM
  WAIT=5 one "api 를 멈춘 직후 TERM" $s '(^| )stop ' done-slow TERM
done
echo "=== api 가 멈추는 데 오래 걸리는 동안 끊김"
slow_stop() { # 이름, 스크립트, 신호
  local a N p rc s; a=$(docker ps -q --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=api); N=$(count); sudo rm -f /tmp/hit /tmp/pid
  docker kill -s STOP "$a" >/dev/null
  sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON='(^| )stop ' HOW=pass bash -c 'echo $$ > /tmp/pid; exec "$@"' _ $oci/$2 --apply --yes "$dump" >/tmp/out.txt 2>&1 & p=$!
  for _ in $(seq 300); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep 5; sudo kill -$3 -- -$(cat /tmp/pid); wait $p; rc=$?
  tail -3 /tmp/out.txt; echo "RES ② [$2] $1: 종료 $rc, 끝난 직후 실행 중 $(docker inspect -f '{{.State.Running}}' $a)"; sleep 60
  s=$(state); res "② [$2] $1, 1분 뒤: $s (끊기 전 대화 $N), 말한 것: $(grep -E "확인" /tmp/out.txt | tail -1)"; docker version -f '{{.Server.Version}}'; repair
}
slow_stop "멈추기를 기다리다 TERM" restore.sh TERM
slow_stop "멈추기를 기다리다 HUP" restore.sh HUP
slow_stop "멈추기를 기다리다 INT" restore.sh INT
echo "=== 실패한 지난번이 임시 DB 를 남긴 뒤, 자리가 모자랄 때"
psql_ -d postgres -c "CREATE DATABASE openpickle_restore_swap"; N=$(count)
sudo $oci/restore.sh --apply --yes "$dump" >/tmp/left.txt 2>&1; res "남은 임시 DB 뒤의 --apply: 종료 $?, $(state) (바라는 대화 $M)"; repair
cat > /tmp/drop_ssh.py <<'P'
import os, pty, sys, time
pid, fd = pty.fork()
if pid == 0: os.execvp(sys.argv[1], sys.argv[1:])
for _ in range(600):
    if os.path.exists("/tmp/hit"): break
    time.sleep(0.1)
time.sleep(2); os.close(fd); print("끝", os.waitpid(pid, 0)[1])
P
for at in '(^| )stop ' 'pg_restore' 'openpickle_restore_swap" RENAME'; do
  sudo rm -f /tmp/hit; N=$(count); a=$(docker ps -q --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=api)
  how=slow; if [ "$at" = '(^| )stop ' ]; then docker kill -s STOP "$a" >/dev/null; how=pass; fi
  s=$SECONDS; sudo env PATH=/tmp/fake:$PATH FAIL_ON="$at" HOW=$how python3 /tmp/drop_ssh.py $oci/restore.sh --apply --yes "$dump"; t=$((SECONDS - s)); sleep 60
  res "② SSH 끊김 [$at] ${t}초에 끝남, 1분 뒤: $(state) (끊기 전 대화 $N)"; repair
done
echo "=== 매일 검증과 겹친 --apply, 그리고 성공"
(for i in $(seq 8); do sudo $oci/restore.sh "$dump" >/tmp/v$i.txt 2>&1; echo "RES ② 겹친 검증 $i: 종료 $?"; done) & v=$!
sudo $oci/restore.sh --apply --yes "$dump" >/tmp/ok.txt 2>&1; rc=$?; wait $v
res "② 겹쳐 돈 --apply: 종료 $rc, $(state) (바라는 대화 $M)"; tail -4 /tmp/ok.txt
echo "=== 저장소 밖에서, 상대 경로로"
sudo cp $dump /tmp/x.dump; sudo chmod 644 /tmp/x.dump; repair
(cd /tmp && sudo $oci/restore.sh --apply --yes x.dump >/tmp/rel.txt 2>&1); res "② 상대 경로의 파일로 --apply: 종료 $?, $(state)"
