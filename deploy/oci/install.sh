#!/usr/bin/env bash
# 개인 런타임을 설치하거나 업데이트한다. 여러 번 실행해도 토큰과 데이터는 그대로다.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  umask 077
  cat > .env <<ENV
OPEN_PICKLE_API_TOKEN=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -hex 24)
OPEN_PICKLE_HOST_PORT=${OPEN_PICKLE_HOST_PORT:-8010}
OPEN_PICKLE_PUBLIC_BASE_URL=http://localhost:${OPEN_PICKLE_HOST_PORT:-8010}
DEEPSEEK_API_KEY=
ENV
fi

# 예전 버전에서 만든 .env 에는 볼트 키가 없다.
if ! grep -q '^OPEN_PICKLE_VAULT_KEY=' .env; then
  echo "OPEN_PICKLE_VAULT_KEY=$(openssl rand -hex 32)" >> .env
fi

# /health 의 version 에 나온다. 관리자 계정이 다른 계정의 저장소를 읽으므로 safe.directory 가 필요하다.
commit="$(git -c safe.directory='*' rev-parse --short HEAD 2>/dev/null || echo unknown)"
export OPEN_PICKLE_VERSION="0.1.0+${commit}"

docker compose build

# 하던 답과 뒤에서 하던 일이 끝난 뒤에 바꾼다. 끊긴 답은 새 서버가 이어서 하지만 뒤에서 하던 일은 멈춘다.
unfinished() {
  timeout -k 2 10 docker compose exec -T postgres psql -U openpickle -d openpickle -Atc \
    "SELECT count(*) FROM tasks WHERE status IN ('queued', 'running')" </dev/null 2>/dev/null || echo 0
}
wait_seconds="${OPEN_PICKLE_UPDATE_WAIT_SECONDS:-300}"
deadline=$((SECONDS + wait_seconds))
if [ -n "$(docker compose ps --status running --quiet api)" ] && [ "$(unfinished)" != 0 ]; then
  echo "하던 답이 끝나기를 기다립니다 (최대 ${wait_seconds}초)."
  while [ "$(unfinished)" != 0 ] && [ "$SECONDS" -lt "$deadline" ]; do sleep 1; done
fi

docker compose up --detach --wait --wait-timeout 180

port=$(sed -n 's/^OPEN_PICKLE_HOST_PORT=//p' .env)
curl --fail --silent --show-error --retry 20 --retry-delay 1 --retry-all-errors \
  "http://127.0.0.1:${port}/health"
echo
./daily-backup.sh || true
echo "설치가 끝났습니다. 앱에 넣을 토큰은 이 서버의 $(pwd)/.env 에 있습니다."
