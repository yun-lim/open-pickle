#!/usr/bin/env bash
# OCI Postgres 를 pg_dump 사용자 지정 형식(-Fc)으로 백업한다. 하루 한 번 cron 으로 돌린다.
# 사용법과 cron 예시는 같은 폴더의 README.md 를 본다.
set -euo pipefail
umask 077

ORIG_PWD="$PWD"
SCRIPT_DIR="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
cd -- "$SCRIPT_DIR"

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

# 상대 경로로 준 BACKUP_DIR 는 실행한 위치를 기준으로 삼는다.
case "$BACKUP_DIR" in
  /*) ;;
  *) BACKUP_DIR="$ORIG_PWD/$BACKUP_DIR" ;;
esac

if ! mkdir -p -- "$BACKUP_DIR"; then
  echo "[backup] 백업 폴더를 만들지 못했습니다: $BACKUP_DIR (sudo 로 실행해야 하나요?)" >&2
  exit 1
fi
chmod 700 -- "$BACKUP_DIR"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final="$BACKUP_DIR/openpickle-$stamp.dump"
if [ -e "$final" ]; then
  final="$BACKUP_DIR/openpickle-$stamp-$$.dump"
fi
tmp="$final.part"

cleanup() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ -e "$tmp" ]; then
    rm -f -- "$tmp"
    echo "[backup] 실패(종료 코드 $rc): 불완전한 파일을 지웠습니다: $tmp" >&2
  fi
  exit "$rc"
}
trap cleanup EXIT

echo "[backup] $(date -u +%FT%TZ) pg_dump 시작: $DB_NAME → $final"
if ! docker compose exec -T postgres pg_dump -U "$DB_USER" -Fc "$DB_NAME" >"$tmp"; then
  echo "[backup] pg_dump 실패. postgres 컨테이너가 실행 중인지 확인하세요." >&2
  exit 1
fi

if [ ! -s "$tmp" ]; then
  echo "[backup] 빈 백업 파일이 나왔습니다: $tmp" >&2
  exit 1
fi
# pg_dump -Fc 파일은 'PGDMP' 로 시작한다. 잘린 파일을 걸러 낸다.
if [ "$(head -c 5 -- "$tmp")" != "PGDMP" ]; then
  echo "[backup] pg_dump 사용자 지정 형식(PGDMP)이 아닙니다: $tmp" >&2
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
