#!/usr/bin/env bash
# OCI Postgres 를 pg_dump 사용자 지정 형식(-Fc)으로 백업한다. 매일 돌게 거는 것은 daily-backup.sh 가 한다.
# 사용법은 같은 폴더의 README.md 를 본다.
set -euo pipefail
umask 077

BACKUP_DIR="${BACKUP_DIR:-/root/open-pickle-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"
KEEP_LAST="${KEEP_LAST:-7}"
DB_USER="${DB_USER:-openpickle}"
DB_NAME="${DB_NAME:-openpickle}"

usage() {
  cat <<'USAGE'
사용법: backup.sh
  백업을 만들고, 임시 DB 에 복원해 본다(restore.sh). 통과하면 .dump 로 두고 오래된 .dump 를 지운다.
  통과하지 못하면 .dump.unverified 로 두고 .dump 는 지우지 않는다. .dump.unverified 는 가장 새것 하나만 남긴다.
  환경 변수
    BACKUP_DIR      백업 파일을 둘 폴더 (기본: /root/open-pickle-backups)
    RETENTION_DAYS  보관 일수. 이보다 오래된 .dump 는 지운다 (기본: 7)
    KEEP_LAST       나이와 관계없이 남길 최근 백업의 개수 (기본: 7)
USAGE
}

if [ "$#" -gt 0 ]; then
  case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "알 수 없는 인자: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
fi

for name in RETENTION_DAYS KEEP_LAST; do
  if ! [[ "${!name}" =~ ^[1-9][0-9]*$ ]]; then
    echo "$name 은 1 이상의 정수여야 합니다: ${!name}" >&2
    exit 2
  fi
done

if ! mkdir -p -- "$BACKUP_DIR"; then
  echo "[backup] 백업 폴더를 만들지 못했습니다: $BACKUP_DIR (sudo 로 실행해야 하나요?)" >&2
  exit 1
fi
chmod 700 -- "$BACKUP_DIR"
exec 9<"$BACKUP_DIR"
if ! flock -n 9; then
  echo "[backup] 다른 백업이 돌고 있어 시작하지 않습니다: $BACKUP_DIR" >&2
  exit 1
fi

# 저장소의 compose 파일과 .env 를 읽지 않으려고 컨테이너를 이름표로 찾는다. cron 이 root 로 돌리기 때문이다.
container() { # $1=서비스
  docker ps --all --quiet --filter label=com.docker.compose.project=open-pickle-prod \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False
}
pg="$(container postgres)"
if [ -z "$pg" ]; then
  echo "[backup] postgres 컨테이너가 없습니다. install.sh 를 먼저 실행하세요." >&2
  exit 1
fi

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final="$BACKUP_DIR/openpickle-$stamp.dump"
if [ -e "$final" ]; then
  final="$BACKUP_DIR/openpickle-$stamp-$$.dump"
fi
tmp="$final.part"
unverified="$final.unverified"

cleanup() {
  local rc=$?
  if [ -e "$tmp" ]; then
    rm -f -- "$tmp"
    echo "[backup] 실패: 만들다 만 파일을 지웠습니다: $tmp" >&2
  fi
  exit "$rc"
}
trap cleanup EXIT
# 지난번에 전원이 꺼지거나 강제로 끝나 지우지 못한 파일과 임시 DB. 자리를 차지한 채로 두면 다음 백업도 자리가 없어 실패한다.
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump.part' -delete
docker exec -e PGOPTIONS=--client-min-messages=warning "$pg" psql -U "$DB_USER" -d postgres -X -q \
  -c 'DROP DATABASE IF EXISTS openpickle_restore_check WITH (FORCE)' || true

echo "[backup] $(date -u +%FT%TZ) 시작: $DB_NAME → $final"

