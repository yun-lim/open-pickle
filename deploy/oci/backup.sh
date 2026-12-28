#!/usr/bin/env bash
# OCI Postgres 를 pg_dump 사용자 지정 형식(-Fc)으로 백업한다. 매일 돌게 거는 것은 daily-backup.sh 가 한다.
# 사용법은 같은 폴더의 README.md 를 본다.
set -euo pipefail
umask 077

BACKUP_DIR="${BACKUP_DIR:-/root/open-pickle-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"
DB_USER="${DB_USER:-openpickle}"
DB_NAME="${DB_NAME:-openpickle}"

usage() {
  cat <<'USAGE'
사용법: backup.sh
  환경 변수
    BACKUP_DIR      백업 파일을 둘 폴더 (기본: /root/open-pickle-backups)
    RETENTION_DAYS  보관 일수. 이보다 오래된 .dump 는 지운다 (기본: 7)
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

case "$RETENTION_DAYS" in
  '' | *[!0-9]*)
    echo "RETENTION_DAYS 는 1 이상의 정수여야 합니다: $RETENTION_DAYS" >&2
    exit 2
    ;;
esac
if [ "$RETENTION_DAYS" -lt 1 ]; then
  echo "RETENTION_DAYS 는 1 이상의 정수여야 합니다: $RETENTION_DAYS" >&2
  exit 2
fi

if ! mkdir -p -- "$BACKUP_DIR"; then
  echo "[backup] 백업 폴더를 만들지 못했습니다: $BACKUP_DIR (sudo 로 실행해야 하나요?)" >&2
  exit 1
fi
chmod 700 -- "$BACKUP_DIR"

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

cleanup() {
  local rc=$?
  if [ -e "$tmp" ]; then
    rm -f -- "$tmp"
    echo "[backup] 실패: 만들다 만 파일을 지웠습니다: $tmp" >&2
  fi
  exit "$rc"
}
trap cleanup EXIT
# 전원이 꺼지거나 강제로 끝나 지우지 못한 파일. 지금 도는 다른 백업의 것은 두려고 하루 지난 것만 지운다.
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump.part' -mmin +1440 -delete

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
mv -f -- "$tmp" "$final"
echo "[backup] 저장 완료: $final ($(wc -c <"$final" | tr -d ' ') bytes)"

# RETENTION_DAYS 일 이상 지난 .dump 를 지운다.
# GNU find 의 -mtime +N 은 N 일(24시간 단위, 내림)을 넘긴 파일과 일치하므로,
# N 일 동안 보관하려면 +(RETENTION_DAYS - 1) 로 찾는다. (RETENTION_DAYS=1 → +0)
deleted=0
while IFS= read -r -d '' old; do
  rm -f -- "$old"
  echo "[backup] 보관 기간(${RETENTION_DAYS}일) 지나 삭제: $old"
  deleted=$((deleted + 1))
done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -mtime "+$((RETENTION_DAYS - 1))" -print0)

kept=0
while IFS= read -r -d '' _; do
  kept=$((kept + 1))
done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -print0)
echo "[backup] 정리 완료: 삭제 ${deleted}개, 남은 백업 ${kept}개"
