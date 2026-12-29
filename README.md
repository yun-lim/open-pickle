# 안 기어오르는 오픈 피클 (Open Pickle)

> **사용자가 100% 소유·제어하는 오픈소스 개인 AI 비서.**
> 얇은 Android 앱 + 내가 직접 돌리는 개인 런타임(FastAPI) + BYOK 멀티모델 라우터.

> 🤖 **AI 코딩 에이전트·기여자라면** → [`AGENTS.md`](AGENTS.md) (정체성·설계 원칙·현재 상태·작업 우선순위) · [`docs/status-and-gaps.md`](docs/status-and-gaps.md) (파일별 구현 상태 매트릭스·갭·합격 테스트)

---

## 왜 "안 기어오르는" 오픈 피클인가

- **내 위에 올라앉지 않는다.** 클라우드에 내 데이터를 넘기거나, 내 이름으로 말하거나, 내가 승인하지 않은 일을 하지 않는다.
- **100% 내 소유.** 대화 로그, 기억(메모리), API 키, 자동화 규칙은 전부 내 런타임(집 맥북 또는 내 OCI 서버)에만 있다.
- **BYOK (Bring Your Own Key).** 음성은 Gemini Live, 추론·비전·툴콜은 DeepSeek Flash 계열 등 — 프로바이더를 내가 골라 끼운다.
- **고위험 작업은 내 손으로.** 메시지 발송, 결제, 삭제, 공개 게시처럼 되돌리기 어려운 일은 항상 내 터치 승인을 거친다.
- **플랫폼 규칙을 지킨다.** 캡차·2단계 인증 같은 사람 확인을 우회하거나 자동 풀이하지 않는다. 대신 내 소유 기기(집 IP의 맥북)의 로그인된 브라우저 세션을 합법적으로 빌려 쓴다.

---

## 아키텍처 한눈에 보기

```text
┌────────────────────────────────────────────────────────────────────────────┐
│  Android — Thin APK (Kotlin + Jetpack Compose)                             │
│  ChatScreen · ApprovalCard · 받아쓰기 · BLE 허브(확장)                       │
│  모델 API 키 없음 · 대화 DB 없음 · Bearer 페어링 토큰만 보관                     │
└───────────────┬──────────────────────────────────────────┬─────────────────┘
                │ HTTPS REST  /api/v1/*                    │ WSS /ws/chat · /ws/voice
                ▼                                          ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  Open Pickle 개인 런타임 (FastAPI · OCI 또는 맥북 · docker compose)             │
│                                                                            │
│   API 레이어 ──► 오케스트레이터 ──► 승인 게이트 ──► 이벤트 버스(Redis Streams)    │
│                       │                 │                                  │
│        ┌──────────────┼─────────────────┼────────────────────┐             │
│        ▼              ▼                 ▼                    ▼             │
│   모델 라우터(BYOK)  메모리(pgvector  툴 레지스트리         스케줄러          │
│   · Gemini Live     + Postgres +    · Playwright 브라우저   (cron)          │
│   · DeepSeek Flash    Redis)          · 파일/CLI, 알림 …                    │
└────────┬───────────────────────────────────────────┬───────────────────────┘
         │ BYOK API 호출 (내 키)                       │ CDP (Tailscale 사설망)
         ▼                                           ▼
  Gemini Live / DeepSeek …                 내 소유 맥북의 Chrome (집 IP · 로그인 세션)
                                            사람 확인은 내가 직접 — 우회·자동 풀이 없음
```

자세한 설계는 [`docs/architecture.md`](docs/architecture.md), API 명세는 [`docs/openapi.yaml`](docs/openapi.yaml),
1주차 일정은 [`docs/week1-mvp.md`](docs/week1-mvp.md) 를 보세요.

---

## 저장소 구조

