. ci184/lib.sh
mb() { echo $(( $1 / 1048576 ))MB; }
for ref in cc43d42 57089a9; do
  echo "=== 자리가 조금 모자란 서버의 스무 날: $ref"
  sudo sh -c "cd $oci && docker compose down -v" >/dev/null 2>&1
  sudo umount /mnt/pg 2>/dev/null; sudo losetup -D; sudo rm -f /mnt/pg.img; sudo truncate -s 8G /mnt/pg.img; sudo mkfs.ext4 -q -m 0 /mnt/pg.img
  loop=$(sudo losetup -f --show /mnt/pg.img); sudo mkdir -p /mnt/pg; sudo mount $loop /mnt/pg; sudo rmdir /mnt/pg/lost+found
  docker volume create --driver local --opt type=ext4 --opt device=$loop --label com.docker.compose.project=open-pickle-prod --label com.docker.compose.volume=pgdata open-pickle-prod_pgdata >/dev/null
  sudo $oci/install.sh 2>&1 | tail -1
  psql_ -d openpickle -c "CREATE TABLE blob(b bytea); ALTER TABLE blob ALTER b SET STORAGE EXTERNAL; INSERT INTO blob SELECT (SELECT string_agg(sha256((g*100000+i)::text::bytea), ''::bytea) FROM generate_series(1,32768) i) FROM generate_series(1,300) g"
  sudo mkdir -p /opt/rv; for f in backup restore; do git show $ref:deploy/oci/$f.sh | sudo tee /opt/rv/$f.sh >/dev/null; done; sudo chmod 755 /opt/rv/*.sh
  export BACKUP_DIR=/mnt/pg/backups
  day() { # cron 줄과 같게 한 번. 하루가 지난 것처럼 지난 파일의 시각을 하루씩 앞으로 민다.
    sudo sh -c "for f in $BACKUP_DIR/*.dump; do [ -e \"\$f\" ] && touch -d \"\$(stat -c %y \"\$f\") 1 day ago\" \"\$f\"; done" 2>/dev/null
    if [ $ref = cc43d42 ]; then sudo BACKUP_DIR=$BACKUP_DIR bash -c '/opt/rv/backup.sh && /opt/rv/restore.sh' >/tmp/day.txt 2>&1; else sudo BACKUP_DIR=$BACKUP_DIR /opt/rv/backup.sh >/tmp/day.txt 2>&1; fi; }
  for d in 1 2 3 4 5 6 7 8; do day; done
  avail() { df --output=avail -B1 /mnt/pg | tail -1; }
  size=$(psql_ -d postgres -c "SELECT pg_database_size('openpickle') * 6 / 5"); dump=$(sudo sh -c "stat -c %s $BACKUP_DIR/*.dump | tail -1")
  need=$((size + (size < 1073741824 ? size : 1073741824) + 536870912))
  res "[$ref] 평소: 백업 $(sudo sh -c "ls $BACKUP_DIR/*.dump | wc -l")개, 하나에 $(mb $dump), 남은 자리 $(mb $(avail)), 새 검증이 바라는 자리 $(mb $need)"
  sudo fallocate -l $(( $(avail) - need - dump + 50 * 1048576 )) /mnt/pg/filler; sync
  for d in $(seq 12); do day; rc=$?; res "[$ref] $d일째: 종료 $rc, 백업 $(sudo sh -c "ls $BACKUP_DIR/*.dump | wc -l")개, 오늘 것 $(grep -c '저장 완료' /tmp/day.txt), 남은 자리 $(mb $(avail)), $(grep -E '모자랍니다|통과|못했' /tmp/day.txt | tail -1 | cut -c1-90)"; done
done
