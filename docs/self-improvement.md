# 자기개선 루프 (Self-Improvement, #192)

채팅 안에서 "이거 고쳐 줘 / 다음부터 이렇게 해 줘"라고 하면, 오픈피클이 그 요청을 분류해
**코드 배포 없이 바로 반영(Track A)** 하거나 **코드 개선 요청으로 접수(Track B)** 하는 구조다.
수동으로 이슈를 옮겨 적지 않아도 채팅이 개선 요청의 입구가 된다.

```
사용자: "다음부터 날씨 물으면 미세먼지도 같이 알려줘"
   └─ 말투·형식·기본 동작 → Track A: improvement_rules 저장 → 다음 턴부터 시스템 컨텍스트에 주입

사용자: "메일 보낼 때 첨부가 자꾸 빠져. 버그 같아"
   └─ 코드·기능 수정 필요 → Track B: improvement_requests 접수 → (토큰 있으면 GitHub 이슈) → Capy PR → 승인 → 머지
```

## 1. Track A — 즉시 반영 규칙 (`improvement_rules`)

| 항목 | 내용 |
| --- | --- |
| 테이블 | `improvement_rules` (`id`, `scope`, `title`, `instruction`, `source_request`, `enabled`, `created_at`, `updated_at`) |
| 툴 | `self_improve_rule_add` · `self_improve_rule_toggle` · `self_improve_list` |
| 주입 | 매 대화 턴 시작 때 활성(`enabled=true`) 규칙을 `[사용자가 요청한 개선 규칙 — …]` 블록으로 시스템 컨텍스트에 넣는다 |
| 상한 | 최신 **30개**(`MAX_RULES_IN_BLOCK`) · 전체 **4,000자**(`MAX_RULES_BLOCK_CHARS`) · 활성 규칙 최대 **30개**(`MAX_ACTIVE_RULES`) |
| 되돌리기 | `self_improve_rule_toggle` 로 끄기(`disable`) · 다시 켜기(`enable`) · 지우기(`delete`). 다음 턴부터 즉시 반영 |

- `scope` 는 지금은 단일 사용자 런타임이라 항상 `user` 다.
- 규칙 블록은 **사용자가 직접 켠 규칙**이지만, 시스템 프롬프트·승인 절차·안전 원칙을 바꾸지 못한다고
  프롬프트와 블록 머리글에 적혀 있다. 규칙 저장 전 내용은 볼트 비밀값 가리기(`vault.redact`)를 거쳐 주입된다.
- 쓰기 툴(`rule_add`, `rule_toggle`)은 `risk=low`·`changes=true`·`confirm_after_untrusted=true` 다.
  평소 대화에서는 승인 없이 바로 실행하고, 외부 글(웹페이지·첨부 문서)을 읽은 대화에서는 승인을 묻는다.
- 규칙을 추가할 때 `instruction` 이 같은 활성 규칙이 이미 있으면 새로 만들지 않고 그 규칙을 돌려준다.
- 활성 규칙이 30개면 더 추가·다시 켜기를 거부한다. `self_improve_list` 로 보고 안 쓰는 규칙을 먼저 끄거나 지운다.

### 사용 예시

```
사용자: 다음부터 표는 복사하기 쉬운 마크다운으로 줘
비서: (self_improve_rule_add title="표 형식" instruction="표는 복사하기 쉬운 마크다운으로 준다")
      → "다음 턴부터 표는 복사하기 쉽게 드릴게요."

사용자: 그 규칙 빼줘
비서: (self_improve_list → id 확인 → self_improve_rule_toggle action="disable")
      → "표 형식 규칙을 껐습니다. 다음 턴부터 적용되지 않습니다."
```

## 2. Track B — 코드·기능 개선 요청 (`improvement_requests`)

| 항목 | 내용 |
| --- | --- |
| 테이블 | `improvement_requests` (`id`, `title`, `kind`, `user_request`, `repro_context`, `expected_behavior`, `status`, `github_issue_number`, `github_issue_url`, `github_pr_url`, `created_at`, `updated_at`) |
| `kind` | `bug` · `feature` · `ux` · `prompt` |
| `status` | `queued` → `issue_opened` → `pr_opened` → `merged` (또는 `rolled_back`, `failed`) |
| 툴 | `self_improve_request_code` · `self_improve_list` |

1. `self_improve_request_code` 가 인자를 검사하고 **민감정보를 가린 뒤** DB 에 `queued` 로 저장한다.
2. 서버에 GitHub 토큰이 설정돼 있으면 `OPEN_PICKLE_GITHUB_REPO`(기본 `yun-lim/open-pickle`)에
   라벨 `self-improve` 이슈를 만들고, 성공하면 `status=issue_opened`, `github_issue_number`,
   `github_issue_url` 을 기록한다.
3. 토큰이 없거나 GitHub 호출이 실패하면 `queued` 로 남기고 그 사실을 돌려준다. (결과를 모르면 재시도하지 않고 "미확인"으로 알린다.)
4. 같은 제목의 진행 중 요청(`queued`·`issue_opened`·`pr_opened`)이 있으면 새로 만들지 않고 기존 요청을 돌려준다.

### GitHub 연결 (선택)

`server/.env`(또는 `deploy/oci/.env`)에 값을 넣고 `install.sh` 를 다시 실행한다.

```bash
# Issues: write 권한이 있는 fine-grained PAT (또는 repo 권한이 있는 classic PAT)
OPEN_PICKLE_GITHUB_TOKEN=
OPEN_PICKLE_GITHUB_REPO=yun-lim/open-pickle
```

