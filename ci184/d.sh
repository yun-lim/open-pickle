. ci184/lib.sh
mb() { echo $(( $1 / 1048576 ))MB; }
sudo $oci/install.sh 2>&1 | tail -3
chat
echo "=== 겹쳐 도는 백업"
sudo $oci/backup.sh > /tmp/1 2>&1 & p=$!; sudo $oci/backup.sh > /tmp/2 2>&1; b=$?; wait $p; a=$?
res "동시에 둘: 종료 $a $b, $(grep -h '다른 백업' /tmp/1 /tmp/2), 온전한 것 $(sudo sh -c "ls $bdir/*.dump | wc -l")개, .part $(sudo sh -c "ls $bdir/*.part 2>/dev/null | wc -l")개"
echo "=== 라이브의 cron 줄(backup.sh && restore.sh)로 새 두 파일을"
sudo mkdir -p /root/open-pickle-backup-bin && sudo install -m 755 $oci/backup.sh $oci/restore.sh /root/open-pickle-backup-bin/
sudo truncate -s 0 /var/log/open-pickle-backup.log
sudo env -i PATH=/usr/bin:/bin sh -c '/root/open-pickle-backup-bin/backup.sh >> /var/log/open-pickle-backup.log 2>&1 && /root/open-pickle-backup-bin/restore.sh >> /var/log/open-pickle-backup.log 2>&1'; res "라이브 줄 종료 $?, 검증 통과 $(sudo grep -c '검증 통과' /var/log/open-pickle-backup.log)번"
for v in 0 08 -1 x ''; do sudo KEEP_LAST="$v" $oci/backup.sh >/tmp/k 2>&1; res "KEEP_LAST='$v' 종료 $? $(head -1 /tmp/k | cut -c1-80)"; done
echo "=== 백업을 풀었을 때의 크기와 복원한 DB 의 크기"
conv=$(psql_ -d openpickle -c "SELECT conversation_id FROM messages LIMIT 1")
psql_ -d openpickle -c "SELECT string_agg(column_name || ' ' || data_type || ' ' || is_nullable, ', ' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_name = 'messages' AND table_schema = 'public'"
psql_ -d openpickle <<S
CREATE TEMP TABLE one AS SELECT * FROM messages LIMIT 1;
CREATE FUNCTION pg_temp.words(n int) RETURNS text LANGUAGE sql VOLATILE AS \$\$ SELECT string_agg(chr(44032 + floor(random() * 2000)::int) || chr(44032 + floor(random() * 2000)::int) || CASE WHEN i % 7 = 0 THEN '. ' ELSE ' ' END, '') FROM generate_series(1, n) i \$\$;
DO \$\$
DECLARE cols text; vals text;
BEGIN
  SELECT string_agg(quote_ident(column_name), ','), string_agg(CASE column_name WHEN 'id' THEN '''msg_x'' || g' WHEN 'text' THEN 'pg_temp.words(20 + g % 300)' ELSE quote_ident(column_name) END, ',')
    INTO cols, vals FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'messages' AND is_generated = 'NEVER' AND is_identity = 'NO';
  EXECUTE format('INSERT INTO messages (%s) SELECT %s FROM one, generate_series(1, 60000) g', cols, vals);
END \$\$;
S
pg=$(docker ps -q --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=postgres)
sudo sh -c "rm -f $bdir/*"; sudo $oci/backup.sh | tail -3; f=$(sudo sh -c "ls $bdir/*.dump")
plain=$(sudo cat $f | docker exec -i $pg pg_restore -f - | wc -c)
psql_ -d postgres -c "CREATE DATABASE ratio"; sudo cat $f | docker exec -i $pg pg_restore -U openpickle -d ratio --no-owner --no-privileges --exit-on-error
res "글이 많은 DB: 메시지 $(count)개, 지금 DB $(mb $(psql_ -d postgres -c "SELECT pg_database_size('openpickle')")), 백업 $(mb $(sudo stat -c %s $f)), 풀면 $(mb $plain), 복원한 DB $(mb $(psql_ -d postgres -c "SELECT pg_database_size('ratio')"))"
psql_ -d postgres -c "DROP DATABASE ratio"
for mb in 900 600; do
echo "=== 큰 백업을 새 DB 에 되돌릴 때 자리가 모자라면"
sudo cp $f /root/big.dump
sudo sh -c "cd $oci && docker compose down -v" >/dev/null 2>&1
sudo umount /mnt/pg 2>/dev/null; sudo losetup -D; sudo rm -f /mnt/pg.img; sudo truncate -s ${mb}M /mnt/pg.img; sudo mkfs.ext4 -q -m 0 /mnt/pg.img; loop=$(sudo losetup -f --show /mnt/pg.img); sudo mkdir -p /mnt/pg; sudo mount $loop /mnt/pg; sudo rmdir /mnt/pg/lost+found
docker volume create --driver local --opt type=ext4 --opt device=$loop --label com.docker.compose.project=open-pickle-prod --label com.docker.compose.volume=pgdata open-pickle-prod_pgdata >/dev/null
sudo $oci/install.sh 2>&1 | tail -1
res "새 DB $(mb $(psql_ -d postgres -c "SELECT pg_database_size('openpickle')")), 백업 $(mb $(sudo stat -c %s /root/big.dump)), 남은 자리 $(mb $(df --output=avail -B1 /mnt/pg | tail -1))"
sudo $oci/restore.sh --apply --yes /root/big.dump; res "--apply 종료 $?, health $(health), DB $(dbs), 대화 $(count)"
sudo $oci/restore.sh /root/big.dump; res "검증 종료 $?, health $(health), DB $(dbs)"
done