# 보통 DB 와 같은 디스크라 가득 채우면 서버까지 멈춘다. 압축되지 않는 사진은 백업이 원본보다 조금 크다.
# 컨테이너가 준 글은 숫자일 때만 받는다. bash 는 계산식에 든 글을 명령으로 실행할 수 있다.
db_size="$(docker exec "$pg" psql -U "$DB_USER" -d "$DB_NAME" -X -At \
  -c "SELECT pg_database_size(current_database()) * 6 / 5" | grep -xE '[0-9]+')" || {
  echo "[backup] DB 에 연결하지 못했습니다. postgres 컨테이너가 실행 중인지 확인하세요." >&2
  exit 1
}
free="$(df --output=avail -B1 -- "$BACKUP_DIR" | tail -n 1)"
if [ "$free" -lt "$db_size" ]; then
  echo "[backup] 디스크가 모자랍니다: $BACKUP_DIR 에 $((free / 1048576))MB 남음, $((db_size / 1048576))MB 필요. 지난 백업은 그대로 둡니다." >&2
  exit 1
fi

if ! docker exec "$pg" pg_dump -U "$DB_USER" -Fc "$DB_NAME" >"$tmp"; then
  echo "[backup] pg_dump 실패" >&2
  exit 1
fi
sync -- "$tmp"

# 끝까지 읽어 본다. 비었거나 잘렸거나 깨진 파일이면 여기서 끝나고, 지난 백업은 지우지 않는다.
if ! docker exec -i "$pg" pg_restore -f /dev/null <"$tmp"; then
  echo "[backup] 백업 파일이 온전하지 않습니다. 디스크가 모자라지 않은지 확인하세요." >&2
  exit 1
fi

chmod 600 -- "$tmp"
mv -f -- "$tmp" "$unverified"

# 읽히기만 하고 복원되지 않는 백업도 있다. 복원해 본 것만 .dump 로 부르고, 지난 .dump 는 통과한 날에만 지운다.
# 통과하지 못한 것은 새것 하나만 남긴다. 자리가 모자라 해 보지 못하는 날이 이어져도 쌓이지 않아 백업이 멈추지 않는다.
if ! "$(dirname "$(readlink -f "$0")")/restore.sh" --verify -- "$unverified"; then
  find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump.unverified' ! -name "${unverified##*/}" -delete
  echo "[backup] 복원 검증을 마치지 못했습니다. 새 백업은 $unverified 로 두고, 검증한 지난 백업은 지우지 않습니다." >&2
  exit 1
fi
mv -f -- "$unverified" "$final"
echo "[backup] 저장 완료: $final ($(wc -c <"$final" | tr -d ' ') bytes)"

# 최근 KEEP_LAST 개는 나이와 관계없이 두고, 나머지 가운데 RETENTION_DAYS 일 이상 지난 .dump 를 지운다. 나이만 보면 백업이
# 오래 멈췄다 되살아난 날에 지난 백업이 모두 지워진다. DB 를 잃고 다시 설치한 날이면 빈 백업만 남는다.
# GNU find 의 -mtime +N 은 N 일(24시간 단위, 내림)을 넘긴 파일과 일치하므로,
# N 일 동안 보관하려면 +(RETENTION_DAYS - 1) 로 찾는다. (RETENTION_DAYS=1 → +0)
deleted=0
while IFS= read -r -d '' old; do
  if [ -n "$(find "$old" -maxdepth 0 -mtime "+$((RETENTION_DAYS - 1))")" ]; then
    rm -f -- "$old"
    echo "[backup] 보관 기간(${RETENTION_DAYS}일) 지나 삭제: $old"
    deleted=$((deleted + 1))
  fi
done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -printf '%T@\t%p\0' |
  sort -znr | tail -zn "+$((KEEP_LAST + 1))" | cut -zf 2-)
# 한 번도 통과하지 못하다가 DB 를 잃었으면 대화는 여기에만 있다. 통과한 첫날 바로 지우지 않는다.
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump.unverified' -mtime "+$((RETENTION_DAYS - 1))" -delete

kept=0
while IFS= read -r -d '' _; do
  kept=$((kept + 1))
done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -print0)
echo "[backup] 정리 완료: 삭제 ${deleted}개, 남은 백업 ${kept}개"
