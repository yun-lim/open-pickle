. ci184/lib.sh
mb() { echo $(( $1 / 1048576 ))MB; }
for gb in 300 1200 less; do
  LESS=""; [ $gb = less ] && { LESS=1; gb=300; }
  echo "=== DB ${gb}MB"
  sudo sh -c "cd $oci && docker compose down -v" >/dev/null 2>&1
  sudo umount /mnt/pg 2>/dev/null; sudo losetup -D; sudo rm -f /mnt/pg.img; sudo truncate -s 6G /mnt/pg.img; sudo mkfs.ext4 -q -m 0 /mnt/pg.img
  loop=$(sudo losetup -f --show /mnt/pg.img); sudo mkdir -p /mnt/pg; sudo mount $loop /mnt/pg; sudo rmdir /mnt/pg/lost+found
  docker volume create --driver local --opt type=ext4 --opt device=$loop --label com.docker.compose.project=open-pickle-prod --label com.docker.compose.volume=pgdata open-pickle-prod_pgdata >/dev/null
  sudo $oci/install.sh 2>&1 | tail -2
  psql_ -d openpickle -c "CREATE TABLE blob(b bytea); ALTER TABLE blob ALTER b SET STORAGE EXTERNAL; INSERT INTO blob SELECT (SELECT string_agg(sha256((g*100000+i)::text::bytea), ''::bytea) FROM generate_series(1,32768) i) FROM generate_series(1,$gb) g"
  sudo sh -c "mkdir -p $bdir; rm -f $bdir/*; docker exec $(docker ps -q --filter label=com.docker.compose.service=postgres) pg_dump -U openpickle -Fc openpickle > $bdir/openpickle-20261228T000000Z.dump"
  # 오래 조용하던 DB 처럼 WAL 을 줄여 둔다. 설정은 되돌린다.
  psql_ -d postgres -c "ALTER SYSTEM SET max_wal_size='96MB'" -c "SELECT pg_reload_conf()" >/dev/null; sleep 1
  for _ in $(seq 12); do psql_ -d openpickle -c "SELECT pg_switch_wal()" -c "UPDATE blob SET b=b WHERE false" -c CHECKPOINT >/dev/null; done
  psql_ -d postgres -c "ALTER SYSTEM RESET max_wal_size" -c "SELECT pg_reload_conf()" >/dev/null
  size=$(psql_ -d postgres -c "SELECT pg_database_size('openpickle')"); wal=$(psql_ -d postgres -c "SELECT sum(size) FROM pg_ls_waldir()")
  avail() { df --output=avail -B1 /mnt/pg | tail -1; }
  wal_max=1073741824; need=$((size * 6 / 5)); need=$((need + (need < wal_max ? need : wal_max) + 512 * 1048576)); [ -n "${LESS:-}" ] && need=$((size * 6 / 5)); fill=$(( $(avail) - need - 30 * 1048576 ))
  sudo fallocate -l $fill /mnt/pg/filler; sync
  res "DB $(mb $size), WAL $(mb $wal), 검사가 바라는 자리 $(mb $need), 남긴 자리 $(mb $(avail))"
  sudo mkdir -p $bdir; (while :; do avail; sleep 0.2; done) > /tmp/avail.txt & w=$!
  since=$(date -u +%FT%TZ); script=$oci/restore.sh; if [ -n "$LESS" ]; then sudo $script 2>&1 | tail -2; res "자리가 모자랄 때 검증: $(dbs), health $(health)"; sed 's/if \[ "$free" -lt "$size" \]/if false/' $script > $oci/unguarded.sh; chmod 755 $oci/unguarded.sh; script=$oci/unguarded.sh; fi
  t0=$SECONDS; sudo $script > /tmp/r.txt 2>&1; rc=$?; kill $w; res "검증에 걸린 시간 $((SECONDS - t0))초, 자리 확인을 뺐는지 ${LESS:-아니오}, 끝난 직후 DB $(dbs)"
  tail -6 /tmp/r.txt
  pg=$(docker ps -aq --filter label=com.docker.compose.service=postgres)
  res "검증 종료 $rc, 가장 적었던 자리 $(mb $(sort -n /tmp/avail.txt | head -1)), postgres 재시작 $(docker inspect -f '{{.RestartCount}}' $pg)"
  docker logs --since $since $pg 2>&1 | grep -E 'PANIC|No space|terminated|recovery|shut|FATAL' | sort | uniq -c | sort -rn | head -8
  sleep 60; res "그 뒤: health $(health), 대화 $(count), DB $(dbs), 자리 $(mb $(avail)), postgres $(docker inspect -f '{{.State.Status}}' $pg)"
done
sudo ln -s $oci/backup.sh /usr/local/sbin/pickle-backup; sudo rm -f /mnt/pg/filler; sudo /usr/local/sbin/pickle-backup > /tmp/l 2>&1; res "심볼릭 링크로 돌린 백업: 종료 $?, $(tail -1 /tmp/l)"