- 다른 용도로 쓰는 흔한 이름(`GITHUB_TOKEN` 등)은 읽지 않고 **`OPEN_PICKLE_GITHUB_TOKEN` 만** 읽는다.
- 토큰 값은 `/health`·이벤트·로그·툴 결과 어디에도 나오지 않는다(`configured` 여부만 불리언으로 노출).
- `self_improve_list` 의 `github_issue_configured` 로 연결 여부를 확인한다.

### 민감정보 가리기 (`redact_sensitive`)

외부(GitHub 이슈)로 나가는 `title`·`user_request`·`repro_context`·`expected_behavior` 는 **저장 전에**
볼트 가리기(`vault.redact`)와 `redact_sensitive()` 를 거쳐 다음 값을 `[가림]` 으로 바꾼다.

- API 키: `sk-…`, `ghp_`/`gho_`/`ghu_`/`ghs_`/`ghr_…`, `github_pat_…`, `AKIA…`/`ASIA…`, `AIza…`, `xox?-…`, `glpat-…`, `npm_…`
- `Bearer <토큰>`, `https://user:pass@host` 형태의 주소 속 비밀번호
- `token=…`, `password: …`, `api_key=…` 같은 키·값 쌍
- 이메일 주소
- 한국 전화번호(`010-1234-5678`, `010 1234 5678`, `01012345678`, `+82 10-1234-5678`, `02-123-4567` 등)

### 이슈 본문

이슈 제목은 `[self-improve] <제목>` 이고, 본문에는 요청 ID·종류·사용자 요청·재현 맥락·기대 동작과
아래 **처리 규약**이 함께 적힌다. 인증·토큰·결제·권한·시크릿·안전장치에 닿는 요청에는
`needs-human` 라벨이 추가로 붙는다.

## 3. 안전 원칙 (하드 가드)

- **런타임에 서버 코드·`main` 을 직접 덮어쓰거나 재시작하지 않는다.** 개선은 이슈 → PR → 소유자 승인 →
  머지·배포 경로로만 반영한다.
- **자동 머지 금지(하드 가드)**: 인증·토큰·결제·권한·시크릿·자기개선 안전장치 자체를 고치는 변경은
  자동 머지하지 않고 소유자 승인을 받는다(`needs-human` 라벨).
- 외부 GitHub 이슈 본문에는 민감정보가 남지 않는다(`redact_sensitive` 유닛 테스트 있음).
- 규칙과 요청은 채팅에서 조회(`self_improve_list`)·끄기·되돌리기(`self_improve_rule_toggle`)가 가능하다.

## 4. Capy 자동 PR 워커 연동 규약

Track B 이슈를 Capy(또는 다른 워커)가 처리할 때의 약속:

| 단계 | 규약 |
| --- | --- |
| 트리거 | `self-improve` 라벨이 붙은 이슈. `needs-human` 이 있으면 자동 머지 금지 |
| 브랜치 | `self-improve/issue-{N}` (`{N}` = GitHub 이슈 번호). `main` 에 직접 푸시하지 않는다 |
| 테스트 | `cd server && ruff check . && pytest -q` 통과. 관련 테스트를 함께 추가·갱신한다 |
| PR | 본문에 `Closes #{N}`. CI(`server.yml`) 초록불 확인 |
| 승인 게이트 | 저위험(문서·테스트·일반 버그 수정)은 검증 뒤 워커가 머지할 수 있다. **하드 가드(인증·토큰·결제·권한·시크릿·자기개선 안전장치)는 소유자 승인 필수** |
| 상태 반영 | PR 을 열면 `improvement_requests.github_pr_url`·`status=pr_opened`, 머지하면 `merged` 로 갱신 |
| 롤백 | 문제가 있으면 PR revert 또는 이전 배포로 되돌린다. 운영 DB 는 `deploy/oci/restore.sh`(검증 먼저, `--apply --yes` 로 적용)로 되돌릴 수 있다. Track A 규칙은 채팅에서 `self_improve_rule_toggle` 로 즉시 끈다 |

## 5. 스키마와 마이그레이션

- 이 저장소는 번호 붙은 마이그레이션 파일이 없고, `server/db/init.sql` 에 `CREATE TABLE IF NOT EXISTS` 로
  정의하고 `PostgresStore.open()` 이 같은 DDL(`MIGRATIONS`, `SCHEDULES_SCHEMA_SQL`, `IMPROVEMENTS_SCHEMA_SQL`)을
  다시 실행한다(idempotent). 새 표 두 개도 같은 방식으로 추가했다.
- `Store` 인터페이스(`server/app/store.py`)의 `add_improvement_rule`·`get_improvement_rule`·
  `list_improvement_rules`·`update_improvement_rule`·`delete_improvement_rule`,
  `create_improvement_request`·`get_improvement_request`·`list_improvement_requests`·
  `update_improvement_request` 를 `InMemoryStore` 와 `PostgresStore` 가 모두 구현한다.
- 변경은 `audit_log` 에 `improvement_rule.*` / `improvement_request.*` 로 남는다.

## 6. 검증

```bash
cd server
ruff check .
python3 -m pytest -q tests/test_self_improve.py
```

`tests/test_self_improve.py` 는 민감정보 가리기, Track A 규칙 주입·상한·되돌리기, Track B `queued` 저장,
GitHub 이슈 생성(가짜 HTTP), 하드 가드 라벨, GitHub 실패 시 `queued` 유지, 시스템 프롬프트 문구를 검증한다.
`make_client` 를 쓰는 시험은 `OPEN_PICKLE_TEST_DATABASE_URL` 이 있으면 Postgres 구현에서도 함께 돈다.