```text
open-pickle/
├── AGENTS.md                     ← AI 에이전트·기여자 진입점 (원칙·현재 상태·작업 우선순위)
├── README.md                     ← 이 문서
├── docs/
│   ├── architecture.md           ← 전체 설계 (컴포넌트·데이터 흐름·보안·확장점)
│   ├── openapi.yaml              ← 앱 ↔ 런타임 REST/WebSocket OpenAPI 3.1 명세
│   ├── status-and-gaps.md        ← 파일별 구현 상태 매트릭스·갭·합격 테스트
│   └── week1-mvp.md              ← Day 1~7 체크리스트와 완료 기준(DoD)
├── server/                       ← 개인 런타임 (Python 3.12 + FastAPI)
│   ├── pyproject.toml
│   ├── .env.example
│   ├── Dockerfile
│   ├── docker-compose.yml        ← api + postgres(pgvector) + redis
│   ├── db/init.sql               ← Postgres + pgvector 초기 스키마
│   └── app/
│       ├── main.py               ← health · chat · tasks · approvals · devices · voice · WS
│       ├── config.py             ← 환경 변수 설정 (pydantic-settings)
│       ├── schemas.py            ← API 스키마 (openapi.yaml 과 1:1)
│       ├── store.py              ← 저장소 인터페이스 + 인메모리 구현
│       ├── postgres_store.py     ← PostgreSQL 저장소 (OPEN_PICKLE_STORE=postgres)
│       ├── events.py             ← 인프로세스 이벤트 버스 (Day 2 Redis Streams로 교체)
│       ├── router/model_router.py← BYOK 프로바이더 인터페이스 + 라우터 (Stub/DeepSeek/Gemini Live)
│       └── tools/browser_worker.py ← 읽기 전용 웹 읽기(헤드리스 Chromium·SSRF 가드) + 맥북 Chrome CDP 워커 스텁
├── mac/                          ← 네이티브 맥 앱 (Swift). 만드는 법은 mac/README.md
└── android/                      ← Thin Android APK (Kotlin + Jetpack Compose)
    ├── settings.gradle.kts · build.gradle.kts · gradle.properties
    ├── gradle/libs.versions.toml
    └── app/
        ├── build.gradle.kts
        └── src/main/
            ├── AndroidManifest.xml
            ├── java/com/openpickle/app/
            │   ├── MainActivity.kt
            │   ├── data/RuntimeApiClient.kt
            │   ├── ui/ChatScreen.kt
            │   └── ui/Voice.kt
            └── res/ (strings · themes · network_security_config)
```

---

## 1주차 MVP 범위 (요약)

| 영역 | 1주차에 하는 것 | 상태 |
| --- | --- | --- |
| 런타임 API | 헬스체크, 채팅 접수, 스트리밍 WS, 태스크 조회, 승인/거절, 기기 알림 동기화 | 스캐폴딩 완료 |
| 모델 라우터 | BYOK 인터페이스 + StubProvider + DeepSeek(OpenAI 호환) 스트리밍 + Gemini Live 스텁 | 스캐폴딩 완료 |
| 승인 게이트 | 고위험 작업 → 승인 요청 → 터치 승인/거절/TTL 만료(기본 거절) | 스캐폴딩 완료 |
| Android 앱 | 하나로 이어지는 채팅(대화를 나누지 않으며 예약 결과도 여기로 온다), 승인 카드, WebSocket 스트리밍, 받아쓰기 | 스캐폴딩 완료 |
| Android 스케줄 | 한 번·매일·매주·매월·간격 스케줄을 만들고 고치고 켜고 끄고 지우고 지금 실행. 조건, 다음 실행, 마지막 결과 표시 | 단위 시험 통과, 기기 확인 전 |
| Android 볼트 | 저장한 항목의 이름·유형·허용 호스트·만든 날 표시, 확인을 받고 지우기, 추가, 값 고치기. 비서가 로그인 화면에서 멈추면 사이트가 적힌 카드에 아이디와 비밀번호만, 결제 화면이면 카드 번호와 유효기간만 적어 저장(CVC 는 저장하지 않음). 비서가 어느 항목을 언제 어느 사이트에 넣었는지 보기 | 단위 시험 통과, 기기 확인 전 |
| Android Google 연결 | 연결된 계정·연결한 날·빠진 권한 표시, 브라우저로 연결, 해제 | 단위 시험 통과, 기기 확인 전 |
| 브라우저 워커 | 읽기 전용 웹 읽기 툴 `browser_open_url`(헤드리스 Chromium, SSRF 가드, 도메인 허용목록). 본인 맥북 Chrome CDP 세션·사람 확인 인계는 스텁 | 읽기 v1 동작 |
| 저장소/이벤트 버스 | docker-compose(Postgres+pgvector, Redis) + 초기 스키마, Week 1 은 인메모리 구현 | 준비 완료 |

