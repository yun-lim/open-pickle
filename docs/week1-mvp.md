# Open Pickle — 1주차 MVP 체크리스트와 완료 기준 (DoD)

> 목표: **얇은 Android 앱 + 개인 런타임(FastAPI) 조합으로, "채팅 → 스트리밍 → 고위험 작업 승인 → 실행"이 내 기기에서 끝까지 도는 1주차 MVP.**
> 1주차 시작 시점(스캐폴딩)에는 이 문서의 Day 1 산출물이 이미 저장소에 들어 있다.

---

## 한눈에 보는 일정

| Day | 주제 | 핵심 산출물 | 완료 기준(요약) |
| --- | --- | --- | --- |
| 1 | 스캐폴딩 (설계·API 명세·뼈대) | `README.md`, `docs/*`, `server/`, `android/` | 문법·YAML 검증 통과, 스텁 모델로 `/health`·채팅·승인 흐름 동작 |
| 2 | 저장소·이벤트 버스 실구현 | `PostgresStore`, Redis Streams `EventBus`, 감사 로그 | 재시작해도 대화·태스크·승인 유지, 서로 다른 WS 세션에 이벤트 전달 |
| 3 | BYOK 모델 라우터 실연동 | DeepSeek 스트리밍 + 툴콜 루프, 사용량 기록 | 실제 키로 스트리밍 응답, 툴콜 1회 이상 왕복 |
| 4 | 승인 게이트 + Android 채팅 E2E | 위험도 분류, 승인/거절/TTL, Compose 스트리밍 UI | 앱에서 보낸 메시지가 스트리밍으로 보이고, 승인 카드로 고위험 작업이 멈췄다 진행됨 |
| 5 | 음성 세션 (Gemini Live) | `/ws/voice` 오디오 브리지, `VoiceSessionService` | 포그라운드에서 마이크 발화 → 응답 오디오 재생, 통화 종료 시 정리 |
| 6 | 브라우저 워커 (내 맥북 CDP) | Playwright CDP 연결, 도메인 허용목록, 사람 확인 인계 | 허용 도메인만 탐색, 사람 확인 시 멈추고 사용자 안내, 클릭은 승인 뒤에만 |
| 7 | 알림 동기화·APK 빌드·마감 | 기기 알림 리스너, outbox 폴링, debug APK, 데모 스크립트 | 실기기 APK 설치 후 데모 시나리오 3종 통과, 문서 최신화 |

---

## Day 1 — 스캐폴딩 (설계서 · OpenAPI · 서버/Android 뼈대)

**목표**: 이후 6일이 바로 붙을 수 있는 뼈대와 계약(API)을 확정한다.

- [x] `README.md` — 소개, 철학, 아키텍처 다이어그램, 1주차 범위, 빠른 시작
- [x] `docs/architecture.md` — Thin APK + 개인 런타임 구조, BYOK 라우터, 승인 게이트, 이벤트 버스, 메모리, 브라우저 워커, BLE 확장점
- [x] `docs/openapi.yaml` — 채팅·스트리밍(WS)·태스크·승인/거절·기기 알림 동기화·헬스체크 (OpenAPI 3.1)
- [x] `docs/week1-mvp.md` — 이 체크리스트
- [x] `server/` — `pyproject.toml`, `.env.example`, `Dockerfile`, `docker-compose.yml`(api+postgres/pgvector+redis), `db/init.sql`
- [x] `server/app/main.py` — 헬스체크, 채팅, 태스크, 승인, 기기 알림, 음성 세션 스텁 + `WS /ws/chat`
- [x] `server/app/config.py`, `app/router/model_router.py` (BYOK 프로바이더 인터페이스/스텁), `app/tools/browser_worker.py` (Playwright 인터페이스 스텁)
- [x] `android/` — Gradle Kotlin DSL 구조, `AndroidManifest.xml`, `MainActivity.kt`, `RuntimeApiClient.kt`, `ChatScreen.kt`, `VoiceSessionService.kt`

**검증 명령**

```bash
cd open-pickle/server
python3 -m py_compile $(find app -name '*.py')
python3 -c "import yaml; d = yaml.safe_load(open('../docs/openapi.yaml')); print(d['openapi'], len(d['paths']), 'paths')"
```

**DoD**

- [ ] 위 두 검증 명령이 종료 코드 0 으로 통과한다.
- [ ] `pip install -e .` 후 `uvicorn app.main:app` 이 뜨고 `GET /health` 가 `status: ok`, `dependencies[model_router].detail == "stub"` 을 반환한다.
- [ ] 키 없이(스텁 모델) `POST /api/v1/chat/messages` → `WS /ws/chat` 로 `chat.delta`…`chat.completed` 가 순서대로 온다.
- [ ] `!demo-approval 메일 발송` 입력 → `approval.requested` → `POST .../decision {approve}` → `chat.completed`, `{reject}` → 태스크 `canceled`, TTL 만료 → `expired` + `canceled` 가 모두 재현된다.
- [ ] `docs/openapi.yaml` 의 모든 `$ref` 가 해석되고, 경로·스키마 이름이 `server/app/schemas.py` 와 일치한다.

