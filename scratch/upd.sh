#!/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0
umask 077

REPO=https://github.com/yun-lim/open-pickle.git
SRC=/opt/open-pickle/src
SETTINGS=/home/live/open-pickle/deploy/oci/.env
LOGS=/var/log/open-pickle-update
BACKUP=/usr/local/lib/open-pickle/backup.sh

fail() { echo "FAILED $*"; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "root 로만 돌릴 수 있습니다"

if [[ "$#" -eq 1 && "$1" =~ ^[0-9a-f]{40}$ ]]; then
  install -d -m 755 -o root -g root "$LOGS"
  systemctl is-active --quiet open-pickle-update && fail "이미 올리는 중입니다"
  install -m 644 -o root -g root /dev/null "$LOGS/last.log"
  exec systemd-run --quiet --collect --unit=open-pickle-update -p RuntimeMaxSec=5400 \
    -p "StandardOutput=append:$LOGS/last.log" -p "StandardError=append:$LOGS/last.log" \
    "$(readlink -f "$0")" run "$1"
fi
[[ "$#" -eq 2 && "$1" == run && "$2" =~ ^[0-9a-f]{40}$ ]] || fail "사용법: open-pickle-update <커밋 40자>"
SHA=$2
echo "START $SHA $(date -u +%FT%TZ)"
trap 'code=$?; [ "$code" -eq 0 ] || echo "EXIT $code"' EXIT

container() { # $1=서비스, $2=--all 이면 멈춘 것도 찾는다
  docker ps --quiet ${2:-} --filter label=com.docker.compose.project=open-pickle-prod \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False | sed -n 1p
}
setting_of() { # $1=컨테이너 $2=이름
  docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n "s/^$2=//p"
}
API=$(container api --all); DB=$(container postgres)
[ -n "$API" ] && [ -n "$DB" ] || fail "설치된 오픈 피클이나 켜진 DB 를 찾지 못했습니다"
db() { timeout -k 5 60 docker exec -i "$DB" psql -U openpickle -d openpickle -Atc "$1" </dev/null; }
count() {
  local t n
  for t in conversations messages memories schedules approvals devices; do
    n=$(db "select count(*) from $t") && [[ "$n" =~ ^[0-9]+$ ]] || return 1
    echo "$t $n"
  done
}
[ "$(db "select 1")" = 1 ] || fail "DB 가 답하지 않습니다"

if [ ! -d "$SRC/.git" ]; then
  install -d -m 700 -o root -g root "$(dirname "$SRC")"
  rm -rf "$SRC"
  timeout -k 10 300 git clone --quiet --no-checkout --no-tags --single-branch --branch main "$REPO" "$SRC"
fi
timeout -k 10 300 git -C "$SRC" fetch --quiet --no-tags "$REPO" +refs/heads/main:refs/remotes/origin/main
main_commits=$(git -C "$SRC" rev-list --first-parent refs/remotes/origin/main)
grep -qx "$SHA" <<<"$main_commits" || fail "main 에 합쳐진 버전이 아닙니다"
now=$(setting_of "$API" OPEN_PICKLE_VERSION); now=${now#0.1.0+}
[[ "$now" =~ ^[0-9a-f]{7,40}$ ]] || fail "지금 도는 버전을 알 수 없습니다"
now=$(git -C "$SRC" rev-parse --verify --quiet "$now^{commit}") || fail "지금 도는 버전을 main 에서 찾지 못했습니다"
git -C "$SRC" merge-base --is-ancestor "$now" "$SHA" || fail "지금 도는 버전보다 옛 버전입니다"
echo "VERSION ${now:0:8} -> ${SHA:0:8}"

settings=$(runuser -u live -- cat "$SETTINGS") || fail "설정을 읽지 못했습니다"
n=0
while IFS= read -r line; do
  n=$((n + 1))
  [[ -z "$line" || "$line" == \#* ]] && continue
  [[ "$line" =~ ^(OPEN_PICKLE_[A-Z0-9_]+|POSTGRES_PASSWORD|DEEPSEEK_API_KEY)=[A-Za-z0-9_./:@%+,=?\&~-]*$ ]] \
    || fail "설정의 $n 번째 줄을 쓸 수 없습니다"
done <<<"$settings"
value() { sed -n "s/^$1=//p" <<<"$settings" | tail -n 1; }
[[ "$(value OPEN_PICKLE_HOST_PORT)" =~ ^[0-9]{2,5}$ ]] || fail "OPEN_PICKLE_HOST_PORT 가 숫자가 아닙니다"
[ -n "$(value OPEN_PICKLE_API_TOKEN)" ] || fail "OPEN_PICKLE_API_TOKEN 이 없습니다"
[ -n "$(value POSTGRES_PASSWORD)" ] && [ "$(value POSTGRES_PASSWORD)" = "$(setting_of "$DB" POSTGRES_PASSWORD)" ] || fail "DB 의 비밀번호가 지금과 다릅니다"
[ -n "$(value OPEN_PICKLE_VAULT_KEY)" ] && [ "$(value OPEN_PICKLE_VAULT_KEY)" = "$(setting_of "$API" OPEN_PICKLE_VAULT_KEY)" ] || fail "볼트의 열쇠가 지금과 다릅니다"

free=$(df --output=avail -k "$SRC" | tail -n 1)
[ "$free" -gt 5000000 ] || fail "디스크가 모자랍니다"
umask 022
git -C "$SRC" checkout --quiet --force --detach "$SHA"
git -C "$SRC" clean -ffdxq
[ "$(git -C "$SRC" rev-parse HEAD)" = "$SHA" ] && [ -z "$(git -C "$SRC" status --porcelain)" ] || fail "받은 파일이 다릅니다"
install -m 600 /dev/null "$SRC/deploy/oci/.env"
printf '%s\n' "$settings" >"$SRC/deploy/oci/.env"
(cd "$SRC/deploy/oci" && timeout -k 30 1500 docker compose build </dev/null) || fail "이미지를 만들지 못했습니다"

alive() { curl --fail --silent --max-time 10 --retry 3 --retry-delay 5 --retry-all-errors --output /dev/null \
  "http://127.0.0.1:$(value OPEN_PICKLE_HOST_PORT)/health"; }
for _ in $(seq 90); do
  busy=$(db "select count(*) from tasks where status in ('queued','running') and updated_at > now() - interval '3 hours'") || fail "DB 가 답하지 않습니다"
  [ "$busy" = 0 ] && break
  alive || { echo "서버가 답하지 않아 기다리지 않습니다"; busy=0; break; }
  echo "WAIT $busy"; sleep 10
done
[ "$busy" = 0 ] || fail "15분이 지나도 답하는 중입니다"

timeout -k 30 900 "$BACKUP" || fail "백업이 끝나지 않았습니다"
kept=$(ls -t /root/open-pickle-backups/openpickle-*.dump 2>/dev/null | sed -n 1p) || true
[ -s "$kept" ] || fail "백업 파일이 없습니다"
echo "BACKUP $kept $(stat -c %s "$kept")"
before=$(count) || fail "자료를 세지 못했습니다"
echo "-- before"; echo "$before"

started=$SECONDS
(cd "$SRC/deploy/oci" && timeout -k 60 900 ./install.sh </dev/null) || fail "설치하지 못했습니다. 백업: $kept"
echo "INSTALL $((SECONDS - started))s"
API=$(container api); DB=$(container postgres)
after=$(count) || fail "올린 뒤 자료를 세지 못했습니다. 백업: $kept"
echo "-- after"; echo "$after"
for t in messages memories; do
  [ "$(sed -n "s/^$t //p" <<<"$after")" -ge "$(sed -n "s/^$t //p" <<<"$before")" ] || fail "$t 가 줄었습니다. 백업: $kept"
done
now=$(setting_of "$API" OPEN_PICKLE_VERSION); now=${now#0.1.0+}
[[ "$now" =~ ^[0-9a-f]{7,40}$ && "$SHA" == "$now"* ]] || fail "올린 버전이 돌고 있지 않습니다. 백업: $kept"
docker ps --filter label=com.docker.compose.project=open-pickle-prod --format '{{.Names}} {{.Status}}'
echo "DONE $SHA $(date -u +%FT%TZ)"
