#!/usr/bin/env bash
# OCI Postgres 백업(.dump, pg_dump -Fc)을 검증하거나 실제로 복원한다.
#   기본(--verify): 임시 DB openpickle_restore_check 에 복원해 핵심 테이블 행 수를 원본과 비교만 하고 임시 DB 를 지운다.
#   --apply --yes : 본 DB 를 바꾼다. --yes 가 없으면 아무것도 하지 않고 거부한다.
set -euo pipefail
umask 077

BACKUP_DIR="${BACKUP_DIR:-/root/open-pickle-backups}"
DB_USER="${DB_USER:-openpickle}"
DB_NAME="${DB_NAME:-openpickle}"
SYSTEM_DB="postgres"
CHECK_DB="openpickle_restore_check"
SWAP_DB="openpickle_restore_swap"
CORE_TABLES=(conversations messages files memories)

usage() {
  cat <<'USAGE'
사용법:
  restore.sh [--verify] [BACKUP.dump]   임시 DB 에 복원해 검증만 한다 (기본. 파일을 생략하면 BACKUP_DIR 의 최신 .dump)
  restore.sh --apply --yes BACKUP.dump  본 DB 를 실제로 바꾼다. api 를 멈추고 임시 DB 에 먼저 복원한 뒤 DB 이름을 맞바꾼다.

환경 변수:
  BACKUP_DIR   파일을 생략했을 때 최신 .dump 를 찾을 폴더 (기본: /root/open-pickle-backups)
USAGE
}

mode="verify"
confirmed=0
file=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --verify)
      mode="verify"
      shift
      ;;
    --apply)
      mode="apply"
      shift
      ;;
    --yes)
      confirmed=1
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    --)
      shift
      if [ "$#" -gt 0 ]; then
        if [ -n "$file" ] || [ "$#" -gt 1 ]; then
          echo "[restore] 파일은 하나만 받습니다." >&2
          exit 2
        fi
        file="$1"
        shift
      fi
      if [ "$#" -gt 0 ]; then
        echo "[restore] 알 수 없는 인자: $1" >&2
        exit 2
      fi
      ;;
    -*)
      echo "[restore] 알 수 없는 옵션: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [ -n "$file" ]; then
        echo "[restore] 파일은 하나만 받습니다: $file, $1" >&2
        exit 2
      fi
      file="$1"
      shift
      ;;
  esac
done

if [ "$mode" = "apply" ]; then
  if [ "$confirmed" -ne 1 ]; then
    echo "[restore] --apply 는 본 DB($DB_NAME)를 실제로 바꿉니다. --yes 를 함께 줘야 실행합니다." >&2
    echo "          검증만 하려면: restore.sh [BACKUP.dump]" >&2
    exit 2
  fi
elif [ "$confirmed" -eq 1 ]; then
  echo "[restore] --yes 는 --apply 와 함께만 씁니다." >&2
  exit 2
fi

if [ -z "$file" ]; then
  file="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -printf '%T@\t%p\n' 2>/dev/null | sort -nr | head -n 1 | cut -f 2- || true)"
  if [ -z "$file" ]; then
    echo "[restore] $BACKUP_DIR 에 .dump 파일이 없습니다." >&2
    exit 1
  fi
fi

if [ ! -f "$file" ]; then
  echo "[restore] 백업 파일이 없습니다: $file" >&2
  exit 1
fi
if [ ! -s "$file" ]; then
  echo "[restore] 백업 파일이 비어 있습니다: $file" >&2
  exit 1
fi
if [ "$(head -c 5 -- "$file")" != "PGDMP" ]; then
  echo "[restore] pg_dump 사용자 지정 형식(-Fc) 파일이 아닙니다: $file" >&2
  exit 1
fi

# 저장소의 compose 파일과 .env 를 읽지 않으려고 컨테이너를 이름표로 찾는다. cron 이 root 로 돌리기 때문이다.
container() { # $1=서비스
  docker ps --all --quiet --filter label=com.docker.compose.project=open-pickle-prod \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False
}
pg="$(container postgres)"
api="$(container api)"
if [ -z "$pg" ] || [ -z "$api" ]; then
  echo "[restore] postgres 나 api 컨테이너가 없습니다. install.sh 를 먼저 실행하세요." >&2
  exit 1
fi

drop_db() {
  # IF EXISTS 의 NOTICE 를 숨기려고 client_min_messages 를 낮춘다. psql stdin 은 문장마다 따로 실행된다.
  docker exec -i "$pg" psql -U "$DB_USER" -d "$SYSTEM_DB" -X -q -v ON_ERROR_STOP=1 >/dev/null <<SQL
SET client_min_messages TO warning;
DROP DATABASE IF EXISTS "$1" WITH (FORCE);
SQL
}

