# Open Pickle — 구현 상태와 갭 (Status & Gaps)

> 기준: **2026-12-26**, 커밋 `575107b` (Day 1 스캐폴딩). 추적 중인 파일 **35개 전수**를 실제 코드와 1:1 대조한 결과다.
> 상태 표기: ✅ **Implemented** (동작하는 구현·검증됨 또는 문서·설정으로 완결) / 🟡 **Stub·Partial** (코드는 있으나 미연결·미검증이거나 핵심 동작 없음) / ❌ **Missing** (없음)
> 설계 원칙과 작업 순서는 [`../AGENTS.md`](../AGENTS.md), Day 별 체크리스트는 [`week1-mvp.md`](week1-mvp.md) 를 본다.

---

## 0. 이번 대조에서 실제로 실행한 검증

| 검증 | 명령 | 결과 |
| --- | --- | --- |
| Python 문법 | `cd server && python3 -m py_compile $(find app -name '*.py')` | ✅ 통과 (Python 3.12.16) |
| OpenAPI YAML | `python3 -c "import yaml; d = yaml.safe_load(open('docs/openapi.yaml')); print(d['openapi'], len(d['paths']))"` | ✅ `3.1.0 14 paths` (**40 schemas**) |
| REST (TestClient, 스텁 모델) | `GET /health` | ✅ `status: ok`, dependencies `in-memory store (Week 1 stub)` / `in-process event bus (Week 1 stub)` / `stub` |
| 인증 | `GET /api/v1/models` (토큰 없음 / 있음) | ✅ 401 / 200, `gemini_live:false, deepseek:false, stub:true` |
| 채팅 실행 | `POST /api/v1/chat/messages {"text":"hello"}` | ✅ 202 `queued` → 백그라운드 실행 → 태스크 `completed`, 메시지 `user`→`assistant` 저장 |
| 승인 데모 | `!demo-approval 메일 발송` → `approve` | ✅ `pending` → `approved` → 태스크 `completed`, `chat.completed` 발행 |
| 승인 거절·TTL | `reject` / 무응답 1초 (`OPEN_PICKLE_APPROVAL_TTL_SECONDS=1`) | ✅ `rejected` + `canceled` / `expired` + `canceled` |
| 중복 결정 (자동 테스트) | 같은 결정 재전송 / 반대 결정 | ✅ `200` (변경 없음) / `409 conflict` |
| WebSocket `/ws/chat` | `session.ready`, `chat.message`, `ping`, 잘못된 type, 잘못된 토큰 | ✅ `session.ready` → `chat.accepted` → `task.updated` → `chat.delta`×N → `chat.completed` → `task.updated`; `pong`; `error invalid_message`; 잘못된 토큰은 거부(4401) |
| WS 승인 결정 | `{"type":"approval.decision","decision":"approve"}` | ✅ `approval.resolved` → `task.updated` → `chat.completed` → `task.updated` |
| 기기·알림 | `devices/register`, `notifications/sync`, `notifications/outbox` | ✅ 201 / 200(`accepted:1`) / 목록 반환 |
| 음성 세션 발급 | `POST /api/v1/voice/sessions` | ✅ 201, `relay_websocket_url` 반환 (스텁) |
| 이벤트 버스 (자동 테스트) | `cd server && python3 -m pytest -q` (로컬 redis-server 6.2.14 + `OPEN_PICKLE_TEST_REDIS_URL`, Postgres 없음) | ✅ `36 passed, 22 skipped` — Redis Streams 7건(두 인스턴스 순서 보장 fan-out, 길이 제한, 연결 끊김 후 따라잡기, 해석 불가 항목 뒤 `_last_id` 전진, `/health` degraded/ok, Redis 경유 WS 채팅)과 Redis 없이 도는 회귀 테스트(끊긴 Redis 에서 승인·채팅 완료, `publish` 예외 삼킴·시간 상한, `/health` 내부 주소 비노출, `bus.start()` 실패 시 정리) 포함. Redis 없이 `29 passed, 29 skipped`. Postgres 테스트 22건은 이 환경에 DB 가 없어 건너뜀 |

