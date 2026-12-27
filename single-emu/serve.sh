#!/usr/bin/env bash
# serve.sh <python> <옛 서버 폴더>
cd "$(dirname "$0")"; export EMU_DIR="$PWD"; PY="$1"; OLD="$2"
export OPEN_PICKLE_API_TOKEN=single-smoke-token-0123456789 DEEPSEEK_API_KEY=fake OPEN_PICKLE_DEEPSEEK_BASE_URL=http://127.0.0.1:9000 OPEN_PICKLE_STORE=memory OPEN_PICKLE_EVENT_BUS=memory OPEN_PICKLE_TIDY_ENABLED=false
rm -f hold-* cut; echo 8002 > target
nohup python3 model.py > model.log 2>&1 &
nohup python3 proxy.py > proxy.log 2>&1 &
(cd ../server && PYTHONPATH="$EMU_DIR:." nohup "$PY" -m uvicorn emuapp:app --host 127.0.0.1 --port 8000 --timeout-keep-alive 330 > "$EMU_DIR/server.log" 2>&1 &)
(cd "$OLD/server" && PYTHONPATH=. nohup "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8002 --timeout-keep-alive 330 > "$EMU_DIR/old-server.log" 2>&1 &)
for p in 8000 8002; do for _ in $(seq 60); do curl -sf http://127.0.0.1:$p/health && break; sleep 2; done; done
