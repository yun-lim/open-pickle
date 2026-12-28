# 검토용. 저장소 루트에서 source 한다.
set -uo pipefail
root=$PWD; oci=$root/deploy/oci; cron=/etc/cron.d/open-pickle-backup; bdir=/root/open-pickle-backups
res() { echo "RES $*"; }
psql_() { docker exec -i "$(docker ps -q --filter label=com.docker.compose.project=open-pickle-prod --filter label=com.docker.compose.service=postgres)" psql -U openpickle -X -q -At "$@"; }
count() { psql_ -d openpickle -c "SELECT count(*) FROM messages" 2>&1; }
dbs() { psql_ -d postgres -c "SELECT string_agg(datname, ',' ORDER BY datname) FROM pg_database WHERE datname LIKE 'openpickle%'" 2>&1; }
chat() {
  local token; token=$(sudo sed -n 's/^OPEN_PICKLE_API_TOKEN=//p' $oci/.env)
  for i in 1 2 3; do curl -fsS http://127.0.0.1:8010/api/v1/chat/messages -H "Authorization: Bearer $token" -H 'Content-Type: application/json' -d "{\"text\":\"안녕 $i\"}" >/dev/null; sleep 3; done
}
health() { curl -fsS -m 5 --retry 15 --retry-delay 1 --retry-all-errors http://127.0.0.1:8010/health 2>/dev/null | jq -r .status; }
# cron 이 하는 것과 같이 빈 환경에서 cron 줄을 돌린다.
cronline() { sudo env -i PATH=/usr/bin:/bin bash -c "$(sudo sed -n 's/^[0-9].* root //p' $cron)"; }