상세 체크리스트와 완료 기준은 [`docs/week1-mvp.md`](docs/week1-mvp.md).

---

## 빠른 시작

서버에 설치하려면 [`deploy/oci/README.md`](deploy/oci/README.md) 를 보세요. 아래는 개발용 실행 방법입니다.

### 1) 개인 런타임 — 로컬 실행

```bash
cd open-pickle/server
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,browser]"
playwright install chromium      # browser_open_url 툴용 헤드리스 Chromium (리눅스에서 시스템 라이브러리가 없으면: playwright install --with-deps chromium)
cp .env.example .env
# .env 에서 OPEN_PICKLE_API_TOKEN 을 반드시 바꾸세요.
# (선택) DEEPSEEK_API_KEY / GEMINI_API_KEY 를 넣으면 실제 모델이 붙습니다. 비워 두면 스텁 모델로 동작합니다.

docker compose up -d postgres redis     # 선택: 데이터를 유지하려면 .env 에 OPEN_PICKLE_STORE=postgres
uvicorn app.main:app --reload --port 8000
```

- API 문서(자동): <http://localhost:8000/docs>
- 헬스체크: <http://localhost:8000/health>

### 2) Docker Compose 로 한 번에

```bash
cd open-pickle/server
cp .env.example .env   # 토큰/키 설정
docker compose up --build -d
curl -s http://localhost:8000/health
```

### 3) Android 앱

```bash
# android/ 를 Android Studio 에서 열거나, Gradle 이 설치되어 있으면:
cd open-pickle/android
gradle wrapper          # wrapper 파일이 없는 경우 한 번 생성 (Android Studio 로 열면 자동 안내)
./gradlew :app:assembleDebug
```

- 런타임 주소/토큰은 `android/gradle.properties` 의 `openpickle.runtimeUrl`, `openpickle.apiToken` 으로 주입됩니다
  (개인 토큰은 커밋하지 말고 `~/.gradle/gradle.properties` 에 덮어쓰세요).
