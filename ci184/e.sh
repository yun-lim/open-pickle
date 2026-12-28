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
slow_stop() { # 이름, 스크립트, 신호
  local a N p rc s; a=$(docker ps -q --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=api); N=$(count); sudo rm -f /tmp/hit /tmp/pid
  docker kill -s STOP "$a" >/dev/null
  sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON='(^| )stop ' HOW=pass bash -c 'echo $$ > /tmp/pid; exec "$@"' _ $oci/$2 --apply --yes "$dump" >/tmp/out.txt 2>&1 & p=$!
  for _ in $(seq 300); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep 5; sudo kill -$3 -- -$(cat /tmp/pid); wait $p; rc=$?
  tail -3 /tmp/out.txt; echo "RES ② [$2] $1: 종료 $rc, 끝난 직후 실행 중 $(docker inspect -f '{{.State.Running}}' $a)"; sleep 60
  s=$(state); res "② [$2] $1, 1분 뒤: $s"; docker version -f '{{.Server.Version}}'; repair
}

sed 's/if docker start "\$api"/if docker stop "$api" >\/dev\/null \&\& docker start "$api"/' $oci/restore.sh | sudo tee $oci/restore-fixed.sh >/dev/null; sudo chmod 755 $oci/restore-fixed.sh; diff $oci/restore.sh $oci/restore-fixed.sh
slow_stop "멈추기를 기다리다 TERM(제안)" restore-fixed.sh TERM
slow_stop "멈추기를 기다리다 INT(제안)" restore-fixed.sh INT
one "api 멈추기 실패(제안)" restore-fixed.sh '(^| )stop ' fail ''
one "복원하는 동안 TERM(제안)" restore-fixed.sh 'pg_restore' slow TERM
echo "=== SSH 가 끊겨 터미널이 사라짐"
cat > /tmp/tty.py <<'P'
import os, pty, sys, time
pid, fd = pty.fork()
if pid == 0: os.execvp(sys.argv[1], sys.argv[1:])
for _ in range(600):
    if os.path.exists("/tmp/hit"): break
    time.sleep(0.1)
time.sleep(2); os.close(fd); print("끝", os.waitpid(pid, 0)[1])
P
for at in 'pg_restore' 'openpickle_restore_swap" RENAME'; do
  sudo rm -f /tmp/hit; N=$(count)
  sudo env PATH=/tmp/fake:$PATH FAIL_ON="$at" HOW=slow python3 /tmp/tty.py $oci/restore.sh --apply --yes "$dump"; sleep 30
  res "② SSH 끊김 [$at]: $(state)"; repair
done
echo "=== 매일 백업의 검증이 도중에 끊김"
for how in "TERM 묶음" "TERM 하나" "KILL 묶음"; do
  sudo rm -f /tmp/hit /tmp/pid; before=$(sudo sh -c "ls $bdir/*.dump | wc -l")
  sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON='pg_restore -U' HOW=slow bash -c 'echo $$ > /tmp/pid; exec "$@"' _ $oci/backup.sh >/tmp/out.txt 2>&1 & p=$!
  for _ in $(seq 300); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep 2; g=$(cat /tmp/pid)
  case "$how" in "TERM 묶음") sudo kill -TERM -- -$g ;; "TERM 하나") sudo kill -TERM $g ;; *) sudo kill -KILL -- -$g ;; esac
  wait $p; rc=$?; sleep 1; sudo $oci/backup.sh >/tmp/again.txt 2>&1; again=$?
  res "검증 도중 $how: 종료 $rc, 끊긴 직후 DB $(dbs), 바로 다시 백업: 종료 $again $(tail -1 /tmp/again.txt | cut -c1-90)"; sleep 30
  sudo $oci/backup.sh >/tmp/again.txt 2>&1; res "  30초 뒤 다시: 종료 $?, DB $(dbs), .dump $before → $(sudo sh -c "ls $bdir/*.dump | wc -l"), .part $(sudo sh -c "ls $bdir/*.part 2>/dev/null | wc -l"), $(tail -1 /tmp/again.txt | cut -c1-90)"
done