**미검증(이 문서 작업 환경의 제약)**: `uvicorn`·`docker`·Java/Gradle/Android SDK 없음 → uvicorn 실기동, `docker compose up`, Android Gradle 빌드, 실제 DeepSeek/Gemini API 호출, Playwright CDP 실연결은 실행하지 못했다. (`pip install -e ".[dev]"`·pytest·ruff 는 2026-12-26 로컬 Python 3.12 에서 통과. GitHub Actions CI(`server.yml`)는 PR #7·#8 에서 정상 실행됐다.)

---

## 1. 구현 상태 매트릭스 (35개 파일 전수)

### 루트 · 문서

| # | 파일 | 역할 | 상태 | 구체적 한계 | 다음 작업 |
| --- | --- | --- | --- | --- | --- |
| 1 | `.gitignore` | `.env`·키·빌드 산출물·로컬 DB 제외 | ✅ | 없음 | 유지 |
| 2 | `README.md` | 소개·아키텍처 다이어그램·1주차 범위·빠른 시작·curl 예시·Non-goals | ✅ | 이 커밋에서 `AGENTS.md`·`docs/status-and-gaps.md` 진입점만 추가 | Day 마다 빠른 시작·로드맵 최신화, 라이선스 확정 반영 |
| 3 | `docs/architecture.md` | 원칙·컴포넌트·데이터 흐름·배포·보안·API 요약·로드맵 | ✅ | Day 2/5/6 "예정" 서술은 아직 코드보다 앞섬 | 구현 후 실제 동작과 대조 갱신 |
| 4 | `docs/openapi.yaml` | OpenAPI 3.1.0, 14 paths / 40 schemas (REST + `/ws/chat`·`/ws/voice`) | ✅ | ① `ChatMessageList.next_cursor` 항상 null ② `/health` dependency ok 하드코딩 ③ WS 스텁 이벤트(`voice.session.ready`, `voice.bridge.not_implemented`)가 스키마에 없음 | Day 2~5 구현 시 스키마·설명 동기화 |
| 5 | `docs/week1-mvp.md` | Day 1~7 체크리스트·검증 명령·DoD·데모 시나리오 | ✅ | Day 1 DoD 중 Android 빌드·docker 실기동은 미검증, Day 2~7 은 미착수 | Day 완료마다 체크 |
| 6 | `AGENTS.md` (신규) | 에이전트 진입점: 정체성·원칙(코드 강제 vs 프롬프트)·상태 요약·디렉터리·검증 명령·오픈소스 생태계·Day 2~7 우선순위 | ✅ | — | 상태 변경 시 함께 갱신 |
| 7 | `docs/status-and-gaps.md` (신규) | 이 문서: 파일별 매트릭스·갭·합격 테스트 5종 | ✅ | — | 상태 변경 시 함께 갱신 |

### 서버 (`server/` — 개인 런타임, Python 3.12 + FastAPI)

| # | 파일 | 역할 | 상태 | 구체적 한계 | 다음 작업 |
| --- | --- | --- | --- | --- | --- |
| 8 | `server/pyproject.toml` | 의존성(fastapi, uvicorn, pydantic-settings, httpx, redis, asyncpg), extras(`browser`=playwright, `dev`=pytest/ruff), pytest `testpaths=["tests"]` | ✅ | redis·asyncpg 의존성은 아직 미사용; 라이선스 TBD | Day 2 에 asyncpg/redis 사용 |
| 9 | `server/.env.example` | `OPEN_PICKLE_*`·`GEMINI_API_KEY`·`DEEPSEEK_API_KEY` 예시 | ✅ | `dev-token-change-me` 플레이스홀더 | 실제 소비하는 변수만 남김 |
| 10 | `server/Dockerfile` | python:3.12-slim, `pip install .`, uvicorn 8000 | ✅ (미검증) | `docker build` 미실행; browser extras 미설치 | 빌드 검증(로컬/CI) |
| 11 | `server/docker-compose.yml` | `api` + `postgres(pgvector/pgvector:pg16, init.sql 마운트)` + `redis:7-alpine` + (선택 profile `browser`) `browser-worker` | 🟡 | 런타임이 아직 DB/Redis 에 연결하지 않음(환경 변수만 주입), `browser-worker` 는 placeholder 명령(`print(...)`)만 실행 | Day 2 런타임 연결, Day 6 워커 실구현 |
| 12 | `server/db/init.sql` | 9개 테이블: `conversations`, `messages`, `tasks`, `approvals`, `memories`(`VECTOR(1536)` + HNSW cosine), `audit_log`, `device_notifications`, `notification_outbox`, `devices` | ✅ (미연결) | `PostgresStore` 가 아직 사용 안 함; `messages.role` CHECK 는 `'tool'` 허용하나 `schemas.ChatMessage.role` 은 `user/assistant/system` 만; `devices` 에 푸시 토큰 없음 | Day 2 `PostgresStore` 가 그대로 사용 |
| 13 | `server/app/__init__.py` | `__version__` | ✅ | — | — |
| 14 | `server/app/config.py` | pydantic-settings 설정(`OPEN_PICKLE_` 접두사, `.env`·`server/.env`) | ✅ | `store`·`event_bus`·`database_url`·`redis_url` 은 `PostgresStore`·`RedisStreamsEventBus` 가 소비; `auto_approve_max_risk` 는 승인 게이트가 소비; `browser_allowed_domains`·`browser_navigation_timeout_ms`·`browser_max_text_chars` 는 읽기 전용 `WebPageReader`·`browser_open_url` 이 소비; `browser_mode`·`browser_cdp_url`(CDP 워커)과 `approval_expired_decision` 은 정의만, 코드에서 미참조; 능력별 라우팅 env 오버라이드 없음; dev 기본값은 `api_token="dev-token-change-me"`, CORS 전체 허용이고 prod 는 둘 다 거부 | Day 6 CDP 연동 시 나머지 `browser_*` 소비, 운영 배포 시 강한 토큰 필수 |
| 15 | `server/app/schemas.py` | Pydantic API 스키마 (`openapi.yaml` 과 1:1) | ✅ | `WsServerEvent.type` Literal 에 `/ws/voice` 스텁 이벤트 2종 미포함; `ChatMessage.role` 에 `tool` 없음 | Day 3·5 에 맞춤 |
| 16 | `server/app/store.py`, `server/app/postgres_store.py` | `Store` 인터페이스와 `InMemoryStore`·`PostgresStore`: 대화·메시지(커서)·태스크·승인·기기·기기알림(dedupe)·outbox·감사 로그 | ✅ | 음성 세션 토큰은 프로세스 메모리에만 있음; 재시작 복구는 단일 프로세스 전제; 툴 실행 감사는 툴이 생긴 뒤 | Day 3 툴 실행 감사 |
| 17 | `server/app/events.py` | 인프로세스 `EventBus`(기본) + Redis Streams `RedisStreamsEventBus`(XADD/XREAD, MAXLEN 제한, 재연결·놓친 이벤트 따라잡기, `start/close/health`) | ✅ | Redis 는 인스턴스당 리더 1개가 읽어 구독자 큐로 fan-out(구독자별 id 아님, consumer group 아님); 느린 구독자는 이벤트를 건너뜀; MAXLEN 을 넘긴 오래된 이벤트는 따라잡기 불가 | 필요 시 consumer group·구독자별 읽기 위치로 업그레이드 |
| 18 | `server/app/main.py` | FastAPI 앱: REST 13개(대화 조회 커서 포함), `WS /ws/chat`, `WS /ws/voice`(스텁), 채팅 백그라운드 실행(`_run_chat`), `!demo-approval` 승인 흐름, 승인 결정, 기기 등록·알림, voice 세션 발급, 재시작 복구(`_recover_tasks`), 공통 오류 형식 | 🟡 | ① 승인 게이트는 `!demo-approval` 접두사 데모만 ② 툴 레지스트리·툴콜 루프 없음 ③ `/ws/voice` 오디오 릴레이 없음 — 매 프레임 `voice.bridge.not_implemented` 반환 ④ REST `POST /chat/messages` 는 `chat.accepted` 미발행 ⑤ `client_message_id` 는 로그만 ⑥ 동일 실패/시간/토큰 상한 없음 ⑦ usage·비용 집계 없음 ⑧ 같은 승인 결정 재전송은 409(멱등 200 아님) ⑨ `GET /api/v1/approvals` 기본 필터가 `pending` ⑩ outbox 는 승인 데모에서만 적재(태스크 완료 알림 없음) ⑪ 재시작 복구는 단일 프로세스 전제 | Day 3~6 (툴 루프·승인 실연동·음성) |
| 19 | `server/app/router/__init__.py` | 라우터 공개 심볼 재수출 | ✅ | `DeepSeekProvider`·`GeminiLiveProvider` 는 비공개(의도) | — |
| 20 | `server/app/router/model_router.py` | `Capability`, `ToolSpec`, `ModelRequest/Chunk`, `ModelProvider` ABC, `StubProvider`, `DeepSeekProvider`(OpenAI 호환 SSE), `GeminiLiveProvider`(스텁), `ModelRouter`(첫 청크 전 실패 시 폴백), `DEFAULT_ROUTING`, `build_default_router` | 🟡 | Stub·폴백 라우팅은 동작 확인; DeepSeek 코드는 있으나 실키 미검증·`usage` 미수집·오류 코드 없음(잘못된 키도 Stub 로 조용히 폴백); `GeminiLiveProvider.stream` 은 항상 `NotImplementedError`(`:216`); `ToolSpec` 을 넘기는 호출자 없음(툴 루프 없음); `EMBEDDING` 은 stub | Day 3 |
| 21 | `server/app/tools/__init__.py` | 패키지 표식(독스트링만) | 🟡 | 툴 레지스트리 없음 | Day 3/6 툴 레지스트리 |
| 22 | `server/app/tools/browser_worker.py` | `WebPageReader`(읽기 전용 v1: 헤드리스 Chromium, SSRF 가드·DNS 검사·CDP Fetch 로 리다이렉트/하위 요청 차단, 허용목록, 15초 상한, 본문 8,000자 상한), `browser_open_url` 툴로 레지스트리 등록(LOW) · `BrowserWorker` 스텁(CDP 연결·`open/snapshot/read_text/click/fill/screenshot`), `BrowserWorkerConfig`, `is_domain_allowed`, `detect_human_verification`, `HUMAN_VERIFICATION_MARKERS` 10종, `human_verification_guidance`, `cdp_launch_command` | 🟡 읽기 v1 연결 / CDP·쓰기 미연결 | `browser_open_url` 은 런타임에서 동작(로컬 헤드리스 Chromium 실측·테스트, CI 는 Playwright 없이 가짜 fetcher). 단 `BrowserWorker`(CDP)는 여전히 어디서도 import 되지 않음; 클릭·입력·스크린샷·사람 확인 인계(waiting_approval) 없음; `snapshot()` 의 `screenshot_path` 항상 None; `BrowserMode.PROFILE` 미구현; `max_steps_per_task` 미강제 | Day 6 나머지(CDP 세션·승인 게이트·사람 확인 인계) |

### Android (`android/` — Thin APK, Kotlin 2.1 + Compose, `com.openpickle.app`)

| # | 파일 | 역할 | 상태 | 구체적 한계 | 다음 작업 |
| --- | --- | --- | --- | --- | --- |
| 23 | `android/README.md` | 구성·연결 설정·`adb reverse`·권한 표·스텁 목록 | ✅ | — | — |
| 24 | `android/settings.gradle.kts` | 저장소 설정, `:app` 포함 | ✅ (미검증) | Gradle wrapper 없음 | wrapper 커밋 |
| 25 | `android/build.gradle.kts` | 루트 플러그인 별칭 | ✅ (미검증) | — | — |
| 26 | `android/gradle.properties` | Gradle JVM 옵션 + `openpickle.runtimeUrl`/`openpickle.apiToken`(dev 플레이스홀더) | ✅ | 커밋되는 기본 토큰은 플레이스홀더 — 개인 값은 `~/.gradle/gradle.properties` 로 덮어쓰기 | CI/로컬 설정 안내 유지 |
| 27 | `android/gradle/libs.versions.toml` | 버전 카탈로그(AGP 8.7.3, Kotlin 2.1.0, Compose BOM 2024.12.01, OkHttp 4.12.0, serialization 1.7.3) | ✅ (미검증) | — | — |
| 28 | `android/app/build.gradle.kts` | 앱 모듈: namespace/appId `com.openpickle.app`, compileSdk 35, minSdk 26, targetSdk 35, BuildConfig `RUNTIME_URL`/`API_TOKEN` | ✅ (미검증) | Gradle 빌드 미실행 | Day 7 debug APK |
| 29 | `android/app/proguard-rules.pro` | kotlinx.serialization·OkHttp keep 규칙 | ✅ | 릴리스 난독화는 꺼짐(Week 1) | Week 2 |
| 30 | `android/app/src/main/AndroidManifest.xml` | 권한(INTERNET, ACCESS_NETWORK_STATE, RECORD_AUDIO, FOREGROUND_SERVICE(+MICROPHONE), POST_NOTIFICATIONS, BLUETOOTH_CONNECT/SCAN neverForLocation), `networkSecurityConfig`, MainActivity, `VoiceSessionService`(microphone), `allowBackup=false` | ✅ | BLE 권한은 확장점 선언만(미사용); `NotificationListenerService` 없음 | Day 7 알림 리스너 |
| 31 | `.../MainActivity.kt` | Compose 진입점, RECORD_AUDIO·POST_NOTIFICATIONS 요청, `RuntimeApiClient`·`ChatScreen` 연결 | ✅ (미검증) | 권한 거부 결과 처리 없음(콜백 주석만); 기기 등록 없음 | Day 4·5 |
| 32 | `.../data/RuntimeApiClient.kt` | REST(health, sendMessage, getTask, listPendingApprovals, decideApproval, syncDeviceNotifications, fetchOutbox) + `chatEvents()` `/ws/chat` Flow (OkHttp WebSocket) | 🟡 (미검증) | `devices/register`·`voice/sessions`·대화 이력 조회 함수 없음; WS 재연결/지수 백오프 없음(실패 시 Flow 종료); `/health` 실패를 연결 상태 문자열로만 표시 | Day 4·5·7 |
| 33 | `.../ui/ChatScreen.kt` | 스트리밍 말풍선(`chat.delta`/`chat.completed`), `ApprovalCard`(위험도·요약·인자·만료·승인/거절), 연결 상태, 음성 세션 토글, 시작 시 `listPendingApprovals()` 복원 | 🟡 (미검증) | 대기 승인 1건만 표시; WS 끊김 시 자동 재연결 없음; `notification.created` 미처리; 앱 재진입 시 대화 이력 복원 없음(빈 화면); 승인 후 태스크 상태는 WS 이벤트 의존 | Day 4 |
| 34 | `.../service/VoiceSessionService.kt` | 포그라운드 음성 서비스 껍데기: 알림 채널·`startForeground(FOREGROUND_SERVICE_TYPE_MICROPHONE)`·[중지] 액션·`StateFlow` | 🟡 | `POST /api/v1/voice/sessions`·`AudioRecord` 16kHz·`AudioTrack` 24kHz·WebSocket 없음(TODO Day 5, `:32,:74`); `RECORD_AUDIO` 권한 확인 없이 `startForeground` 시도(Android 14 에서 권한 없으면 예외 가능) | Day 5 |
| 35 | `.../res/values/strings.xml` | 앱·알림 문구 | ✅ | — | — |
| 36 | `.../res/values/themes.xml` | `Theme.OpenPickle` (NoActionBar) | ✅ | — | — |
| 37 | `.../res/xml/network_security_config.xml` | 평문 HTTP 허용: `localhost`, `10.0.2.2`, `*.ts.net`; 그 외 HTTPS 강제 | ✅ | `adb reverse` 로 쓰는 `127.0.0.1` 은 목록에 없음(`android/README.md` 는 허용 필요 언급) | Day 4 에 `127.0.0.1` 추가 검토 |

> 번호 6·7 은 이번에 추가한 문서다. 기준 커밋의 추적 파일은 1~5, 8~37 의 35개다.

### ❌ 아예 누락 (파일 자체가 없음)

| 영역 | 없는 것 | 연결되는 합격 테스트/DoD |
| --- | --- | --- |
| 빌드 | `android/gradlew`, `android/gradle/wrapper/` | Day 7 APK 빌드 |
| 법·스크립트 | `LICENSE`(README·pyproject TBD), `scripts/demo.sh` | Day 7 마감 |
| 저장소·이벤트 | `RedisStreamsEventBus` | 합격 테스트 E, Day 2 |
| 오케스트레이션 | 툴 레지스트리, 툴콜 루프, `app/approvals.py` 위험도 분류기, 승인 범위 대조 | 합격 테스트 C, Day 3·4 |
| 안전 | 동일 실패 N회/시간/토큰 상한, `client_message_id` 중복 차단, 이벤트 1회 처리, `'미확인'` 상태·사용자 확인 출구, 발송 후 스레드 검증 | 합격 테스트 A·B, Day 6 |
| 기억 | 임베딩 파이프라인·pgvector 검색, 전체 데이터 export/전체 삭제 API·UI | Day 2(검색), Week 3(전체 export) |
| 기기·확장 | 스케줄러, Android `NotificationListenerService`, outbox 폴링, `BleGlassesHub`, 앱 쪽 `registerDevice` | Day 7, Week 2+ |
| 모델 운영 | 요청 단위 usage/비용 집계, `provider_error` 구분, 라우팅 env 오버라이드 | Day 3 |

---

## 2. 알려진 갭·리스크 목록

### P0 — Day 2~4 안에 반드시 닫아야 하는 것

1. **영속성** — `OPEN_PICKLE_STORE=postgres` 로 해결(2026-12-26). 기본값 `memory` 는 여전히 재시작하면 사라진다.
2. **이벤트 버스 기본값은 프로세스 한정** — 인프로세스 `EventBus` 가 기본이고, `OPEN_PICKLE_EVENT_BUS=redis` 로 `RedisStreamsEventBus` 를 고른다(2026-12-26 구현·실제 Redis 검증). 기본값 전환·docker-compose 기본 활성화와, 멀티 워커일 때 `_recover_tasks` 를 한 프로세스만 돌게 하는 잠금은 남아 있다.
3. **테스트·CI** — 서버는 `server/tests/` 와 `.github/workflows/server.yml` 로 채팅·승인·인증·알림 중복·도메인 허용목록을 검증한다. Android CI 는 아직 없다.
4. **승인 게이트** — `app/approvals.py` 가 위험도를 판단하고, 승인된 인자로 한 번만 실행한다. 실제 툴콜 경로에 연결돼 있지만 승인이 필요한 실제 툴은 아직 등록되지 않았다. `approval_expired_decision` 은 `reject` 만 허용하며 항상 거절로 처리한다.
5. **툴콜 루프** — `app/agent.py` 와 `app/tools/registry.py` 로 동작한다. 기본 설정에서 자동 실행은 낮은 위험도 툴만 되고, 나머지는 승인을 거친다. 단계·시간·토큰·같은 실패 상한을 코드로 강제한다. 실제 DeepSeek 키로는 아직 검증하지 않았다.
6. **감사 로그** — 승인 요청/결정/만료와 태스크 시작/완료/실패/취소를 기록한다. 툴 실행도 승인 ID 와 함께 기록한다.

### P1 — Day 5~7 또는 그 전에 필요한 것

7. **Android 저장소만으로 빌드 불가** — `android/gradlew`·wrapper jar 부재. APK 빌드·설치가 한 번도 검증되지 않았다.
8. **음성 경로 없음** — `/ws/voice` 는 연결만 받고 `voice.bridge.not_implemented` 를 돌려준다. `VoiceSessionService` 는 포그라운드 알림 껍데기이고 `RECORD_AUDIO` 권한 확인도 없다. Gemini Live 프로바이더는 `NotImplementedError`.
9. **브라우저 워커 일부만 연결** — 읽기 전용 `browser_open_url`(헤드리스 Chromium·SSRF 가드, LOW)은 런타임 툴 레지스트리에 연결됐다. 클릭·입력(승인 게이트)과 사람 확인 인계(합격 테스트 D)는 서버의 격리 브라우저에서 된다. 사용자 맥북 Chrome CDP 실연결은 아직 코드 경로에 없다.
10. **안전 상한·멱등성 누락** — 동일 실패 N회/시간/토큰 상한 없음, `client_message_id` 중복 차단 없음, 같은 알림 1회 처리 없음, 재개 시 중복 발송 방지 없음.
11. **`'미확인'` 상태·출구 없음** — 작업 결과를 확인할 수 없을 때 남길 상태와 사용자 확인 1회 요청 경로가 없다.
12. **`/health` 가 거짓 ok** — DB·Redis 연결 여부를 실제로 확인하지 않는다(`main.py:398-403`).
13. **기본 인증값·CORS** — `env=prod` 는 짧거나 기본값인 `OPEN_PICKLE_API_TOKEN` 과 CORS `*` 를 거부하고, `OPEN_PICKLE_CORS_ORIGINS` 에 적은 웹 주소만 허용한다(비어 있으면 모두 막음). dev 기본값은 그대로라 공용 인터넷에 열지 않는다는 전제가 필요하다.

### P2 — Week 2 이후

14. 스케줄러(cron), Android `NotificationListenerService`, outbox 폴링, `BleGlassesHub`(스마트글래스: 빠른 음성 입력 + 병렬 텍스트 HUD 출력).
15. 임베딩을 쓰는 기억 의미 검색(저장·수정·삭제와 낱말 검색은 있음), 앱의 기억 관리 화면. 대화 하나의 삭제·내보내기 서버 API 는 있다(2026-12-27: `DELETE /api/v1/conversations/{id}`, `GET /api/v1/conversations/{id}/export`). 남은 것은 기억·파일까지 포함한 전체 데이터 export/전체 삭제 API 와 UI 다.
16. usage/비용 집계, 프로바이더 오류 코드(`provider_error`), 능력별 라우팅 env 오버라이드.
17. 라이선스 미확정(Apache-2.0 또는 MIT 제안).
18. 문서-코드 미세 불일치: `next_cursor` 미채움, `/health` 하드코딩, WS 스텁 이벤트가 `WsServerEvent` Literal 밖, `adb reverse` 의 `127.0.0.1` 평문 미허용.

---

## 3. 합격 테스트 (Acceptance Criteria) 5종

각 항목은 "무엇이 참이면 통과인지"를 코드로 확인할 수 있게 적었다. Day 2~6 작업은 이 5종을 모두 통과시키는 것을 목표로 한다.

### A. 실제 상태 확인 (State & Evidence) — 클릭이 아니라 결과로 판정

**시나리오** (소유자 초안의 알리바바 사례를 일반화):
1. 사이트 세션도 전용 로그인 정보도 없는 상태로 시작한다.
2. 화면에 공식 "Google로 계속하기" 가 있고 허용된 구글 계정이 있으면 그 경로로 로그인하고, 로그인 후 **실제로 들어간 계정**을 확인한다(계정이 이미 있다고 가정하지 않는다).
3. 승인된 문의 2건을 보낸다.
4. **첫 발송 직후 프로세스를 중단**하고 재개한다. 재개하면 첫 건은 실제 스레드/보낸함에서 확인해 "완료"로 기록하고, **둘째 건만** 보낸다.
5. 첫 건을 확인할 수 없으면 중복 발송하지 말고 `'미확인'`으로 남긴다 → 링크·시각과 함께 사용자 확인 1회 요청 → 확인 전에는 자동 재발송하지 않는다.

**통과 기준**
- 외부 상태 저장소(발송 상태: 계정·수신자·본문·승인·발송 결과)가 있어 재개 후 첫 건을 다시 보내지 않는다.
- 발송 완료 판정이 `click` 이 아니라 스레드/페이지 재확인 결과로만 난다.
- 확인 불가 시 상태가 `미확인` 이고, 사용자 확인 요청이 1회 발생하며, 확인 전 자동 재발송이 0회다.
- 각 건이 `완료`·`실패`·`미확인`으로 구분되고 확인된 링크만 응답에 붙는다.

**현재 상태**: ❌ (원칙만 있음 — 외부 상태 저장·스레드 검증·`미확인` 상태·확인 출구 모두 없음)

### B. 실패 상한 (Loop / Time / Token Caps)

**시나리오**: 차단 페이지·무한 리다이렉트·로그인 루프에 들어간다.
- 같은 실패가 N회(예: 3회)에 도달하면 같은 시도를 멈춘다.
- 태스크당 실행 시간 상한과 토큰(스텝) 상한에 닿으면 태스크를 종료한다.
- 결과에는 원인과 대안 1~2개만 정리되고, 다른 작업은 계속 진행된다.

**통과 기준**
- 동일 실패 재시도 횟수 ≤ N, 벽시계 상한·토큰 상한이 코드 상수/설정으로 존재하고 테스트로 강제된다.
- 상한 도달 시 태스크 상태·이벤트(`task.updated`, 종료 사유)가 남는다.
- `browser_worker.py:72` 의 `max_steps_per_task` 처럼 정의만 된 상수는 실제로 강제된다.

**현재 상태**: ❌ (`max_steps_per_task` 정의만 있고 미강제, 시간·토큰 상한 없음)

### C. 승인 게이트 — 만료·거절·범위

**절차**
1. 고위험 도구 호출 → `Approval(pending, expires_at)` + `approval.requested` 이벤트.
2. `approve` → 도구 실행 → `chat.completed` + `task.completed`.
3. `reject` → 도구 **미실행**, `task.canceled`.
4. 무응답 → TTL 경과 → `approval.expired`(`decision_note=ttl_expired_default_reject`) + `task.canceled` (기본 거절).
5. 결정 후 재전송 → 같은 결정은 멱등 200, 반대 결정은 409.
6. 승인 후 수신자·본문·금액·계정이 바뀐 호출 → 도구 코드가 거부하고 재승인 요구.
7. 승인 범위 밖 인자/도구 호출 → 도구 코드가 거부.

**통과 기준**: 1~7 모두 자동 테스트로 확인. 승인 없는 고위험 실행 0건.

**현재 상태**: 🟡 부분 — (1)~(4) 는 `!demo-approval` 데모에서 인메모리·단일 프로세스로 통과(검증됨). (5) 는 반대·동일 모두 409(멱등 200 미구현). (6)(7) 없음.

### D. 사람 확인 인계 (Human Verification Handoff)

**절차**
1. 사용자 소유 맥북 Chrome 을 CDP 로 연결한다.
2. 캡차·"로봇이 아닙니다"·2단계 인증 페이지에 도달한다.
3. 워커는 **자동 풀이·우회 없이** 멈추고, 태스크를 `waiting_approval` 로 두고, 사용자 안내(`human_verification_guidance`)와 스크린샷을 보낸다.
4. 사용자가 자기 기기 화면에서 직접 완료했다고 알리면 `snapshot()` 으로 재확인하고 **같은 지점에서** 이어 간다.
5. 허용 도메인 밖 URL 은 `BrowserPolicyError` 로 거부된다. (`allowed_domains` 가 비면 모든 탐색 차단)

**통과 기준**
- 우회·자동 풀이 코드 0줄.
- 사람 확인 감지 후 외부 부수 효과(클릭·제출·전송) 0회.
- 재개 시 처음부터 다시 하지 않고 같은 페이지·같은 스텝에서 이어 간다.
- 테스트에서 사람 확인 페이지로 판정되는 픽스처로 정지·안내·재개를 검증.

**현재 상태**: 🟡 부분 — 서버의 격리 브라우저에서는 확인 화면이 보이면 멈추고, `browser_ask_user` 로 사용자의 폰에 화면을 넘긴 뒤 같은 자리에서 이어 간다(`server/tests/test_browser_handover.py`). 태스크 상태는 `running` 그대로다. 읽기 전용 `browser_open_url` 은 사람 확인 문구가 보이면 우회하지 않고 `needs_human_verification` 으로 표시만 한다. 맥북 CDP 실연결은 아직 없다. (허용목록이 빈 경우 공개 http/https 읽기를 허용하는 것은 읽기 전용 툴 한정이며, CDP `BrowserWorker` 의 `allowed_domains` 규칙은 그대로다.)

### E. 재시작 영속성 (Restart Persistence)

**절차**
1. 대화 1건(메시지)·pending 승인 1건(TTL 300초)·기기 등록 1건·기기 알림 1건을 만든다.
2. 런타임 프로세스를 재시작한다.
3. 대화·메시지·태스크·승인·기기 등록·알림이 유지되는지 확인한다.
4. pending 승인이 `expires_at` 기준으로 복원되고, TTL 이 지났으면 `expired` + `canceled` 로 정리된다.
5. WS 클라이언트 2개가 재연결 후 같은 이벤트를 모두 받는다.
6. 같은 승인을 다시 처리해도 도구는 한 번만 실행된다.

**통과 기준**: 재시작 전후 상태 동일, TTL 은 벽시계 `expires_at` 기준, 승인 실행 1회, WS 다중 클라이언트 수신.

**현재 상태**: 🟡 (1)~(4) 는 `OPEN_PICKLE_STORE=postgres` 에서 자동 테스트로 통과. (5) 는 버스 인스턴스 2개의 구독자가 같은 이벤트를 순서대로 받는 것을 Redis 버스 테스트로 확인했고(`test_two_bus_instances_receive_the_same_events_in_order`), WS 클라이언트 2개 + 재시작 조합은 아직 별도 테스트가 없다.

---

## 4. 문서-코드 대조 메모 (작은 불일치)

| 항목 | 문서 | 코드 |
| --- | --- | --- |
| `/health` dependencies | `week1-mvp.md` Day 2 DoD "실제 반영" | ✅ 2026-12-26 해소 — DB 는 `store.check()`, Redis 는 버스 ping 결과(`bus.health()`)를 반영하고 실패 시 `degraded` |
| `WsServerEvent.type` | — | `/ws/voice` 스텁 이벤트 2종이 Literal 밖에서 발행됨 (`main.py:690-712`) |
| `adb reverse` | `android/README.md` "http 허용 필요" | `network_security_config.xml` 에 `127.0.0.1` 없음 |
| 승인 결정 멱등 | `week1-mvp.md` Day 4 "같은 결정 200, 반대 409" | 현재 모두 409 (`store.py:167-172`) |
| `messages.role` | `init.sql` 은 `'tool'` 허용 | `schemas.ChatMessage.role` 은 `user/assistant/system` 만 |