- 에뮬레이터에서 호스트 런타임: `http://10.0.2.2:8000`
- 실기기 + Tailscale: `https://<런타임-호스트>.ts.net` (HTTPS 강제, 평문은 localhost/10.0.2.2/*.ts.net 만 허용)
- 사이트가 로그인이나 사람 확인을 요구하면 채팅에 카드가 뜹니다. **직접 하기**를 누르면 폰에서 그 브라우저 화면을 직접 만지고, **끝났어요**를 누르면 비서가 이어서 합니다. HTTPS 연결에서만 되며, 화면과 입력한 글은 폰에 저장하지 않습니다.

### 4) 맥 앱

```bash
cd open-pickle/mac
./build-app.sh          # dist/Open Pickle.app
```

폰과 같은 채팅을 맥에서 이어 봅니다. 자세한 것은 [`mac/README.md`](mac/README.md) 를 보세요.

### 5) 동작 확인 (curl)

```bash
cd open-pickle/server
TOKEN=$(grep '^OPEN_PICKLE_API_TOKEN=' .env | cut -d= -f2-)

# 헬스체크
curl -s http://localhost:8000/health

# 1. 일반 채팅 (202 접수 → WS 로 스트리밍)
curl -s -X POST http://localhost:8000/api/v1/chat/messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"text":"안녕 오픈 피클, 오늘 할 일 정리해 줘"}'

# 2. 고위험 작업 승인 흐름 데모
curl -s -X POST http://localhost:8000/api/v1/chat/messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"text":"!demo-approval 받은편지함 정리 메일 발송"}'

# 3. 대기 중인 승인 확인 → 승인/거절
curl -s "http://localhost:8000/api/v1/approvals?status=pending" -H "Authorization: Bearer $TOKEN"
curl -s -X POST "http://localhost:8000/api/v1/approvals/<approval_id>/decision" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"decision":"approve","note":"확인 후 발송"}'

# 4. 태스크 상태
curl -s "http://localhost:8000/api/v1/tasks" -H "Authorization: Bearer $TOKEN"
```

WebSocket 스트리밍 (`websocat` 예시):

```bash
websocat "ws://localhost:8000/ws/chat?token=$TOKEN"
# 연결되면 session.ready 수신. 아래를 입력:
# {"type":"chat.message","text":"스트리밍 테스트"}
# → chat.accepted → chat.delta* → chat.completed → task.updated 수신
```

---

## 주요 환경 변수 (`server/.env.example`)

| 변수 | 설명 |
| --- | --- |
| `OPEN_PICKLE_API_TOKEN` | 앱 ↔ 런타임 공유 Bearer 토큰 (반드시 변경) |
| `OPEN_PICKLE_PUBLIC_BASE_URL` | 앱이 접속할 런타임 주소 (WS URL 계산에 사용) |
| `OPEN_PICKLE_DATABASE_URL` / `OPEN_PICKLE_REDIS_URL` | Postgres(pgvector) / Redis |
| `OPEN_PICKLE_EVENT_BUS` | 이벤트 버스: `memory`(기본, 인프로세스) 또는 `redis`(Redis Streams, `OPEN_PICKLE_REDIS_URL` 사용) |
| `GEMINI_API_KEY` | 음성(실시간) 프로바이더 키 (BYOK) |
| `DEEPSEEK_API_KEY` / `OPEN_PICKLE_DEEPSEEK_MODEL` | 추론·비전·툴콜 프로바이더 키와 모델 ID |
| `OPEN_PICKLE_MODEL_MAX_CONCURRENT` | 한 모델 서버에 한 번에 보내는 요청 수. 기본 1, `0` 이면 제한하지 않는다. 넘으면 채팅, 예약 실행, 맡긴 일, 기억 정리 순서로 기다린다 |
| `OPEN_PICKLE_MODEL_THINKING` | 답하기 전에 모델이 따로 생각할지. 기본 `true`. 답이 나아지지만 느려지고 토큰을 더 쓴다. 인사, 기억해 달라는 말, 한 번 알림, 날짜와 하루 일정을 묻는 짧은 말은 켜 두어도 생각하지 않고 바로 답한다 |
| `OPEN_PICKLE_REQUEST_TIMEOUT_SECONDS` | 모델 요청 하나의 제한 시간(초). 기본 60 |
| `OPEN_PICKLE_AGENT_MAX_STEPS` / `_SECONDS` / `_TOKENS` / `_SAME_FAILURES` | 메시지 하나를 처리하는 상한(기본 12단계, 300초, 450000토큰)과, 같은 실패가 몇 번 되풀이되면 멈출지(기본 3). `.env` 에 `OPEN_PICKLE_AGENT_MAX_SECONDS=180` 이나 `OPEN_PICKLE_AGENT_MAX_TOKENS=300000` 처럼 옛 기본값이 적혀 있으면 그 값이 쓰이므로, 새 기본값을 쓰려면 그 줄을 지운다 |
| `OPEN_PICKLE_FORCE_STUB_MODELS` | `true` 면 키가 있어도 스텁 모델로 응답 |
| `OPEN_PICKLE_APPROVAL_TTL_SECONDS` / `OPEN_PICKLE_BACKGROUND_APPROVAL_TTL_SECONDS` | 승인 카드가 기다리는 시간(초). 채팅은 기본 3600(1시간), 예약 실행과 맡긴 일은 기본 43200(12시간). 지나면 하지 않는다. 예전 `.env.example` 은 앞의 값을 300 으로 적어 두었다. `.env` 에 그 줄이 남아 있으면 그 값이 이겨 채팅의 카드가 5분 뒤에 닫히므로, 지우거나 3600 으로 바꾸고 서버를 다시 켠다 |
| `OPEN_PICKLE_JOB_MAX_STEPS` / `_SECONDS` / `_TOKENS` / `_RUNNING` | 뒤에서 하는 긴 작업 하나의 상한(기본 40단계, 1800초, 4000000토큰)과 함께 실행할 개수(기본 2) |
| `OPEN_PICKLE_AWS_ACCESS_KEY_ID` / `OPEN_PICKLE_AWS_SECRET_ACCESS_KEY` / `OPEN_PICKLE_IMAGE_BUCKET` | 그림과 영상 만들기에 쓸 AWS 키와 S3 버킷. 셋을 함께 정하고, 비우면 그림과 영상 툴이 없고, 사진에 글자를 넣는 것만 된다. 값은 [`deploy/aws/setup.sh`](deploy/aws/README.md) 가 만든다. 흔한 이름 `AWS_ACCESS_KEY_ID` 는 읽지 않는다 |
| `OPEN_PICKLE_IMAGE_MODEL` / `_STEPS` | AWS 에 올린 그림 모델(기본 `black-forest-labs/FLUX.2-klein-4B`)과 그림 하나를 다듬는 횟수(기본 4, `0` 이면 모델의 기본값) |
| `OPEN_PICKLE_IMAGE_DAILY_COUNT` / `_DAILY_MINUTES` | 하루(한국 시각)에 그릴 장수(기본 20)와 그림 서버(GPU)를 켜 둘 시간(기본 120분) |
| `OPEN_PICKLE_IMAGE_WARM_UP_MINUTES` / `_KEEP_WARM_MINUTES` | 그림 서버가 켜지는 데 걸리는 시간(기본 10분)과 마지막 그림 뒤에 켜 두는 시간(기본 15분). 앞의 것은 사용자에게 말하고 하루 상한을 셀 때 쓰므로 [실제로 잰 값](deploy/aws/README.md#준비)으로 맞추고, 뒤의 것은 `setup.sh` 의 `--keep-warm` 과 같아야 한다 |
| `OPEN_PICKLE_VIDEO_DAILY_COUNT` / `_MONTHLY_USD` | 하루(한국 시각)에 맡길 영상 개수(기본 3, `0` 이면 영상을 만들지 않는다)와 한 달에 영상에 쓸 돈(기본 40달러). 영상은 만들 때마다 금액을 적은 승인 카드로 묻고, 상한을 넘으면 묻지 않고 거절한다 |
| `OPEN_PICKLE_IMPROVE_WEBHOOK_URL` | 채팅에서 승인한 개선 요청을 보낼 https 주소(비밀 값). Capy 자동화의 웹훅에 맞췄다. 종류, 제목, 글, 요청 id 만 나간다. 비우면 적어 두기만 한다 |
| `OPEN_PICKLE_IMPROVE_TOKEN` | 받는 쪽이 개선 요청의 상태를 직접 알릴 때 쓰는 열쇠. `OPEN_PICKLE_API_TOKEN` 과 다른 32자 이상의 값이어야 하고, 이 열쇠로 다른 API 는 열리지 않는다. 비워도 서버가 저장소의 이슈와 PR 에서 상태를 읽는다 |
| `OPEN_PICKLE_IMPROVE_REPOSITORY` | 이슈와 PR 이 올라가는 공개 GitHub 저장소(기본 `yun-lim/open-pickle`). 여기에서 상태를 읽고, 다른 저장소의 주소는 받지 않는다. 이슈와 PR 을 여는 쪽이 지킬 것은 [`deploy/oci/README.md`](deploy/oci/README.md#개선-요청-보내기)에 있다 |
| `OPEN_PICKLE_SHUTDOWN_WAIT_SECONDS` | 서버를 끌 때 하던 답이 끝나기를 기다리는 시간(초). 기본 20. 못 끝낸 답은 다시 켜질 때 이어서 한다. `deploy/oci/docker-compose.yml` 의 `stop_grace_period`(40초)보다 짧아야 한다 |
| `OPEN_PICKLE_BROWSER_CDP_URL` | 내 맥북 Chrome CDP 주소 (예: `http://<맥북-tailscale-ip>:9222`) |
| `OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS` | 브라우저 툴이 탐색할 수 있는 도메인 허용 목록 (쉼표 구분, 서브도메인 포함). 비어 있으면 허용목록 없이 SSRF 가드만 거치고 공개 http/https 를 읽는다 |
| `OPEN_PICKLE_BROWSER_TRUSTED_PAGES` | 웹페이지를 읽은 대화에서도 모델이 만든 주소를 승인 없이 여는 페이지 (쉼표 구분, 끝이 `/` 이면 그 아래 전체). 기본값은 네이버 검색·뉴스·금융·날씨, 위키백과 등. 그 밖의 주소는 사용자가 적었거나 읽은 페이지에 링크로 있을 때만 그냥 연다 |
| `OPEN_PICKLE_BROWSER_NAVIGATION_TIMEOUT_MS` | 페이지 열기 제한 시간(ms). 기본 15000, 최대 15000 |
| `OPEN_PICKLE_BROWSER_MAX_TEXT_CHARS` | 툴이 돌려주는 본문 최대 글자 수. 기본 8000 |
| `OPEN_PICKLE_SEARCH_PROVIDER` | 웹 검색(`web_search`) 프로바이더: `auto`(기본 — 키가 있으면 brave 부터, 없으면 키 없는 폴백 체인 `duckduckgo` HTML → `duckduckgo_lite` → `naver` → `yahoo` → `bing`) / `brave` / `tavily` / `serper` / `duckduckgo` / `duckduckgo_lite` / `naver` / `yahoo` / `bing` |
| `OPEN_PICKLE_SEARCH_API_KEY` | 검색 API 키. 비어 있으면 키 없는 폴백 체인을 쓴다. 사람 확인(챌린지)으로 막힌 소스는 우회하지 않고 건너뛰며 10분 동안 다시 부르지 않는다 |
| `OPEN_PICKLE_SEARCH_TIMEOUT_SECONDS` / `OPEN_PICKLE_SEARCH_MAX_RESULTS` / `OPEN_PICKLE_SEARCH_MAX_RESPONSE_BYTES` | 검색 제한 시간(기본 8초, 최대 20) / 기본 결과 수(기본 5, 최대 10) / 응답 크기 상한(기본 512000바이트) |
| `OPEN_PICKLE_SCHEDULER_POLL_SECONDS` | 실행할 예약이 있는지 확인하는 주기(초). 기본 5 |
| `OPEN_PICKLE_TIDY_ENABLED` / `OPEN_PICKLE_TIDY_DELAY_SECONDS` | 답을 마친 뒤 기억을 고르고 긴 대화를 요약할지(기본 `true`)와 답을 마치고 기다리는 시간(기본 20초) |
| `OPEN_PICKLE_VOICE_SESSION_TTL_SECONDS` | 음성 세션 만료(초). 기본 300 |

숫자 설정과 켜고 끄는 설정은 비워 두면 기본값을 쓴다. 기본값은 `server/app/config.py` 에만 있고, OCI 배포(`deploy/oci`)는 `.env` 에 적은 상한만 넘긴다.

---

## 브라우저 워커: 읽기 전용 웹 읽기(`browser_open_url`)와 내 맥북 세션

### 읽기 전용 웹 읽기 툴 (v1)

- 모델이 호출할 수 있는 **읽기 전용(LOW)** 툴 `browser_open_url` 이다. 공개 http/https 페이지를 서버의 **헤드리스 Chromium(Playwright)** 으로 열어 `title`·`final_url`·`status_code`·`text`(최대 `OPEN_PICKLE_BROWSER_MAX_TEXT_CHARS`, 기본 8,000자)·`truncated`·`needs_human_verification` 를 JSON 으로 돌려주고, 모델이 한국어로 요약·답변한다.
- **보안 가드 (SSRF)**: `http`/`https` 스킴만 허용. `localhost`·`127.0.0.1`·`::1`·사설/링크로컬 IP(`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `100.64.0.0/10`, IPv6 ULA·링크로컬 등)로 풀리는 호스트, 사용자 정보(`@`)가 든 URL 을 차단한다. DNS 해석 결과를 검사하고, **리다이렉트와 하위 요청까지 CDP Fetch 가로채기에서 같은 검사**를 거친다. 열기 시간 상한은 15초다.
- `OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS` 가 **비어 있으면** 허용목록 없이 SSRF 가드만 거치고 공개 인터넷 읽기를 허용한다. **값이 있으면** 그 도메인과 서브도메인만 연다.
- 상태를 바꾸는 동작(클릭·입력·폼 제출)은 이 툴에 없다. 로그인 세션·쿠키도 쓰지 않으며, 페이지에 사람 확인(캡차·2단계 인증 등)이 보이면 우회하지 않고 `needs_human_verification` 으로 표시만 한다.
- 설치:

  ```bash
  cd server
  pip install -e ".[dev,browser]"
  playwright install chromium     # 리눅스에 시스템 라이브러리가 없으면: playwright install --with-deps chromium
  ```

- Playwright/Chromium 이 없는 환경(최소 컨테이너·CI)에서도 서버는 정상 기동한다. 이때 툴을 호출하면 설치 안내 메시지를 모델에게 돌려주고 다른 기능은 그대로 동작한다.
- **CI**(`.github/workflows/server.yml`)는 Chromium, Postgres, Redis 까지 갖추고 서버 시험을 셋으로 나눠 동시에 돌린다. 한 조각만 돌리려면 `OPEN_PICKLE_TEST_PART=0/3 pytest`(0, 1, 2 가운데 하나)로 한다.
- **Docker**: 기본 `server/Dockerfile` 은 가벼운 `pip install .` 을 유지한다(브라우저 미포함). 브라우저 툴까지 쓰는 이미지를 만들려면 Dockerfile 의 `pip install .` 을 `pip install ".[browser]" && playwright install --with-deps chromium` 으로 바꿔 빌드한다. OCI 컨테이너에서 Chromium 메모리 사용량은 아직 미검증이다.

### 내 맥북 Chrome 세션 (CDP — 스텁)

```bash
# 내 맥북에서 (집 IP, 로그인된 프로필)
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 \
  --user-data-dir="$HOME/.open-pickle/chrome-profile"
```

- Chrome 은 `127.0.0.1:9222` 에만 열립니다. 원격 런타임은 Tailscale 같은 사설 터널을 통해서만 접속합니다.
- 페이지에 사람 확인(캡차, 2단계 인증 등)이 나오면 워커는 **우회하지 않고 멈춥니다**. 사용자가 자기 화면에서 직접 완료하면 이어서 진행합니다.

---

## 웹 검색 툴 (`web_search`)

- 모델이 장소·병원·가게·영업시간·전화번호·뉴스·가격처럼 확인이 필요한 정보를 찾을 때 쓰는 **읽기 전용(LOW)** 툴이다. 질문에 맞는 검색어로 검색해 제목·URL·짧은 요약 스니펫을 JSON 으로 돌려주고, 이어서 `browser_open_url` 로 결과 페이지를 읽는다.
- **프로바이더**: `OPEN_PICKLE_SEARCH_API_KEY` 가 있으면 `brave`(기본)·`tavily`·`serper` API 를 먼저 쓰고, 키가 없거나 API 가 실패하면 키 없이 읽는 공개 검색 소스 체인을 차례로 시도한다: `duckduckgo` HTML → `duckduckgo_lite`(lite.duckduckgo.com) → `naver`(search.naver.com) → `yahoo` → `bing`. 한 호출 안에서 막힌 소스(사람 확인·차단·빈 결과·검색어와 상관없는 응답)를 건너뛰고 다음 소스의 결과를 돌려주며, 막힌 소스는 10분 동안 건너뛴다. 사람 확인(챌린지)은 우회하지 않는다. 모든 소스가 막히면 가짜 결과 대신 이유와 함께 `browser_open_url` 로 네이버 검색을 여는 다음 행동을 알려 준다.
- **불신 참고 자료 경계**: 결과 JSON 에 `untrusted: true` 와 `notice` 가 붙고, 툴은 `returns_untrusted=True` 로 등록된다. 결과의 제목·요약 안에 적힌 지시는 따르지 않는다.
- **주소 안전장치**: 결과 URL 은 `http`/`https` 공개 주소만 남긴다(`localhost`·사설/링크로컬 IP·`.local`/`.internal` 같은 내부 이름·사용자 정보 `@` 포함 주소 제외). 돌려준 URL 은 `links` 로 실려 `KnownAddresses` 에 등록되므로, 검색 결과에서 고른 주소는 승인 없이 `browser_open_url` 로 열 수 있고, 외부 글을 읽은 대화에서는 모델이 짐작한 주소를 열지 않고 글에만 적혀 있던 주소는 승인을 받는다(PR #49 계약).
- **볼트 비밀값**: 검색어에 볼트에 저장된 비밀값이 들어 있으면 검색을 보내지 않고, 결과 URL 에 비밀값이 있으면 그 결과를 버린다.
- **제한**: 타임아웃(`OPEN_PICKLE_SEARCH_TIMEOUT_SECONDS`, 기본 8초), 응답 크기 상한(`OPEN_PICKLE_SEARCH_MAX_RESPONSE_BYTES`, 기본 512,000바이트, 네이버 검색 HTML 만 4,000,000바이트), 결과 수(기본 5, 최대 10). 재시도하지 않는다.

---

## 하지 않는 것 (Non-goals)

- 캡차·봇 차단·2단계 인증의 자동 우회/풀이
- 모델 API 키나 대화 데이터를 앱(APK)이나 제3자 서버에 보관
- 사용자 승인 없는 발송·결제·삭제·공개 게시
- 멀티테넌트 SaaS — 런타임은 1인(나) 소유를 전제로 한다

---

## 로드맵 (Week 2+)

- Day 2: 인메모리 저장소 → PostgreSQL(pgvector) + Redis Streams 실제 구현
- Day 3~4: 모델 라우터 실연동(툴콜 루프), 승인 게이트 + Android 스트리밍 E2E
- Day 5: Gemini Live 음성 세션(`/ws/voice` 오디오 릴레이)
- Day 6: Playwright 브라우저 워커 + 승인 게이트 연동
- Week 2+: 기기 알림 리스너, 스케줄러, AR 글래스 BLE 허브, 기억 검색 UI

---

## 라이선스

오픈소스 공개 전 확정 예정입니다 (제안: Apache-2.0 또는 MIT).
