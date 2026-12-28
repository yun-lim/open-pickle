. ci184/lib.sh
echo "=== ③ 손으로 건 cron 이 있는 서버"
sudo mkdir -p /root/open-pickle-backup-bin && git show origin/main:deploy/oci/backup.sh | sudo tee /root/open-pickle-backup-bin/backup.sh >/dev/null && git show origin/main:deploy/oci/restore.sh | sudo tee /root/open-pickle-backup-bin/restore.sh >/dev/null
sudo chmod 755 /root/open-pickle-backup-bin/*.sh
echo '0 19 * * * /root/open-pickle-backup-bin/backup.sh >> /var/log/open-pickle-backup.log 2>&1 && /root/open-pickle-backup-bin/restore.sh >> /var/log/open-pickle-backup.log 2>&1' | sudo crontab -
sudo mkdir -p $bdir; echo x | sudo tee $bdir/openpickle-20200101T000000Z.dump >/dev/null
snap() { sudo sh -c 'crontab -l; ls -la --time-style=full-iso /root/open-pickle-backup-bin /root/open-pickle-backups /etc/cron.d; sha256sum /root/open-pickle-backup-bin/* /root/open-pickle-backups/*' | grep -v ' \.\.$'; }
snap > /tmp/before.txt
sudo $oci/install.sh 2>&1 | tail -4
snap > /tmp/after.txt
cmp /tmp/before.txt /tmp/after.txt && res "③ 라이브와 같은 cron: 아무것도 바뀌지 않음" || { res "③ 라이브와 같은 cron: 바뀜"; diff /tmp/before.txt /tmp/after.txt; }
test -e /usr/local/lib/open-pickle && res "③ 복사본이 생김" || res "③ 복사본도 만들지 않음"
sudo crontab -r
try() { # 이름, 치우는 명령
  sudo $oci/daily-backup.sh >/tmp/try.txt 2>&1; if sudo test -e $cron; then res "③ $1: 못 알아보고 새로 검"; sudo rm $cron; else res "③ $1: 알아봄 ($(tail -1 /tmp/try.txt))"; fi; eval "$2"; }
sudo ln -s $oci/backup.sh /etc/cron.daily/open-pickle-backup; try "cron.daily 의 심볼릭 링크" "sudo rm /etc/cron.daily/open-pickle-backup"
echo "0 19 * * * cd $oci && ./backup.sh" | sudo crontab -; try "cd 한 뒤 ./backup.sh" "sudo crontab -r"
echo "0 19 * * * /srv/assistant/backup.sh" | sudo crontab -; try "이름을 바꾼 폴더의 backup.sh" "sudo crontab -r"
printf '0 19 * * * root \\\n  %s/backup.sh\n' "$oci" | sudo tee /etc/cron.d/mine >/dev/null; try "/etc/cron.d 의 다른 파일" "sudo rm /etc/cron.d/mine"
sudo cp $oci/backup.sh /etc/cron.daily/pickle; try "cron.daily 에 복사한 backup.sh" "sudo rm /etc/cron.daily/pickle"
printf '[Service]\nExecStart=%s/backup.sh\n' $oci | sudo tee /etc/systemd/system/open-pickle-backup.service >/dev/null; printf '[Timer]\nOnCalendar=daily\n[Install]\nWantedBy=timers.target\n' | sudo tee /etc/systemd/system/open-pickle-backup.timer >/dev/null; sudo systemctl daemon-reload; sudo systemctl enable --now open-pickle-backup.timer 2>/dev/null
try "systemd 타이머" "sudo systemctl disable --now open-pickle-backup.timer 2>/dev/null; sudo rm /etc/systemd/system/open-pickle-backup.*; sudo systemctl daemon-reload"

echo "=== ① 서버를 다시 설치한 뒤 옛 백업"
sudo rm -rf $bdir; sudo $oci/daily-backup.sh; chat; res "① 대화 $(count)개"
cronline; res "① 첫 백업과 검증: 종료 코드 $?, $(sudo ls $bdir | wc -l)개"
good=$(sudo ls $bdir | head -1); sudo touch -d '10 days ago' "$bdir/$good"
sudo sh -c "cd $oci && docker compose down -v" 2>&1 | tail -1
sudo $oci/install.sh 2>&1 | tail -3
res "① 볼륨을 잃고 다시 설치: 대화 $(count)개, 열흘 된 백업 $(sudo ls $bdir)"
sudo truncate -s 0 /var/log/open-pickle-backup.log; cronline; res "① 그날 밤 cron: 종료 코드 $?"
sudo cat /var/log/open-pickle-backup.log
sudo test -e "$bdir/$good" && res "① 옛 백업이 남음" || res "① 옛 백업이 지워짐. 남은 것: $(sudo ls -s $bdir | tail -n +2 | tr '\n' ' ')"

echo "=== ① 읽히지만 복원되지 않는 백업"
chat; sudo sh -c "rm -f $bdir/*"; sudo $oci/backup.sh >/dev/null; good=$(sudo ls $bdir | head -1); sudo touch -d '10 days ago' "$bdir/$good"
psql_ -d openpickle <<'S'
CREATE TABLE cfg(v text); INSERT INTO cfg VALUES ('x'); CREATE TABLE t(a text); INSERT INTO t VALUES ('a');
CREATE FUNCTION f(text) RETURNS text LANGUAGE sql IMMUTABLE AS 'SELECT v FROM cfg LIMIT 1'; CREATE INDEX ON t(f(a));
S
sudo truncate -s 0 /var/log/open-pickle-backup.log; cronline; res "① 복원되지 않는 백업: cron 종료 코드 $?"
sudo tail -8 /var/log/open-pickle-backup.log
sudo test -e "$bdir/$good" && res "① 복원 검증이 실패한 날 옛 백업이 남음" || res "① 복원 검증이 실패한 날 옛 백업이 지워짐"
psql_ -d openpickle -c 'DROP TABLE t; DROP FUNCTION f; DROP TABLE cfg'

echo "=== ① 시각이 앞서 있는 백업"
sudo sh -c "rm -f $bdir/*"; sudo $oci/backup.sh >/dev/null; f=$(sudo ls $bdir | head -1); sudo mv $bdir/$f $bdir/openpickle-20300101T000000Z.dump; sudo touch -d '3 days' $bdir/openpickle-20300101T000000Z.dump; sleep 1
sudo truncate -s 0 /var/log/open-pickle-backup.log; cronline; res "① 앞선 시각의 백업이 있을 때: 종료 코드 $?, 만든 것 $(sudo grep -o '저장 완료: [^ ]*' /var/log/open-pickle-backup.log), $(sudo grep '검증 대상' /var/log/open-pickle-backup.log)"

echo "=== ④ DB 가 준 글"
sudo sh -c "rm -f $bdir/* /tmp/pwned*"; sudo $oci/backup.sh > /dev/null
pg=$(docker ps -q --filter label=com.docker.compose.service=postgres)
docker exec "$pg" sh -c 'mv /usr/bin/psql /usr/bin/psql.real'
for evil in 'a[$(touch /tmp/pwned1)]' '$(touch /tmp/pwned2)' '5\n6' '08' '99999999999999999999999999'; do
  printf '%b\n' "$evil" | docker exec -i "$pg" sh -c 'cat > /tmp/evil; printf "#!/bin/sh\ncat /tmp/evil\n" > /usr/bin/psql; chmod 755 /usr/bin/psql'
  docker exec "$pg" psql | head -2
  sudo $oci/backup.sh >/tmp/e1 2>&1; a=$?; sudo $oci/restore.sh >/tmp/e2 2>&1; b=$?
  res "④ psql 이 '$evil' 를 줌: backup $a, restore $b, 실행됨 $(ls /tmp/pwned* 2>/dev/null | wc -l)"; tail -2 /tmp/e1 /tmp/e2
done
docker exec "$pg" sh -c 'mv -f /usr/bin/psql.real /usr/bin/psql'

echo "=== ⑤ 겹쳐 돌기"
psql_ -d openpickle -c "CREATE TABLE blob(b bytea); ALTER TABLE blob ALTER b SET STORAGE EXTERNAL; INSERT INTO blob SELECT (SELECT string_agg(sha256((g*100000+i)::text::bytea), ''::bytea) FROM generate_series(1,3000) i) FROM generate_series(1,1500) g"
for round in 1 2 3 4 5 6; do
  sudo sh -c "rm -f $bdir/*"; sudo truncate -s 0 /var/log/open-pickle-backup.log
  (for i in $(seq 40); do psql_ -d openpickle -c "INSERT INTO blob VALUES (sha256('$round$i'))" -c "UPDATE messages SET created_at = created_at" >/dev/null 2>&1; done) &
  while [ "$(date +%N | cut -c1)" != 1 ]; do sleep 0.02; done
  cronline & p1=$!; cronline & p2=$!; wait $p1; c1=$?; wait $p2; c2=$?; wait
  bad=0; for d in $(sudo sh -c "ls $bdir/*.dump 2>/dev/null"); do sudo cat $d | docker exec -i "$pg" pg_restore -f /dev/null 2>/dev/null || bad=$((bad+1)); done
  res "⑤ 같은 초에 둘($round): 종료 코드 $c1 $c2, 남은 .dump $(sudo sh -c "ls $bdir/*.dump 2>/dev/null | wc -l"), 깨진 것 $bad, .part $(sudo sh -c "ls $bdir/*.part 2>/dev/null | wc -l"), 검증 통과 $(sudo grep -c '검증 통과' /var/log/open-pickle-backup.log), 남은 DB $(dbs)"
  [ $round = 1 ] && sudo cat /var/log/open-pickle-backup.log
done
echo "=== 겹친 이름표"
sudo sh -c "rm -f $bdir/*"; docker create --label com.docker.compose.project=open-pickle-prod --label com.docker.compose.service=postgres --label com.docker.compose.oneoff=False redis:7-alpine >/dev/null
sudo $oci/backup.sh > /tmp/e1 2>&1; res "이름표가 같은 멈춘 컨테이너가 더 있으면 backup 종료 코드 $?: $(tail -1 /tmp/e1)"