---

## Day 2 — 저장소 · 이벤트 버스 실구현

**목표**: 인메모리 구현을 PostgreSQL(pgvector) + Redis Streams 로 교체해 재시작에도 상태가 유지되게 한다.

- [x] `PostgresStore` 추가 (`server/app/postgres_store.py`, `asyncpg` 풀, `db/init.sql` 스키마) — 인터페이스는 `InMemoryStore` 와 동일
- [x] `app/events.py` 에 `RedisStreamsEventBus` 추가 (`XADD`/`XREAD` 기반 fan-out, 인스턴스별 마지막 id 추적 — 인스턴스당 리더 1개가 구독자 큐로 fan-out, 2026-12-26 #3)
- [x] `app/main.py` 시작 시 DB/Redis 헬스체크를 `/health` 의 `dependencies` 에 실제 반영, 연결 실패 시 `degraded` (DB #2 · Redis #3, 2026-12-26)
- [x] `audit_log` 기록 추가: 승인 생성/결정/만료, 태스크 시작/완료/실패/취소 (툴 실행 기록은 Day 3 툴 레지스트리와 함께)
- [x] `OPEN_PICKLE_STORE=memory|postgres` 스위치 (개발 편의)
- [x] `conversations`/`messages` 조회 API 에 페이지네이션 커서 적용

**검증**

```bash
cd open-pickle/server
docker compose up -d postgres redis
psql "$OPEN_PICKLE_DATABASE_URL" -c "\dt"        # conversations, messages, tasks, approvals, memories ...
# 채팅 1건 전송 후 서버 재시작 → GET /api/v1/chat/messages?conversation_id=... 에서 이력 유지 확인
# 서로 다른 클라이언트 2개가 /ws/chat 에 붙어 둘 다 같은 chat.delta 를 받는지 확인
```

**DoD**

- [x] 런타임을 재시작해도 대화·태스크·승인·기기 등록이 유지된다.
- [ ] WS 클라이언트 두 개가 동일한 이벤트를 모두 수신한다 (`EventBus` 인스턴스가 프로세스 간 공유).
- [x] `memories` 테이블에 샘플 임베딩 1건을 넣고 `ORDER BY embedding <=> $1::vector LIMIT 5` 검색이 동작한다.
- [ ] 승인·실행 이력이 `audit_log` 에 남는다.

---

## Day 3 — BYOK 모델 라우터 실연동

**목표**: 키만 넣으면 실제 모델이 붙고, 툴콜 루프까지 돈다.

- [ ] `DeepSeekProvider.stream` 실키로 검증 (스트리밍 SSE, 오류/타임아웃 처리)
- [x] 툴콜 루프: 모델 `tool_calls` → `툴 레지스트리` 조회 → 위험도 판정 → (low) 실행 → 결과를 모델에 재투입 → 최종 응답
- [ ] `ToolSpec` → OpenAI `tools` 변환 검증, 툴 실행 결과의 `role: tool` 메시지를 대화 로그에 저장
- [x] 프로바이더별 `usage` 집계(요청 수, 토큰 수)를 로그/`/api/v1/models` 에 표시
- [ ] 라우팅 환경 변수: `OPEN_PICKLE_ROUTING_REASONING=deepseek` 등으로 능력별 우선순위 변경 가능
- [x] 실패 시나리오: 잘못된 키 → StubProvider 폴백 대신 명확한 오류 이벤트(`error.code=provider_error`)

**검증**

```bash
# .env 에 DEEPSEEK_API_KEY 설정 후
curl -s http://localhost:8000/api/v1/models -H "Authorization: Bearer $TOKEN"   # configured=true
websocat "ws://localhost:8000/ws/chat?token=$TOKEN"                              # 실제 토큰 스트리밍 확인
```

**DoD**

- [ ] 실제 키로 `chat.delta` 스트리밍이 1초 이내 첫 토큰을 보내고 `chat.completed.text` 가 최종 텍스트와 같다.
- [x] 툴콜이 필요한 프롬프트에서 모델 → 툴 1회 이상 → 최종 응답까지 이어지고, 각 단계가 `messages` 에 남는다.
- [ ] 키를 지우면(또는 `FORCE_STUB_MODELS=true`) 모든 요청이 스텁으로 안전하게 폴백한다.

---

## Day 4 — 승인 게이트 + Android 채팅 E2E

**목표**: 앱에서 대화하고, 고위험 작업은 앱의 승인 카드 터치로만 진행된다.

- [ ] `app/approvals.py` (또는 오케스트레이터 내) 위험도 분류기: 툴 메타데이터 `risk` + 인자 기반 보정 (예: 도메인 허용목록 밖, 발송/결제/삭제 키워드)
- [ ] 승인 대기 태스크를 DB 기반으로 복원 (재시작 후에도 pending 승인 유지, TTL 은 `expires_at` 기준)
- [ ] 승인 결정 API/WS 를 멱등하게 (같은 결정 재전송은 200, 반대 결정은 409)
- [ ] Android: `ChatScreen` 스트리밍 말풍선, `ApprovalCard` 위험도/요약/인자 표시, 승인·거절 후 상태 갱신
- [ ] Android: WS 재연결(지수 백오프), 연결 상태 표시, 앱 재진입 시 `listPendingApprovals()` 로 카드 복원
- [ ] Android: `POST /api/v1/devices/register` 로 첫 실행 시 기기 등록 (device_id 는 `Settings.Secure.ANDROID_ID`)
- [ ] `adb reverse tcp:8000 tcp:8000` 로 실기기 테스트 경로 정리

**검증**

```bash
cd open-pickle/android && ./gradlew :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
# 앱에서 "!demo-approval 테스트 발송" → 승인 카드 → 승인 → "완료" 확인
```

**DoD**

- [ ] 앱에서 보낸 메시지가 스트리밍(토큰 단위)으로 표시되고, 화면 회전·백그라운드 후 복귀 시에도 대화가 유지된다.
- [ ] 승인 카드에서 [거절] → 태스크 `canceled`, [승인] → 태스크 `completed`, 방치 → TTL 후 `expired` 로 앱 상태가 갱신된다.
- [ ] 서버 재시작 후에도 앱이 자동 재연결하고 대기 중 승인 카드를 다시 표시한다.

---

## Day 5 — 음성 세션 (Gemini Live)

**목표**: 포그라운드 음성 세션으로 말하고 들을 수 있다.

- [ ] `POST /api/v1/voice/sessions`: Gemini Live 세션 토큰 발급(또는 릴레이 세션 등록) — 실제 프로바이더 연동, 만료·1회용 검증
- [ ] `WS /ws/voice`: 오디오 프레임 업링크(16kHz PCM16) / 다운링크(24kHz PCM16) ↔ Gemini Live 중계, 대화 내용을 `conversation_id` 로 저장
- [ ] `VoiceSessionService.kt`: `POST /api/v1/voice/sessions` 호출 → `AudioRecord`/`AudioTrack` ↔ WebSocket, 상태 `StateFlow` 노출
- [ ] `RECORD_AUDIO` 권한 거부 시 안내 후 즉시 종료, Android 14 `FOREGROUND_SERVICE_MICROPHONE` 요건 충족
- [ ] 알림의 [중지] 액션 → 세션 정리(`stopForeground`, 소켓 종료)
- [ ] 음성 중 텍스트 전사 표시(간단히 `chat.completed`/전사 이벤트로 말풍선 추가)

**검증**

- [ ] 에뮬레이터/실기기에서 "음성 세션" 버튼 → 말하기 → 응답 오디오 재생 → [중지] → 마이크 표시 꺼짐.
- [ ] `GET /api/v1/chat/messages?conversation_id=...` 에 음성 대화 내용이 남는다.

**DoD**

- [ ] 첫 발화 후 2초 이내 첫 응답 오디오가 재생된다(네트워크 정상 기준).
- [ ] 세션 만료(300초) 시 소켓이 끊기고 앱이 안내한다.
- [ ] 마이크 권한이 없으면 서비스가 시작되지 않고 크래시가 없다.

---

## Day 6 — 브라우저 워커 (내 맥북 Chrome CDP) + 승인 게이트 연동

**목표**: 내 소유 기기의 로그인 세션으로 브라우저 작업을 하고, 사람 확인은 사용자에게 넘긴다.

> 진행(2026-12-26): **읽기 전용 v1** — `browser_open_url` (헤드리스 Chromium, SSRF 가드, 도메인 허용목록, 본문 8,000자·시간 15초 상한)을 `ToolRegistry` 에 LOW 로 등록했다. 아래 CDP 세션·승인 게이트·사람 확인 인계 항목은 아직 미완이다.

- [ ] `BrowserWorker` 를 오케스트레이터 툴로 등록: `browser.open`, `browser.read_text`, `browser.screenshot`, `browser.click`, `browser.fill`
- [ ] `browser.open`/`read_text`/`screenshot` = low, `browser.fill` = medium, `browser.click`(제출·전송) = high → 승인 게이트 통과
- [ ] 허용 도메인 외 탐색 차단 (`BrowserPolicyError` → 모델에 오류 반환, 사용자 알림)
- [ ] 사람 확인 감지 → 태스크 `waiting_approval` + "본인 기기 화면에서 완료해 주세요" 메시지 + 스크린샷 첨부. **우회·자동 풀이 코드 없음**
- [ ] 사용자가 완료했다고 알리면(승인 카드의 "완료했어요" 액션) 워커가 `snapshot()` 재확인 후 이어서 진행
- [ ] 맥북 Chrome 실행 안내를 `/api/v1/models` 또는 헬스 상세에 노출 (`cdp_launch_command()`)

**검증**

```bash
# 맥북
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="$HOME/.open-pickle/chrome-profile"
curl -s http://127.0.0.1:9222/json/version    # CDP 살아 있는지
# 런타임 .env
# OPEN_PICKLE_BROWSER_CDP_URL=http://<맥북-tailscale-ip>:9222
# OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS=example.com
```

**DoD**

- [ ] 허용 도메인 페이지 본문을 읽어 채팅 응답에 요약해 준다.
- [ ] 허용 목록 밖 URL 은 `BrowserPolicyError` 로 거부된다.
- [ ] 로그인 필요한 페이지에서 내 프로필의 세션이 그대로 유지된다(재로그인 없음).
- [ ] 사람 확인 페이지에서 작업이 멈추고 사용자에게 안내된다. 안내 후 사용자가 직접 완료하면 이어진다.

---

## Day 7 — 알림 동기화 · 빌드 · 데모 · 마감

**목표**: 실기기에서 1주차 데모를 처음부터 끝까지 재현하고 문서를 마감한다.

- [ ] (선택) Android `NotificationListenerService` 로 허용한 앱 알림만 모아 `POST .../notifications/sync` 로 배치 전송
- [ ] Android: 주기적 outbox 폴링(`GET .../notifications/outbox?since_id=`) + `since_id` 보관, 알림 탭 시 해당 승인/대화로 이동
- [ ] `POST /api/v1/devices/register` 를 앱 첫 실행·토큰 갱신 시 호출
- [ ] `./gradlew :app:assembleDebug` 로 debug APK 빌드, 실기기 설치 확인 (release 서명은 Week 2)
- [ ] `scripts/demo.sh` (선택): 헬스체크 → 채팅 → 승인 흐름을 curl 로 재현
- [ ] 문서 최신화: `README.md` 빠른 시작, `docs/architecture.md` 변경점, `docs/openapi.yaml` 실제 구현과 대조
- [ ] `python3 -m py_compile`, `yaml.safe_load(openapi.yaml)` 최종 검증

**데모 시나리오 (모두 통과해야 함)**

1. 앱에서 "오늘 일정 요약해 줘" → 스트리밍 응답 표시, 태스크 `completed`
2. 앱에서 "!demo-approval 메일 발송" → 승인 카드 → 승인 → 완료 / 거절 → 취소
3. (Day 5) 음성 세션 시작 → 말하기 → 응답 재생 → 중지
4. (Day 6) 허용 도메인 페이지 읽기 요약 → 허용 밖 URL 거부 → 사람 확인 페이지에서 정지·안내

**DoD**

- [ ] 위 데모 시나리오 4개가 실기기 APK + 개인 런타임(스텁 또는 실제 키)으로 재현된다.
- [ ] 서버 재시작 후에도 대화·승인 이력이 남고 앱이 자동 재연결한다.
- [ ] 저장소에 비밀 값(API 키, 개인 토큰)이 커밋되지 않았다 (`.env` 는 예시만).
- [ ] `openapi.yaml` 과 `server/app` 의 경로·스키마가 일치한다.

---

## 1주차 전체 완료 기준 (Definition of Done)

1. **동작**: 텍스트 채팅 스트리밍, 고위험 승인 게이트(승인/거절/TTL), 음성 세션, 브라우저 워커(허용목록·사람 확인 인계)가 개인 런타임 + Android 앱에서 돈다.
2. **소유**: API 키·대화·기억·감사 로그가 사용자 런타임(로컬 docker compose)에만 저장된다.
3. **안전**: 캡차·사람 확인 우회 코드가 0줄이다. 고위험 동작은 승인 없이 실행되지 않는다(테스트로 확인).
4. **재현성**: 새 환경에서 `cp .env.example .env && docker compose up --build` → `./gradlew :app:assembleDebug` → 데모 시나리오 재현.
5. **문서**: README·architecture·openapi·week1-mvp 가 실제 코드와 일치한다.
6. **검증**: `py_compile` 전 파일 통과, `openapi.yaml` YAML 파싱 통과, 데모 시나리오 4종 통과 로그.
