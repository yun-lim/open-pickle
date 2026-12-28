. ci184/lib.sh
sudo $oci/install.sh 2>&1 | tail -3
mkdir -p /tmp/fake && cat > /tmp/fake/docker <<'S'
#!/bin/bash
line="$*"
if [ -n "${FAIL_ON:-}" ] && [ ! -e /tmp/hit ] && [[ "$line" =~ $FAIL_ON ]]; then
  touch /tmp/hit
  [ "$HOW" = slow ] && sleep 20
fi
exec /usr/bin/docker "$@"
S
chmod 755 /tmp/fake/docker
git show 57089a9:deploy/oci/restore.sh | sudo tee $oci/restore-before.sh >/dev/null; sudo chmod 755 $oci/restore-before.sh
chat; sudo $oci/backup.sh | tail -2; dump=$(sudo sh -c "ls $bdir/*.dump")
api() { docker ps -aq --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=api; }
state() { echo "api 실행 $(docker inspect -f '{{.State.Running}}' $(api)), health $(health), 대화 $(count), DB $(dbs)"; }
repair() { sudo rm -f /tmp/hit; for x in $(dbs | tr , '\n' | grep -v '^openpickle$'); do psql_ -d postgres -c "DROP DATABASE \"$x\" WITH (FORCE)"; done; docker start $(api) >/dev/null; health >/dev/null; }
slow_stop() { # 이름, 스크립트, 신호…  api 를 얼려 멈추기가 40초 걸리게 한다.
  local name=$1 script=$2 p rc; shift 2; sudo rm -f /tmp/hit /tmp/pid
  docker kill -s STOP "$(api)" >/dev/null
  sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON='(^| )stop ' HOW=pass bash -c 'echo $$ > /tmp/pid; exec "$@"' _ $oci/$script --apply --yes "$dump" >/tmp/out.txt 2>&1 & p=$!
  for _ in $(seq 300); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep 5
  for sig in "$@"; do sudo kill -$sig -- -$(cat /tmp/pid) 2>/dev/null; sleep 4; done
  wait $p; rc=$?; tail -2 /tmp/out.txt; res "[$script] $name: 종료 $rc, 끝난 직후 실행 중 $(docker inspect -f '{{.State.Running}}' $(api))"; sleep 60
  res "[$script] $name, 1분 뒤: $(state)"; repair
}
slow_stop "멈추기를 기다리다 TERM" restore-before.sh TERM
slow_stop "멈추기를 기다리다 TERM" restore.sh TERM
slow_stop "멈추기를 기다리다 HUP" restore.sh HUP
slow_stop "멈추기를 기다리다 INT" restore.sh INT
slow_stop "INT 를 두 번" restore.sh INT INT
slow_stop "INT, HUP, TERM 을 차례로" restore.sh INT HUP TERM
echo "=== 화면이 사라짐(SSH 끊김)"
cat > /tmp/tty.py <<'P'
import os, pty, sys, time
pid, fd = pty.fork()
if pid == 0: os.execvp(sys.argv[1], sys.argv[1:])
for _ in range(600):
    if os.path.exists("/tmp/hit"): break
    time.sleep(0.1)
time.sleep(2); os.close(fd); print("끝", os.waitpid(pid, 0)[1])
P
for s in restore-before.sh restore.sh; do for at in '(^| )stop ' 'pg_restore' 'openpickle_restore_swap" RENAME'; do
  sudo rm -f /tmp/hit; how=slow; [[ "$at" = *stop* ]] && { how=pass; docker kill -s STOP "$(api)" >/dev/null; }
  sudo env PATH=/tmp/fake:$PATH FAIL_ON="$at" HOW=$how timeout 200 python3 /tmp/tty.py $oci/$s --apply --yes "$dump"; sleep 60
  res "[$s] 화면이 사라짐 [$at]: $(state)"; repair
done; done
echo "=== tee 로 보다가 Ctrl-C"
sudo rm -f /tmp/hit /tmp/pid
sudo setsid env PATH=/tmp/fake:$PATH FAIL_ON='openpickle_restore_swap" RENAME' HOW=slow bash -c 'echo $$ > /tmp/pid; "$@" 2>&1 | tee /tmp/tee.txt' _ $oci/restore.sh --apply --yes "$dump" & p=$!
for _ in $(seq 600); do [ -e /tmp/hit ] && break; sleep 0.1; done; sleep 2; sudo kill -INT -- -$(cat /tmp/pid); wait $p; sleep 75; res "tee 와 함께 INT: $(state)"; repair
sudo $oci/restore.sh --apply --yes "$dump" > /tmp/ok.txt 2>&1; res "끊지 않으면: 종료 $?, $(grep '확인했습니다' /tmp/ok.txt), $(state)"; repair
echo "=== api 가 켜지지 않으면 켰다고 하지 않는다"
cat > /tmp/fake/docker <<'S'
#!/bin/bash
[ "$1" = start ] && exit 0
exec /usr/bin/docker "$@"
S
sudo env PATH=/tmp/fake:$PATH $oci/restore.sh --apply --yes "$dump" > /tmp/no.txt 2>&1; res "켜지지 않음: 종료 $?, $(grep '경고' /tmp/no.txt)"; repair