# 자리가 모자라 Postgres 가 죽으면 되살아날 때까지 지울 수 없다. 2분까지 다시 해 본다.
drop_db_later() {
  local try
  for try in $(seq 12); do
    if drop_db "$1" 2>/dev/null; then
      return 0
    fi
    [ "$try" -eq 12 ] || sleep 10
  done
  return 1
}

create_db() {
  docker exec -i "$pg" psql -U "$DB_USER" -d "$SYSTEM_DB" -X -q -v ON_ERROR_STOP=1 \
    -c "CREATE DATABASE \"$1\";" >/dev/null
}

system_number() { # $1=SELECT 문
  docker exec -i "$pg" psql -U "$DB_USER" -d "$SYSTEM_DB" -X -q -At -v ON_ERROR_STOP=1 -c "$1" | grep -xE '[0-9]+'
}

# DB 를 하나 더 만들 자리가 없으면 시작하지 않는다. Postgres 의 디스크가 가득 차면 서버까지 멈춘다.
need_space() { # $1=.dump 파일
  local size wal free
  size="$(system_number "SELECT pg_database_size('$DB_NAME') * 6 / 5")"
  # 새로 설치한 빈 DB 에 되돌릴 때처럼 백업이 지금 DB 보다 크면 백업을 풀었을 때의 크기로 본다. 색인 때문에 그보다 커진다.
  if [ "$(wc -c <"$1")" -gt "$size" ]; then
    size="$(($(docker exec -i "$pg" pg_restore -f - <"$1" | wc -c) * 3 / 2))"
  fi
  # 복원하는 동안 WAL 도 max_wal_size 안팎까지 쌓인다. 조금 넘을 수 있고 다른 프로그램도 쓰므로 512MB 를 더 남긴다.
  wal="$(system_number "SELECT pg_size_bytes(current_setting('max_wal_size'))")"
  size=$((size + (size < wal ? size : wal) + 512 * 1048576))
  free="$(docker exec -i "$pg" df --output=avail -B1 /var/lib/postgresql/data | grep -xE ' *[0-9]+')"
  if [ "$free" -lt "$size" ]; then
    echo "[restore] 디스크가 모자랍니다: $((free / 1048576))MB 남음, $((size / 1048576))MB 필요" >&2
    exit 1
  fi
}

restore_into() { # $1=대상 DB, $2=.dump 파일
  docker exec -i "$pg" pg_restore -U "$DB_USER" -d "$1" \
    --no-owner --no-privileges --exit-on-error <"$2"
}

# 숫자일 때만 받는다. bash 는 계산식에 든 글을 명령으로 실행할 수 있다.
table_count() { # $1=DB, $2=테이블
  docker exec -i "$pg" psql -U "$DB_USER" -d "$1" -X -q -At -v ON_ERROR_STOP=1 \
    -c "SELECT count(*) FROM public.\"$2\";" | grep -xE '[0-9]+'
}

cleanup_verify() {
  local rc=$?
  if drop_db_later "$CHECK_DB"; then
    echo "[restore] 임시 DB $CHECK_DB 를 지웠습니다."
  else
    echo "[restore] 경고: 임시 DB $CHECK_DB 를 지우지 못했습니다." >&2
  fi
  exit "$rc"
}

if [ "$mode" = "verify" ]; then
  echo "[restore] 검증 대상: $file"
  echo "[restore] 본 DB 는 건드리지 않고 임시 DB $CHECK_DB 에 복원해 봅니다."

  drop_db "$CHECK_DB"
  need_space "$file"
  create_db "$CHECK_DB"
  trap cleanup_verify EXIT

  restore_into "$CHECK_DB" "$file"
  echo "[restore] pg_restore 완료. 핵심 테이블 행 수를 원본과 비교합니다."
  echo
  printf '  %-14s %8s %8s %8s  %s\n' "table" "source" "restored" "diff" "result"
  failed=0
  for t in "${CORE_TABLES[@]}"; do
    src="$(table_count "$DB_NAME" "$t")"
    dst="$(table_count "$CHECK_DB" "$t")"
    diff=$((src - dst))
    if [ "$src" -eq "$dst" ]; then
      result="일치"
    elif [ "$dst" -eq 0 ] && [ "$src" -gt 0 ]; then
      result="실패: 복원된 행이 0"
      failed=1
    elif [ "$diff" -gt 0 ]; then
      # 백업 이후 원본에 새 행이 쌓이면 정상적으로 원본이 더 많다.
      result="참고: 백업 이후 원본에 ${diff}행 늘어남"
    else
      # 백업 이후 원본에서 행이 지워지면 정상적으로 원본이 더 적다.
      result="참고: 백업 이후 원본에서 $((-diff))행 줄어듦"
    fi
    printf '  %-14s %8s %8s %8s  %s\n' "$t" "$src" "$dst" "$diff" "$result"
  done
  echo
  if [ "$failed" -ne 0 ]; then
    echo "[restore] 검증 실패: 백업에 핵심 테이블 데이터가 빠져 있습니다." >&2
    exit 1
  fi
  echo "[restore] 검증 통과: 백업을 임시 DB 에 온전히 복원했습니다."
  exit 0
