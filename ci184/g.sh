. ci184/lib.sh
mb() { echo $(( $1 / 1048576 ))MB; }
sudo truncate -s 6G /mnt/pg.img; sudo mkfs.ext4 -q -m 0 /mnt/pg.img
loop=$(sudo losetup -f --show /mnt/pg.img); sudo mkdir -p /mnt/pg; sudo mount $loop /mnt/pg; sudo rmdir /mnt/pg/lost+found
docker volume create --driver local --opt type=ext4 --opt device=$loop --label com.docker.compose.project=open-pickle-prod --label com.docker.compose.volume=pgdata open-pickle-prod_pgdata >/dev/null
sudo $oci/install.sh 2>&1 | tail -2; chat
psql_ -d openpickle -c "CREATE TABLE blob(b bytea); ALTER TABLE blob ALTER b SET STORAGE EXTERNAL; INSERT INTO blob SELECT (SELECT string_agg(sha256((g*100000+i)::text::bytea), ''::bytea) FROM generate_series(1,32768) i) FROM generate_series(1,100) g" -c CHECKPOINT
b=/mnt/pg/backups; avail() { df --output=avail -B1 /mnt/pg | tail -1; }
git show origin/main:deploy/oci/backup.sh | sudo tee $oci/backup-main.sh >/dev/null; git show 57089a9:deploy/oci/backup.sh | sudo tee $oci/backup-before.sh >/dev/null; sudo chmod 755 $oci/backup-*.sh
older() { sudo find $b -name '*.dump' -print0 | while IFS= read -r -d '' f; do sudo touch -d "@$(($(sudo stat -c %Y "$f") - 86400))" "$f"; done; }
kinds() { echo ".dump $(sudo find $b -name '*.dump' | wc -l)개, .unverified $(sudo find $b -name '*.dump.unverified' | wc -l)개, .part $(sudo find $b -name '*.part' | wc -l)개"; }
week() { sudo rm -rf $b /mnt/pg/filler; sudo BACKUP_DIR=$b $oci/backup.sh | tail -1; first=$(sudo ls $b); for n in 1 2 3 4 5 6; do sudo cp -p $b/$first $b/openpickle-old$n.dump; sudo touch -d "$n days ago" $b/openpickle-old$n.dump; done; }
days() { # 스크립트, 며칠, 까닭
  local s=$1 ok=0 made n rc
  for n in $(seq $2); do older; sudo find $b -name '*.unverified' -exec touch -d yesterday {} +; sudo touch /tmp/start; sleep 1; sudo BACKUP_DIR=$b $oci/$s > /tmp/day.txt 2>&1; rc=$?
    made=$(sudo find $b -type f -newer /tmp/start | wc -l); ok=$((ok + made)); res "[$s] $3 $n일째: 종료 $rc, 새 백업 $made, $(kinds), 남은 자리 $(mb $(avail)), $(grep -E '모자랍니다|error' /tmp/day.txt | tail -1 | cut -c1-80)"; done
  res "[$s] $3 $2일 가운데 $ok일 백업함, 첫 검증본 $(sudo test -e $b/$first && echo 남음 || echo 지워짐)"
}
echo "=== 백업할 자리는 있고 복원해 볼 자리는 모자란 날이 이어짐"
week; sudo fallocate -l $(( $(avail) - 700 * 1048576 )) /mnt/pg/filler; res "남긴 자리 $(mb $(avail)), $(kinds)"
days backup.sh 12 "자리 모자람"
echo "=== 자리가 생긴 뒤"
sudo rm /mnt/pg/filler; days backup.sh 2 "자리가 생김"
echo "=== 복원되지 않는 날이 이어짐"
psql_ -d openpickle <<'S'
CREATE TABLE words (word text); INSERT INTO words VALUES ('a');
CREATE FUNCTION first_word(text) RETURNS text LANGUAGE sql IMMUTABLE AS 'SELECT word FROM words';
CREATE TABLE notes (note text); INSERT INTO notes VALUES ('a'); CREATE INDEX ON notes (first_word(note));
S
first=$(sudo sh -c "ls -t $b/*.dump" | head -1 | xargs basename); days backup.sh 12 "깨짐"
psql_ -d openpickle -c 'DROP TABLE notes, words' -c 'DROP FUNCTION first_word'
echo "=== 한 번도 통과하지 못하다가 처음 통과한 날"
mkdir -p /tmp/fake; printf '#!/bin/bash\ncase "$*" in *" df "*) echo 1000 ;; *) exec /usr/bin/docker "$@" ;; esac\n' > /tmp/fake/docker; chmod 755 /tmp/fake/docker
sudo rm -rf $b; sudo env PATH=/tmp/fake:$PATH BACKUP_DIR=$b $oci/backup.sh >/dev/null 2>&1; res "통과하지 못함: $(kinds)"
sudo BACKUP_DIR=$b $oci/backup.sh > /tmp/day.txt 2>&1; res "통과한 날: 종료 $?, $(kinds)"
sudo find $b -name '*.unverified' -exec touch -d '8 days ago' {} +; sudo BACKUP_DIR=$b $oci/backup.sh > /tmp/day.txt 2>&1; res "여드레 뒤: 종료 $?, $(kinds)"
sudo env PATH=/tmp/fake:$PATH BACKUP_DIR=$b $oci/backup.sh >/dev/null 2>&1; u=$(sudo find $b -name '*.unverified'); sudo $oci/restore.sh --apply --yes "$u" > /tmp/u.txt 2>&1; res ".unverified 로 되돌리기: 종료 $?, health $(health), 대화 $(count)"