fi

# ---- 실제 복원(--apply --yes) ----
echo "[restore] 실제 복원: $file → 본 DB $DB_NAME"

api_stopped=0
swap_created=0
old_db=""
swap_done=0

# docker 는 기다리던 쪽이 끊겨도 멈추기를 계속한다. 그동안 켜면 켰다고 하고 곧 꺼지므로, 다 멈춘 뒤에 켜고 답하는지 본다.
start_api() {
  local try
  for try in 1 2 3; do
    if docker stop "$api" >/dev/null && docker start "$api" >/dev/null; then
      break
    fi
    [ "$try" -lt 3 ] || return 1
    sleep 2
  done
  for try in $(seq 30); do
    if docker exec "$api" python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

cleanup_apply() {
  local rc=$?
  # 여기서 또 끊기거나 SSH 가 끊겨 화면에 쓰지 못해도 api 를 켜는 데까지 간다.
  trap '' HUP INT TERM PIPE
  set +e
  if [ -n "$old_db" ] && [ "$swap_done" -ne 1 ]; then
    echo "[restore] 경고: DB 이름을 바꿨다는 답을 받지 못했습니다. $old_db 가 있으면 복원된 것이고, 없으면 바뀐 것이 없습니다." >&2
  fi
  if [ "$api_stopped" -eq 1 ]; then
    echo "[restore] api 를 다시 시작합니다. 멈추는 중이었으면 다 멈출 때까지 1분쯤 걸립니다."
    if start_api; then
      echo "[restore] api 를 다시 시작했고, 답하는 것을 확인했습니다."
    else
      echo "[restore] 경고: api 가 다시 켜진 것을 확인하지 못했습니다. docker ps 로 보고, 없으면 docker start $api 를 직접 실행하세요." >&2
      if [ "$rc" -eq 0 ]; then
        rc=1
      fi
    fi
  fi
  if [ "$swap_done" -ne 1 ] && [ "$swap_created" -eq 1 ] && ! drop_db_later "$SWAP_DB"; then
    echo "[restore] 경고: 임시 DB $SWAP_DB 를 지우지 못했습니다." >&2
  fi
  exit "$rc"
}
trap cleanup_apply EXIT

# 지난번에 지우지 못한 것이 자리를 차지하고 있을 수 있어 자리를 보기 전에 지운다.
drop_db "$SWAP_DB"
need_space "$file"
echo "[restore] 먼저 api 컨테이너를 멈춥니다."
# 멈추는 데 수십 초가 걸린다. 기다리다 끊겨도 다시 켜지게 먼저 적는다.
api_stopped=1
docker stop "$api" >/dev/null

echo "[restore] 임시 DB $SWAP_DB 에 먼저 복원합니다."
create_db "$SWAP_DB"
swap_created=1
restore_into "$SWAP_DB" "$file"

echo "[restore] 복원된 핵심 테이블 행 수:"
for t in "${CORE_TABLES[@]}"; do
  count="$(table_count "$SWAP_DB" "$t")"
  printf '  %-14s %8s\n' "$t" "$count"
done

old_db="${DB_NAME}_before_restore_$(date -u +%Y%m%dT%H%M%SZ)"
echo "[restore] DB 이름 바꾸기: $DB_NAME → $old_db, $SWAP_DB → $DB_NAME"
# 한 트랜잭션에서 바꾼다. 하나만 바뀌면 $DB_NAME DB 가 없어 서버가 켜지지 않는다.
docker exec -i "$pg" psql -U "$DB_USER" -d "$SYSTEM_DB" -X -q -1 -v ON_ERROR_STOP=1 \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DB_NAME' AND pid <> pg_backend_pid();" \
  -c "ALTER DATABASE \"$DB_NAME\" RENAME TO \"$old_db\";" \
  -c "ALTER DATABASE \"$SWAP_DB\" RENAME TO \"$DB_NAME\";" >/dev/null
swap_done=1

echo "[restore] 복원 완료. 이전 DB 는 $old_db 로 남겨 두었습니다."
echo "[restore] 새 DB 를 확인한 뒤 이전 DB 를 지우려면:"
echo "  docker compose exec -T postgres psql -U $DB_USER -d $SYSTEM_DB -c 'DROP DATABASE \"$old_db\";'"
