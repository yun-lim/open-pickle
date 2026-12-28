---
name: Open Pickle Android — Design v3 (Ultra Minimal)
description: "Monochrome, one signal — white canvas, charcoal ink, 1px hairlines. Color left only on a 6px connected dot and a quiet HIGH text. Same security/honesty contract as v2, with more than half the decoration removed."
colors:
  # Light
  canvas: "#FFFFFF"
  surface-subtle: "#F6F6F7"
  user-bubble: "#F2F2F4"
  ink: "#111113"
  ink-secondary: "#6E6E73"
  ink-tertiary: "#71717A"
  hairline: "#E8E8EC"
  hairline-soft: "#F1F1F4"
  cta: "#111113"
  on-cta: "#FFFFFF"
  success: "#1F9D55"
  danger: "#C93B2B"
  warning: "#9A5B00"
  # Dark
  dark-canvas: "#0C0C0E"
  dark-card: "#161618"
  dark-subtle: "#1E1E22"
  dark-hairline: "#26262A"
  dark-ink: "#F5F5F7"
  dark-ink-secondary: "#9C9CA4"
  dark-ink-tertiary: "#85858D"
  dark-cta: "#F5F5F7"
  dark-on-cta: "#111113"
  dark-success: "#30D158"
  dark-danger: "#F06A5E"
  dark-warning: "#E0A24A"
typography:
  family: "FontFamily.Default (Roboto + 기기 한글 폰트 폴백) — 웹 미리보기만 Pretendard"
  ramp:
    titleLarge: "20sp / 28sp / 600"
    titleMedium: "17sp / 24sp / 600"
    titleSmall: "16sp / 24sp / 600"
    bodyLarge: "16sp / 25sp / 400 (≈1.55)"
    bodyMedium: "14sp / 20sp / 400"
    bodySmall: "12sp / 16sp / 400"
    labelLarge: "14sp / 20sp / 600"
    labelMedium: "12sp / 16sp / 500"
    labelSmall: "12sp / 16sp / 500"
  chatUser: "15sp / 22sp / 400"
  mono: "13sp / 19sp Monospace — 도구 이름·코드 스팬·식별자에만"
rounded:
  field: "12dp"
  button: "12dp"
  card: "18dp"
  bubble: "18dp"
  sheet: "26dp"
  composer: "28dp"
  full: "999dp"
spacing:
  "2": "2dp"
  "4": "4dp"
  "6": "6dp"
  "8": "8dp"
  "10": "10dp"
  "12": "12dp"
  "16": "16dp"
  "18": "18dp"
  "20": "20dp"
  "22": "22dp"
  "24": "24dp"
  "32": "32dp"
components:
  app-bar:
    height: "50dp"
    title: "20sp/600 ink"
    connectedDot: "6dp #1F9D55 (정상 연결 시에만, 텍스트 없음)"
    trailing: "40dp 아이콘 버튼 (sliders, 20dp, inkSecondary)"
  approval-card:
    backgroundColor: "{colors.canvas}"
    border: "1dp {colors.hairline}"
    rounded: "18dp"
    padding: "13dp 16dp 12dp"
  button-primary:
    backgroundColor: "{colors.cta}"
    textColor: "{colors.on-cta}"
    rounded: "12dp"
    height: "46dp (터치 타깃 48dp)"
  button-secondary:
    backgroundColor: "{colors.surface-subtle}"
    textColor: "{colors.ink}"
    rounded: "12dp"
    height: "46dp"
  user-bubble:
    backgroundColor: "{colors.user-bubble}"
    textColor: "{colors.ink}"
    rounded: "18dp"
    padding: "8dp 14dp"
  composer:
    backgroundColor: "{colors.canvas}"
    border: "1dp {colors.hairline}"
    rounded: "28dp"
    height: "52dp"
    shadow: "0 1dp 2dp 4% + 0 6dp 18dp 7% (미세)"
  sheet:
    backgroundColor: "{colors.canvas}"
    rounded: "26dp 26dp 0 0"
    padding: "8dp 22dp 0"
  field:
    border: "1dp {colors.hairline}"
    rounded: "12dp"
    height: "44dp"
---

# Open Pickle Android — DESIGN.md (v3, 울트라 미니멀)

> **상태**: 시안 v3 · 2026-12-26 · 아직 구현 전(저장소 수정 없음).
> **기준 코드**: `main 2fb228e` (PR #28 스케줄 목록·PR #30 승인 만료 반영 — v2와 동일 기준).
> **선행 시안**: v2 ("딜 잉크 온 페이퍼"). 이 문서는 v3의 최종 토큰이자 v2에서 **덜어낸 것**의 기록이다. v2의 계약표·검증 계획·구현 순서는 그대로 유효하며, 바뀐 것은 시각 토큰과 컴포넌트 표현뿐이다.
> **검토 산출물(시안 검토용 렌더, 저장소 미포함)**: 5개 폰 시안(라이트 채팅 · 다크 채팅 · 볼트 시트 · 서버 연결 시트 · 스케줄 목록, 2640×3520 @2x) · v2 ①번 화면 1:1 비교(달라진 점 4줄 포함, 1920×2358 @2x).
> **렌더**: Playwright Chromium, `device_scale_factor=2`, `full_page`. 서체는 Pretendard(가용 폰트)이며 실제 앱은 시스템 기본 서체다. 렌더 목업은 "실제 에뮬레이터 캡처 아님"을 명시한다.

---

## 1. 방향 — "Monochrome, one signal"

v2는 종이빛 표면 + 딜 그린 액센트 + 클레이/앰버 의미색으로 "브랜드 있는 유틸리티"를 만들었다. 사용자 피드백 **"쫌더 미니멀하면서 세련되게 안될까?"** 에 대해 v3는 **색과 장식을 절반 이상 덜어내고, 남은 것은 타이포·여백·1px 헤어라인으로 위계를 만든다.**

참고 감성(복제하지 않고 원리만): Things 3, Linear Mobile, Claude iOS/Android, Apple Notes — 극단적 절제, 넉넉한 여백, 정밀한 타이포, 1px 헤어라인, 차분한 무채색.

핵심 원칙 5:

1. **색은 무채색 한 줄기** — 흰 캔버스 `#FFFFFF`, 잉크 `#111113`, 보조 `#6E6E73`, 희미 `#71717A`, 헤어라인 `#E8E8EC`, 서브 배경 `#F6F6F7`. 색 면(초록·보라·파랑·클레이·앰버)은 **0개**.
2. **CTA는 딥 차콜 블랙** — 주요 행동(승인·저장·볼트에 저장·전송)만 `#111113` 채움 + 흰 글씨. 다크에서는 반전(`#F5F5F7` + `#111113`).
3. **시그널은 두 점뿐** — ① 연결됨 6px 그린 점 `#1F9D55` ② 위험도 `HIGH`의 차분한 레드 텍스트 `#C93B2B`. 경고(MEDIUM·재연결·전송 미확인)는 앰버 텍스트 `#9A5B00`. **배경으로 칠하지 않는다.**
4. **크롬은 조용히** — 헤더에는 단어표식과 작은 아이콘 하나. 정상 연결은 점 하나로 말하고, 비정상일 때만 얇은 상태 줄이 나타난다. "승인 대기 N건 보기" 스트립은 없다(카드가 오면 피드가 그 카드로 간다).
5. **정직성 계약은 100% 그대로** — 승인 카드의 위험도·요약·도구·인자·만료·상태 문구, 전송 거절/미확인 구분, 자동 재전송 금지, `FLAG_SECURE`·복사 차단, 허용 호스트 안내. 이 문서 §8이 체크리스트다.

---

## 2. v2 → v3: 덜어낸 것 (핵심 4줄 요약은 `v2-vs-v3.png` 하단)

| # | v2 (딜 잉크 온 페이퍼) | v3 (울트라 미니멀) | 왜 |
|---|---|---|---|
| 1 | 종이빛 캔버스 `#F5F7F3` + 딜 그린 primary `#2C5B3A` + 종이톤 표면 4단계 | 순백 `#FFFFFF` 캔버스 · 차콜 `#111113` CTA · 서브 `#F6F6F7` 하나 | 색 면을 걷어내면 콘텐츠(텍스트·카드)가 앞으로 나온다 |
| 2 | 딜 그린이 버튼·링크·연결점·켜짐점·틴트 말풍선까지 점유 | **그린 = 연결됨 6px 점 하나뿐** (켜짐 점은 스케줄 목록에서만 같은 그린) | "액센트 하나"를 더 좁혀 시그널로만 |
| 3 | 클레이 `errorContainer` 승인 대기 스트립 + `errorContainer` 위험도 칩 + 앰버 `warningContainer` | 스트립 삭제 · 칩 배경 없음 · `위험도` 회색 라벨 + `HIGH` 레드 텍스트 12sp 한 개 | 에러 색 면이 사라져 카드가 조용해짐 |
| 4 | 헤더: 제목 + "실시간 연결됨" 한 줄(점+문구) | 제목 옆 **6px 점 하나**. 오프라인·재연결·오류일 때만 얇은 상태 줄(§6.2) | 정상 상태는 말하지 않는다 |
| 5 | "승인 대기 1건 보기" 에러 틴트 스트립 | **삭제** (승인 카드는 피드 안에 있다) | 중복 정보 제거 |
| 6 | 승인 카드 안 회색 스코프 박스(`surfaceContainerLow`) | 배경 없는 **2열 label/value 리스트** (62dp 라벨 열, 3dp 행 패딩) | 박스 하나 덜어내고 타이포로 정렬 |
| 7 | `만료까지 04:41` (시계 아이콘 + 굵은 숫자) | `04:41 남음 · 19:45 만료` — 같은 정보, 더 조용한 문장 | 브리프 문구 그대로 |
| 8 | 사용자 말풍선 연그린 `#CFE6D2` | `#F2F2F4` 미니멀 필 (18dp, 8×14dp, 15/22sp) | 틴트 제거 |
| 9 | AI 답변 16/24 (`bodyLarge`) | 16/**25sp** (≈1.55) 순수 텍스트, 링크도 잉크+밑줄 | 읽기 리듬 |
| 10 | 하단 컴포저 바: 흰 바 + 상단 1dp 구분선 + 44dp 원형 전송 | **구분선 없음** — 떠 있는 순백 캡슐(28dp, 1dp 헤어라인, 미세 그림자) + 36dp 원형 ↑ | "떠 있는" 느낌으로 바닥을 비움 |
| 11 | 시트 입력 필드 1dp `outline #6E786C`(진한 테두리), 46dp | 1dp **헤어라인 `#E8E8EC`**, 44dp, 라벨 위·힌트 12sp | 밀도 낮춤 |
| 12 | 볼트 시트 상단 회색 보안 배지 칩(`surfaceContainerHigh`) | 작은 자물쇠 12dp + **옅은 캡션 1줄** `FLAG_SECURE · 복사/캡처 차단` | 배지 → 캡션으로 통합(고지 유지) |
| 13 | 연결 시트 보조 행 2개 = 회색 채움 박스 | 헤어라인 구분선의 **플레인 행** (48dp) | 카드/박스 수 줄임 |
| 14 | 스케줄 행: 유형 칩 + 상태 칩(4색) | 유형은 플레인 텍스트 `매일 · ● 켜짐`, 최근 실행은 텍스트(`완료`/`실행 중`/`실패` 레드) | 칩 3종 제거 |
| 15 | `TopAppBar` 안 '설정' 슬라이더 22dp, 타이틀 20/600 | 동일 구조, 아이콘 20dp `inkSecondary`(더 조용) | — |

**그대로 남긴 것**: 순수 텍스트 AI 답변(말풍선 없음), 거절→승인 버튼 순서(기본 거절), ModalBottomSheet 3종, 4dp 간격 스케일, 12sp 하한, sp 단위, tabular numerals, 모노는 도구 이름·코드만, 아이콘 1세트(1.7dp 스트로크), 정적 점(깜빡임 없음).

---

## 3. 색 (Color tokens)

### 3.1 Light — "White, one signal"

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `canvas` | `#FFFFFF` | 화면 배경, 시트, 승인 카드, 컴포저 캡슐, 입력 필드 |
| `surfaceSubtle` | `#F6F6F7` | 서브 배경 — 거절/취소/닫기 버튼, 안내 스트립, 비활성 전송 원 |
| `userBubble` | `#F2F2F4` | 사용자 말풍선 필 |
| `ink` | `#111113` | 본문·제목·값·링크·입력 텍스트 |
| `inkSecondary` | `#6E6E73` | 보조 — 라벨, 캡션, 아이콘, 필드 라벨 |
| `inkTertiary` | `#71717A` | 희미 — 플레이스홀더, 힌트, `답변 수신됨`, `#F6F6F7` 위에서는 쓰지 않음 |
| `hairline` | `#E8E8EC` | 1px 보더 — 카드, 입력 필드, 시트 행 구분선, 컴포저 |
| `hairlineSoft` | `#F1F1F4` | 카드 내부 구분선(만료 행 위) |
| `cta` / `onCta` | `#111113` / `#FFFFFF` | 승인·볼트에 저장·저장·전송(활성) |
| `success` | `#1F9D55` | **점 전용** — 연결됨 6px, 스케줄 켜짐 5px (텍스트에 쓰지 않음) |
| `danger` | `#C93B2B` | `HIGH`, `실패`, `전송되지 않음`, 볼트 오류 문구 |
| `warning` | `#9A5B00` | `MEDIUM`, 재연결/연결 불가 상태 점+wording, `전송 미확인` |
| `minor` | `#A1A1A6` | 장식 전용 — `·` 구분자, 꺼짐 점, chevron (텍스트 금지) |
| `scrim` | `#111113` 45% | 시트 딤 |

### 3.2 Dark — "Near-black, inverted CTA"

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `canvas` | `#0C0C0E` | 화면 배경 |
| `card` | `#161618` | 승인 카드, 입력 필드, 컴포저 캡슐 |
| `subtle` | `#1E1E22` | 사용자 말풍선, 거절 버튼 |
| `hairline` | `#26262A` | 카드·필드·구분선 |
| `hairlineSoft` | `#1E1E22` | 카드 내부 구분선 |
| `ink` | `#F5F5F7` | 본문·제목 |
| `inkSecondary` | `#9C9CA4` | 보조 |
| `inkTertiary` | `#85858D` | 희미 |
| `cta` / `onCta` | `#F5F5F7` / `#111113` | 승인·저장·전송(활성) — 밝은 버튼 + 어두운 글씨 |
| `sendOff` | `#2A2A2F` | 비활성 전송 원 |
| `success` | `#30D158` | 연결됨 점·켜짐 점 |
| `danger` | `#F06A5E` | `HIGH`, `실패` |
| `warning` | `#E0A24A` | `MEDIUM`, 재연결, `전송 미확인` |

### 3.3 대비 검증 (계산값 · WCAG 2.1)

| 조합 | 대비 | 기준 |
|---|---|---|
| L: ink `#111113` / canvas `#FFFFFF` | **18.86** | 본문 ≥4.5 ✅ |
| L: inkSecondary `#6E6E73` / white | **5.07** | ✅ |
| L: inkSecondary / `#F6F6F7` | **4.70** | ✅ |
| L: inkTertiary `#71717A` / white | **4.83** | ✅ (`#F6F6F7` 위 4.47 → 금지) |
| L: ink / userBubble `#F2F2F4` | **16.87** | ✅ |
| L: white / cta `#111113` | **18.86** | ✅ |
| L: ink / `#F5F5F7`(거절 버튼) | **17.32** | ✅ |
| L: danger `#C93B2B` / white | **5.07** | ✅ |
| L: warning `#9A5B00` / white | **5.43** | ✅ |
| L: success `#1F9D55` / white — 6px 점(그래픽) | **3.49** | 비텍스트 ≥3 ✅ |
| L: hairline `#E8E8EC` / white — 장식 보더 | 1.22 | 장식 ✅ (텍스트·필수 경계 아님) |
| D: ink `#F5F5F7` / canvas `#0C0C0E` | **17.95** | ✅ |
| D: ink / card `#161618` | **16.60** | ✅ |
| D: inkSecondary `#9C9CA4` / `#161618` | **6.63** | ✅ |
| D: inkTertiary `#85858D` / `#161618` | **4.94** | ✅ |
| D: inkTertiary / subtle `#1E1E22` | **4.54** | ✅ |
| D: onCta `#111113` / cta `#F5F5F7` | **17.32** | ✅ |
| D: danger `#F06A5E` / `#161618` | **5.96** | ✅ |
| D: warning `#E0A24A` / `#161618` | **8.12** | ✅ |
| D: success `#30D158` / `#0C0C0E` — 점 | **9.67** | ✅ |
| D: 비활성 전송 아이콘 `#85858D` / `#2A2A2F` | 3.90 | 비텍스트 ≥3 ✅ |

**Named rules**

- **The One Ink Rule** — 색 면은 `#111113`(또는 다크에서 `#F5F5F7`) 하나. 두 번째 브랜드 색을 만들지 않는다.
- **The Single Signal Rule** — 그린은 점(연결·켜짐)에만, 레드는 텍스트(`HIGH`·`실패`·거절)에만, 앰버는 텍스트(경고)에만. **의미색을 배경으로 칠하지 않는다.**
- **The Hairline Rule** — 경계는 1dp 헤어라인. 그림자는 컴포저와 시트 부양에만.
- **The Quiet Chrome Rule** — 정상 상태는 말하지 않는다(점 하나). 비정상만 텍스트로.
- **The Contrast Floor Rule** — 본문·캡션 ≥4.5:1, 그래픽·점 ≥3:1. 새 색 쌍을 추가하면 계산해서 이 표에 기록한다.
- **The No Glow Rule** — 그라데이션·글로우·블러 없음. 유일한 그림자는 컴포저(미세)와 시트(상단)뿐.

### 3.4 상태별 색 매핑 (v2 → v3)

| 의미 | v2 | v3 |
|---|---|---|
| `HIGH` 위험도 | `errorContainer` 칩 + `onErrorContainer` | 텍스트만: `위험도` `inkTertiary` + **`HIGH`** `danger` 700 |
| `MEDIUM` 위험도 | `warningContainer` 칩 | `위험도` `inkTertiary` + **`MEDIUM`** `warning` 700 |
| `LOW` 위험도 | `surfaceContainerHigh` 칩 | `위험도` `inkTertiary` + **`LOW`** `inkSecondary` 700 |
| 만료·`Expired` | `error` 텍스트 | `danger` 텍스트 (동일) |
| `RefreshRequired` | `warning` 텍스트 | `warning` 텍스트 (동일) |
| 승인 대기 스트립 | `errorContainer` 바 | **삭제** |
| 스케줄 `실패` | `errorContainer` 칩 | `danger` 텍스트 600 |
| 스케줄 `실행 중` | `primaryContainer` 칩 | `ink` 텍스트 600 |
| 스케줄 `완료`/`아직 없음` | `surfaceContainerHigh`/`Low` 칩 | `inkSecondary` / `inkTertiary` 텍스트 |
| 켜짐/꺼짐 | `primary`/`outline` 점 + 텍스트 | `success`/`minor` 5px 점 + `inkSecondary`/`inkTertiary` 텍스트 |
| 연결됨(정상) | `primary` 점 + "실시간 연결됨" 문구 | `success` 6px 점만 |
| 연결 중/재연결/승인 확인 중 | `warning` 점 + 문구 | `warning` 점 + 얇은 상태 줄(§6.2) |
| 연결 불가/승인 목록 실패 | `error` 점 + 문구 | `danger` 점 + 얇은 상태 줄(§6.2) |

---

## 4. 타이포그래피

- **한 가족** — Android 시스템 기본(`FontFamily.Default` = Roboto + 기기 한글 폰트 폴백). 웹폰트 번들 없음.
- **sp 단위만** — 사용자 글자 크기 설정을 따른다. 12sp가 하한.
- **역할 램프**:

| Material 3 역할 | 크기 / 줄높이 / 굵기 | 쓰임 |
|---|---|---|
| `titleLarge` | 20sp / 28sp / 600, tracking −0.1 | TopAppBar 단어표식("오픈 피클"), 시트 제목 |
| `titleMedium` | 17sp / 24sp / 600, tracking −0.1 | 승인 카드 요약("메일 발송 요청") |
| `titleSmall` | 16sp / 24sp / 600, tracking −0.1 | 스케줄 행 제목 |
| `bodyLarge` | 16sp / 25sp / 400 (≈1.55) | AI 답변, 채팅 본문 |
| (파생) `chatUser` | 15sp / 22sp / 400 | 사용자 말풍선 |
| `bodyMedium` | 14sp / 20sp / 400 | 시트 설명, 입력 필드 텍스트(14.5→14sp 권장) |
| `bodySmall` | 12sp / 16sp / 400 | 힌트, 캡션, `답변 수신됨` |
| `labelLarge` | 14sp / 20sp / 600 | 버튼("승인", "볼트에 저장", "저장") |
| `labelMedium` | 12sp / 16sp / 500 | 필드 라벨, 2열 리스트의 키, 메타 |
| (mono) | 13sp / 19sp Monospace | 도구 이름(`send_email`), 코드 스팬, 식별자 |
| (강조 mono) | 14sp | AI 답변 안 코드 스팬 |

- **tabular numerals** (`fontFeatureSettings = "tnum"`): 카운트다운(`04:41 남음`), `19:45 만료`, 스케줄 `다음 실행` 시각.
- **한국어 줄바꿈** — `word-break: keep-all`(Compose는 기본 한국어 줄바꿈이 공백 기준; 긴 URL·이메일은 `overflow-wrap: anywhere`에 해당하는 줄바꿈 허용). 자간은 0(제목만 −0.1sp 이내).
- **모노는 기계 값에만** — 일반 산문에 "기술적 느낌"용 모노 금지.
- AI 답변 줄 길이: 전체 폭(≈33–34자/줄), 사용자 말풍선 최대폭 84%.

---

## 5. 간격 · 모양 · 깊이 · 아이콘

- **4dp 기준 스케일**: 2, 4, 6, 8, 10, 12, 16, 18, 20, 22, 24, 32, 40.
  - 화면 좌우 거터 20dp(시트 22dp), 카드 패딩 13 × 16dp, 필드 사이 11dp, 버튼 사이 8dp.
  - **피드 리듬**(균일 간격 금지): 승인 카드 → 첫 말풍선 **18dp**, 말풍선 → AI 답변 **8dp**, AI 답변 → 다음 말풍선 **18dp**, 마지막 답변 → `답변 수신됨` **4dp**.
  - 카드 내부: 헤더 → 요약 4dp, 요약 → 리스트 7dp, 리스트 행 3dp 패딩, 만료 행 7dp 위 + 8dp 패딩 + `hairlineSoft` 구분선, 액션 10dp.
  - 시트: 제목 → 설명 4dp, 필드 그룹 11dp, 라벨 → 필드 5dp, 힌트 6dp, 액션 바 14dp 위.
- **모양**:
  - 12dp — 버튼, 입력 필드
  - 18dp — 승인 카드, 사용자 말풍선
  - 26dp — ModalBottomSheet 상단 모서리
  - 28dp — 컴포저 캡슐
  - `full` — 원형 전송 버튼(36dp), 시트 드래그 핸들(36×4dp)
- **깊이**: 카드·필드는 **보더만**, 그림자 없음. 그림자는 ① 컴포저 캡슐 `0 1dp 2dp 4% + 0 6dp 18dp 7%`(다크 `0 6dp 18dp black 45%`) ② 시트 상단 `0 −10dp 32dp 14%` 뿐. 헤어라인+넓은 그림자 조합 금지.
- **아이콘**: Material Symbols Outlined 계열 한 세트, 24dp 그리드, 1.7dp 균일 스트로크, 20dp(앱바·시트 헤더)·16–17dp(행·필드)·12–13dp(캡션·카드 헤더). 이모지·유니코드 글리프 금지. 아이콘 단독 버튼은 `contentDescription`(찾기 → "지난 글 찾기", 설정 → "서버 연결 설정", 전송 → "전송"/"전송 중", 새로고침 → "새로고침").
- **터치 타깃**: 모든 인터랙티브 요소 ≥48×48dp(보이는 크기가 46dp 버튼·40dp 아이콘 버튼이어도 히트 영역은 48dp).

---

## 6. 컴포넌트 명세

치수는 dp/sp. 클래스 이름은 `main 2fb228e` 기준.

### 6.1 TopAppBar — `ChatScreen.kt`

```
┌──────────────────────────────────────────────────┐
│  오픈 피클 ●                                      ⌕(search)  ⚙(sliders) │  ← 20sp/600 + 6dp 점 · 48dp 히트 아이콘 버튼(20dp, inkSecondary)
└──────────────────────────────────────────────────┘
```
- flat, 높이 50dp, 좌 22dp / 우 8dp 패딩. 그림자·색 전환 없음.
- 제목: `app_name` 그대로 **"오픈 피클"**(한 줄, 넘치면 말줄임).
- **연결됨(정상)**: 제목 오른쪽 8dp 뒤 **6dp 그린 점 하나** (`success`, 정적). `role = img`, `contentDescription = "실시간 연결됨"`. 문구 없음.
- trailing: 48dp 히트 아이콘 버튼 둘(아이콘 20dp, `inkSecondary`). `ic_search` — `contentDescription = "지난 글 찾기"` → 지난 글 찾기(§6.16), `ic_sliders` — `contentDescription = "서버 연결 설정"` → 서버 연결 시트.
- 채팅은 하나뿐이다. 새 대화 버튼과 대화 목록은 두지 않는다(§6.12).

### 6.2 연결 상태(비정상일 때만) — 얇은 상태 줄

정상(`실시간 연결됨`)이 아닐 때만 TopAppBar 바로 아래에 **얇은 상태 줄** 한 줄(12sp/16sp, `labelMedium`)을 둔다. 높이 24dp, 좌 22dp, 점 6dp + 문구, `canRetryNow`이면 오른쪽에 텍스트 버튼 **"다시 연결"**(높이 48dp 터치 타깃, `ink` 600).

| 상태 | 점 | 문구 (코드 원문 그대로) |
|---|---|---|
| 연결 중 | `warning` | "실시간 연결 중…" |
| 재연결 대기 | `warning` | "연결 끊김 · N초 후 재연결" (+ canRetryNow면 "다시 연결") |
| 연결 불가 | `danger` | "연결할 수 없음 · 런타임 연결 설정을 확인하세요" |
| 승인 확인 중 | `warning` | "실시간 연결됨 · 승인 확인 중…" |
| 승인 목록 실패 | `danger` | "실시간 연결됨 · 승인 목록 확인 실패" |
| 대화 읽기 실패 | `danger` | "실시간 연결됨 · 대화를 불러오지 못했습니다" + "다시 연결" |
| 옛 서버(§6.13) | `danger` | "실시간 연결됨 · 서버 업데이트 필요" + "다시 연결" |
| 정상 | `success` 6dp (헤더 점) | — |

- 점은 절대 깜빡이지 않는다. 상태 줄은 등장/소멸만(150ms 크로스페이드), 스트립·배지·배경 없음.
- 문구·조건(`canRetryNow` 포함)은 v2 §9 #11과 100% 동일.

### 6.3 승인 카드 — `ApprovalCard()` (핵심)

```
┌──────────────────────────────────────────────┐  ← canvas, 1dp hairline #E8E8EC, r18, pad 13/16/12
│  ⛨ 승인 필요                      위험도 HIGH │  ← 좌: 12sp/600 inkSecondary + 13dp shield(inkSecondary)
│  메일 발송 요청                                │  ← 17sp/24 600 ink (approval.summary)
│  도구       send_email                         │  ← 2열 리스트(62dp | 1fr), 배경 없음, 패딩 3dp
│  to         test@example.com                   │     k: 12sp/500 inkSecondary · v: 13.5→14sp ink
│  subject    확인 요청                          │     도구 값만 mono 13sp
│  ────────────────────────────────────────────  │  ← 1dp hairlineSoft
│  04:41 남음 · 19:45 만료                       │  ← 13sp/600 tnum ink · 12sp inkTertiary
│  [     거절     ]   [        승인        ]     │  ← 46dp, r12, flex 1:1, gap 8
└──────────────────────────────────────────────┘
```

- **표면**: `canvas` + 1dp `hairline`, r18dp, 패딩 13×16×12. 그림자 없음. 색 면 없음.
- **헤더**: 왼쪽 `shield` 13dp(`inkSecondary`) + **"승인 필요"** 12sp 600 `inkSecondary` (tracking 0.2). 오른쪽 **"위험도"** 12sp `inkTertiary` + **`HIGH`** 12sp 700 `danger` (tracking 0.5). v2의 "위험도 HIGH" 칩과 같은 정보·같은 높이(16sp), 배경만 뺐다. 접근성 문구: `"승인 필요, 위험도 HIGH"`(risk.uppercase()).
  - `MEDIUM` → `warning`, `LOW` → `inkSecondary`.
- **요약**: `approval.summary`, 17sp/24 600, `ink`.
- **2열 리스트**: 배경 박스 없음. 첫 행 `도구` → `approval.toolName`(mono 13sp). 이후 `approval.arguments.forEach { (key, value) }` 한 행씩: 키 62dp 열(12sp 500 `inkSecondary`), 값 `ink` 14sp `overflow-wrap:anywhere` 줄바꿈. **인자는 전부 표시(누락 금지)**.
- **만료 행**: 구분선 `hairlineSoft` 아래 한 줄. `mm:ss 남음` 13sp 600 tabular("04:41 남음") · `·` `minor` · `HH:mm 만료` 12sp 400 tabular `inkTertiary`. 두 시간 넘게 남았으면 "11시간 58분 남음", 다음 날이면 "내일 07:38 만료". 기존 1초 틱(`now`)과 `expiresAt` 파싱으로 계산, 파싱 불가 → `RefreshRequired` 상태 줄로 대체(기존 `approvalAvailability` 로직 그대로).
- **상태 줄** (`when (availability)`, 만료 행 자리에 표시 — 문구·조건 100% 동일):
  - `Submitting` → "처리 중…" (`inkSecondary`)
  - `Expired` → "시간이 지나 하지 않았습니다. 다시 하려면 말해 주세요" (`danger`)
  - `RefreshRequired` → "대기 목록을 확인한 뒤 처리할 수 있습니다." (`warning`)
  - `Actionable` → 상태 줄 없음(만료 행만)
- **액션**: `Row(gap 8dp, margin-top 10dp)`, 둘 다 높이 46dp(터치 48dp), r12dp, `labelLarge` 14/600, `enabled = availability == Actionable`.
  - 왼쪽 **거절** — `surfaceSubtle` 배경 `#F5F5F7` + `ink` (다크: `#1E1E22` + `#F5F5F7`).
  - 오른쪽 **승인** — `cta` `#111113` + `onCta` 흰색 (다크: `#F5F5F7` + `#111113`).
  - 순서 "거절 → 승인" 유지(기본 거절 원칙). 결정 로직(`decide()`, `decidingIds`, 결과 문구) 무변경.

### 6.4 대화 피드 — `BubbleRow()`

- **사용자 말풍선**: 우측 정렬, `userBubble` `#F2F2F4`(다크 `#1E1E22`), `ink`, 15sp/22sp, 패딩 8×14dp, r18dp(꼬리 없음), 최대폭 84%, 위 여백 18dp.
  - 전송 문제 태그(말풍선 아래 4dp, 12sp 600): **"전송되지 않음"**(Rejected·NotSent, `danger`) / **"전송 미확인"**(Unconfirmed, `warning`). 문구 그대로.
- **AI 답변**: **말풍선 없음.** canvas 위 `bodyLarge` 16sp/25sp `ink`, 좌우 1dp, 위 여백 8dp. `SelectionContainer` 유지.
  - 마크다운(읽기 `AssistantReply.kt`, 그리기 `ReplyBody.kt`): 굵게 700, 제목 `titleMedium` 17sp/24sp 700, 코드 스팬 mono 14sp, 링크는 **`ink` + 1dp 밑줄**(v2의 그린 밑줄에서 변경 — 색이 아니라 밑줄로 표현; URL 없음 규칙 그대로).
  - 간격: 제목 위 18sp·아래 6sp, 문단 12sp, 목록 항목 6sp. 목록은 넘어간 줄을 글머리나 번호 뒤에 맞추고, 안쪽 목록은 적힌 빈칸만큼 들어간다.
  - 인용(`>`): 왼쪽 2dp `minor` 옆줄 + `inkSecondary` 글. 질문 인용 바로 아래에 오면 8dp 를 더 띄운다. 답이 오는 동안은 마지막 줄에서 닫히지 않은 `**` 를 감추고 그 뒤를 굵게 보인다. 다 나온 답에서 짝이 없는 `**` 는 가린 이름(`홍**님`)이나 경로이므로 적힌 그대로 둔다.
  - 형광펜 배경은 쓰지 않는다. 테마의 무채색 배경은 캔버스와 거의 구별되지 않고(1.3:1 이하), 눈에 띄는 색은 의미색을 배경으로 칠하지 않는 규칙(§3.3)에 어긋난다.
  - 표: 제목 줄은 `bodyMedium` 600 `inkSecondary`, 나머지 줄은 `bodyMedium` `ink`, 줄 사이 1dp 헤어라인, 세로줄·배경 없음. 금액 같은 낱말이 칸 안에서 끊기지 않게 하고, 그러면 화면에 다 들어가지 않는 표는 표만 가로로 민다. `---` 는 헤어라인. 화면 읽기 프로그램에는 한 줄씩 칸 이름을 붙여 읽히고("받는 분 김**, 도착 12월 29일"), 복사하면 칸 사이는 탭, 줄 사이는 줄바꿈이 된다.
  - 기기 알림에는 표를 `칸 · 칸` 글로 보인다.
  - `[오류]` 말풍선: 아이콘 + `danger` 텍스트의 인라인 안내, 문구는 기존 `"[오류] ${d.message}"` 유지.
- **인용 한 줄**(`ReplyQuote.kt`): 글 위에 2dp 세로줄(`minor`) + 그 글의 첫 줄, `bodySmall` `inkTertiary`, 넘치면 말줄임, 위아래 6dp 패딩. 답 위에 달 때는 위 여백이 14dp다. 누르면 그 글로 간다.
  - 답과 그 질문 사이에 다른 말이나 답이 끼면 답(오류와 멈춤도) 위에 질문을, 답장한 글 위에는 고른 글을 단다. 바로 이어진 답과, 여러 말에 한 번에 한 답에는 달지 않는다. 첫 글자를 기다리는 말풍선과, 가리키는 글이 지워졌거나 아직 불러오지 않은 글에도 달지 않는다.
- **답장**: 글을 꾹 누르면 뜨는 메뉴가 "복사 · 답장 · 모두 선택"이다. 사진과 파일은 꾹 누르면 바로 답장이다. 고르면 컴포저 위에 그 글의 첫 줄과 닫기 버튼("답장 취소")이 뜨고, 보내면 사라진다. 서버에 저장된 글에만 답장할 수 있다. 화면 읽기 프로그램에는 답장을 답 전체가 아니라 글, 인용, 표의 줄마다 동작으로 둔다. 보이는 순서대로 읽히게 하려는 것이다.
- **답을 준비하는 동안의 말풍선**(`LiveBubble.kt`): 글을 보내면 바로 답이 올 자리에 비서의 말풍선이 생긴다. 왼쪽 정렬, `surfaceSubtle`, r18dp, 패딩 8×14dp, `bodyMedium` `inkSecondary`. 태스크마다 하나다.
  - 한 줄 안에서만 바뀐다: 점 셋 + "답을 준비하고 있습니다" → 서버가 `tool.started` 로 보낸 글("웹 검색", "웹페이지 읽기 · example.com"). 글은 150ms 크로스페이드.
  - 질문한 지 10초가 넘으면 지난 시간("12초", "1분 5초")을 옆에 둔다. 한 일이 있으면 chevron 이 붙고, 누르면 지금까지 한 일을 아래에 펼친다. 성공했는지는 앱이 모르므로 체크 표시를 하지 않는다.
  - 첫 글자가 오면 같은 말풍선의 바탕과 여백이 200ms 동안 걷히며 답이 된다. 줄어드는 높이도 200ms 동안 줄인다. 다 쓴 답은 위의 "말풍선 없음" 그대로다.
  - 답을 쓰다가 도구를 쓰면 쓴 글 아래에 같은 줄을 바탕 없이 둔다.
  - **멈추기**: 줄의 오른쪽 끝에 `stop` 아이콘 단추(40dp)를 둔다. 글이 나오는 동안에는 그 글 아래에 아이콘과 "멈추기"를 둔다. 누르면 묻지 않고 바로 멈춘다. 멈출 때까지 "멈추고 있습니다."를 보이고 단추를 없앤다. 멈춘 뒤에는 서버가 그때까지의 글에 "멈췄습니다."와 이미 한 일을 붙여 보낸다. 멈추지 못하면 단추가 다시 나온다.

  | 상태 | 앞의 표시 | 문구 |
  |---|---|---|
  | 준비 중 | 움직이는 점 셋 | "답을 준비하고 있습니다" 또는 하는 일 |
  | 순서 대기(맡긴 일) | `clock` | "순서를 기다리고 있습니다." |
  | 승인 대기 | `shield` | "승인을 기다리고 있습니다." |
  | 연결 중·재연결 대기 | `warning` 점 | "서버에 연결하고 있습니다." |
  | 연결 불가 | `danger` 점 | "연결이 끊겨 진행 상황을 볼 수 없습니다." |
  | 멈춤(거절·만료) | `stop` | "하지 않고 멈췄습니다." — 그 자리에 남는다 |
  | 실패 | 위의 `[오류]` 안내로 바뀐다 | `"[오류] ${message}"` |

  - 답 없이 `completed` 로 끝난 태스크(하던 답에 합쳐진 말)의 말풍선은 없앤다. `chat.merged` 가 오면 받던 글까지 바로 없애고, 놓쳤으면 다시 읽은 글의 `answered_by_task_id` 를 보고 없앤다.
  - **맡긴 일**(`kind = background`): 같은 말풍선을 맡긴 때의 자리에 하나씩 둔다. 제목(`ink`)과 지금 하는 일을 "청소기 비교 · 웹 검색"처럼 한 줄에 적고, 지난 시간과 chevron 을 붙인다. 대화를 이어 가도 그 자리에 있고, 끝나면 없어지며 결과는 맨 뒤에 새 글로 온다. 몇 분 한 일을 실수로 버리지 않게, 멈추기 단추는 펼친 뒤에만 보인다.
  - 다시 연결되거나 앱을 새로 열면 기다리던 태스크와 답이 없는 최근 질문(5개까지)의 태스크를 `GET /api/v1/tasks/{id}` 로 확인해, 놓친 끝을 맞춘다. 맡긴 일은 `GET /api/v1/tasks?unfinished=true` 로 다시 보이고, 그때까지 한 일(`steps`)도 함께 읽는다. 읽지 못하면 3초 뒤에 두 번까지 다시 묻는다.
  - 승인 카드가 있거나 휴대폰에서 애니메이션을 껐으면 한 번에 바뀌고, 하는 일은 한 줄로만 적어 넘치면 줄인다. 그래서 카드와 버튼이 움직이지 않는다.
  - TalkBack: 점은 읽지 않는다. 도구가 바뀔 때는 알리지 않고 말풍선을 짚으면 "지금 웹 검색"처럼 읽는다. 지난 시간은 1분이 넘은 뒤 분 단위로만 읽는다. 승인 대기·끊김·멈춤은 polite 로 알린다.
- **대화에 붙은 사진**(`Attachments.kt`): r12dp, 1dp `hairline`, 바탕 `surfaceSubtle`. 비서가 보낸 한 장은 답 너비에 원래 비율로 보이고 자르지 않는다. 높이는 화면의 반까지다. 여러 장과 사용자가 보낸 사진은 132dp 정사각형으로 자른다.
  - 자리는 그림이 오기 전에 서버가 준 `width`·`height` 로 잡아 아래의 글이 밀리지 않는다. 크기를 모르면 4:3 자리에 그림 전체를 넣는다.
  - 받지 못하면 그 자리에 "사진을 받지 못했습니다. 눌러서 다시 받기"를 둔다.
- **사진 크게 보기**(`PictureScreen.kt`): 사진을 누르면 채팅을 모두 덮는다. 위에 닫기, 사진첩에 저장(`download`), 다른 앱으로 보내기(`share`) 아이콘 셋만 두고, 결과는 그 줄에 글로 알린다. 두 손가락이나 두 번 눌러 키운다.
  - 저장은 받은 파일 그대로 사진첩의 "오픈 피클" 앨범에 넣는다. 권한이 필요 없는 안드로이드 10 부터만 단추를 보인다.
- **대화에 붙은 영상**(`Attachments.kt`): 파일 칸 위에 16:9 자리를 두고 첫 장면과 재생 표시(48dp 원, 검정 60%, 흰 `play`)를 넣는다. 누르면 폰의 영상 앱으로 열고, 칸의 오른쪽에 사진첩에 저장(`download`)과 다른 앱으로 보내기(`share`)를 둔다. 저장한 것은 동영상(Movies) 폴더의 "오픈 피클" 앨범에 들어간다.
  - 자리는 받기 전부터 잡는다. 서버가 영상의 비율을 주지 않으므로 세로 영상도 이 자리 안에 자르지 않고 넣는다. 첫 장면을 뽑지 못하면 자리를 없애고 파일 칸만 남긴다.
  - 첫 장면은 영상을 모두 받아 폰에서 뽑는다. 크기가 5~50MB 라, 화면에 0.5초 넘게 머문 영상만 받는다.
- **안내 줄**(`notice`): 파일·마이크·승인 기록처럼 답의 진행이 아닌 안내만 컴포저 위에 둔다. 12sp 400 `inkTertiary`, 좌 22dp, 위 4dp·아래 6dp.

### 6.5 전송 복구 안내 카드 — `failedDraft != null`

v2의 회색 채움 카드 → v3는 **1dp 헤어라인 카드**(canvas, r18, 패딩 12×14, 좌우 16dp 마진, 컴포저 캡슐 바로 위 8dp). **#37에서 입력 잠금을 해제했다** — 실패한 초안은 이 안내 행에서만 처리하고 컴포저는 계속 쓸 수 있다.
- 리딩 아이콘(Rejected·NotSent `danger` / Unconfirmed `warning`) + `bodyMedium` 14sp `ink`:
  - Rejected(거절): "서버가 요청을 거절했습니다. 연결 또는 내용을 확인한 뒤 다시 보낼 수 있습니다."
  - NotSent(채팅을 열지 못해 보내기 전에 멈춤): "채팅을 열지 못해 보내지 않았습니다. 연결을 확인한 뒤 다시 보낼 수 있습니다."
  - Unconfirmed(미확인): "전송 결과를 확인하지 못했습니다. 이미 접수됐을 수 있습니다. 다시 보내면 중복 접수될 수 있습니다."
- 액션(텍스트 버튼, 48dp 타깃): **"삭제"**(→ `failedDraft = null`; 말풍선의 "전송되지 않음/전송 미확인" 표시는 기록으로 남는다) · **"재시도"**(사용자가 누를 때만 같은 문장을 같은 `client_message_id` 로 다시 전송. 전송 중에는 비활성). **자동 재전송 없음.**

### 6.6 떠 있는 컴포저 — 하단 구분선 없음

```
╭──────────────────────────────────────────────╮  ← 캡슐 52dp, r28, canvas, 1dp hairline, 미세 그림자
│  오늘 일정 알려줘                      ( ↑ )  │  ← 15sp ink · 36dp 원형 cta + onCta
╰──────────────────────────────────────────────╯
```
- 래퍼: 좌우 16dp, 아래 4dp, 배경 = canvas(구분선·바 없음). 시스템 제스처 인셋은 `navigationBarsPadding()`.
- 캡슐: 높이 52dp, r28dp, `canvas`, 1dp `hairline`, 그림자 `0 1 2 4% + 0 6 18 7%`(다크 `0 6 18 black 45%`). 좌 20dp, 우 8dp.
- 입력: 15sp/22 `ink`, 플레이스홀더 **"오픈 피클에게 메시지"** (`inkTertiary`), 최대 4줄(늘어나면 캡슐이 아니라 r24로 완화).
- 전송 버튼: **36dp 원형**, 활성 = `cta` 채움 + `onCta` arrow_up(18dp); 비활성 = `surfaceSubtle`/`sendOff`(`#2A2A2F` 다크) + `inkTertiary`. `enabled = input.isNotBlank() && !sending`(#37 — `failedDraft != null` 잠금 제거), `contentDescription` = "전송" / "전송 중". 각 전송에는 UUID `client_message_id` 가 붙는다.

### 6.7 시트 공통 셸 — `ModalBottomSheet`

- `sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)`.
- 표면 `canvas`(라이트 #FFFFFF / 다크 #161618 — 다크는 `sheetContainerColor` 지정), 상단 r26dp, 상단 그림자 `0 −10 32 14%`, 패딩 8dp 상단 / 22dp 좌우.
- 핸들: 36×4dp, r4, `#D6D6DB`(다크 `#3A3A40`), 아래 10dp.
- 제목 `titleLarge` 20/28 600 `ink`. 설명 13sp/19 `inkSecondary`, 위 4dp.
- 필드: 라벨 12sp/500 `inkSecondary`(위 5dp) → 박스 44dp, r12, `1dp hairline`(`#E8E8EC`, 다크 `#26262A`), 좌우 13dp, 14.5→14sp `ink`. 포커스 시 1dp `ink`로만(굵어지지 않음). 힌트 12sp/16 `inkTertiary`, 위 6dp. `isError`는 보더·힌트를 `danger`로(기존 조건 그대로).
- 하단 액션 바: `Row(gap 8dp, margin-top 14dp)` — 왼쪽 보조 버튼(`surfaceSubtle` + `ink`), 오른쪽 주 버튼(`cta` + `onCta`). 높이 46dp, r12dp. 보조 : 주 = 1 : 1.45(또는 전체 폭 보조).
- 바깥 탭·Back 닫힘. 저장/볼트 전송 중에는 `dismissOnBackPress=false, dismissOnClickOutside=false`. 알림을 눌렀을 때 닫지 않을 시트는 `unsaved` 로 알린다(§6.12).
- 지우기처럼 되돌릴 수 없는 일의 확인(`SheetConfirm`)은 하단 액션 바 자리에서 묻는다: 질문 `bodyMedium` + "그만두기" / "지우기". 본문이 길어도 스크롤하지 않고 보인다. Back 은 시트를 닫지 않고 묻기만 그만둔다. 두 버튼 줄은 자리가 같으므로, 묻기 시작하거나 끝나 버튼이 바뀐 뒤 0.6초 동안은 그 줄의 터치를 무시한다.
- 명시 표면색: 라이트 시트 = `#FFFFFF`(= canvas), 다크 시트 = `#161618`.

### 6.8 서버 연결 시트 — `ConnectionSettingsDialog.kt`

```
핸들
서버 연결                                       20/28 600
런타임 주소와 토큰은 이 기기에 저장됩니다.          13/19 inkSecondary
서버 주소                                       12/500 inkSecondary
[ https://openpickle.tailXXXX.ts.net ]         44dp, 1dp hairline, r12
https:// 주소를 입력하세요. http:// 는 Tailscale(*.ts.net)에서만 됩니다.   12 inkTertiary (2줄)
토큰
[ ••••••••••••••••                       (눈) ]
서버의 OPEN_PICKLE_API_TOKEN 값
──────────────────────────────────────────────  ← hairline
(시계) 저장된 서버의 스케줄                    ›    48dp 플레인 행
──────────────────────────────────────────────
(자물쇠) 볼트                                  ›    48dp 플레인 행
──────────────────────────────────────────────
[   취소   ]   [         저장         ]
```
- 문구·플레이스홀더·조건·`onSave` 100% 그대로: "서버 주소" / `https://example.ts.net` / "https:// 주소를 입력하세요. http:// 는 Tailscale(*.ts.net)에서만 됩니다." / "토큰" / "서버의 OPEN_PICKLE_API_TOKEN 값" / `PasswordVisualTransformation()` + 표시/숨김 토글(선택).
- 보조 행 2개는 v2의 회색 채움 박스 → **헤어라인 구분선의 플레인 행**(48dp, 아이콘 17dp `inkSecondary`, 텍스트 14sp `ink`, chevron 16dp `minor`). `onOpenSchedules != null` / `onOpenVault != null`일 때만.
- `저장` `enabled = normalizedUrl != null && isValidToken(trimmedToken)`(기존 그대로).
- 설명 문구 "런타임 주소와 토큰은 이 기기에 저장됩니다."(SharedPreferences `connection` — 사실 확인).

### 6.9 볼트 보안 입력 시트 — `VaultInputDialog.kt`

```
핸들
(자물쇠 12) FLAG_SECURE · 복사/캡처 차단        12 inkTertiary — 배지 아님, 캡션 1줄
볼트 보안 입력                                  20/28 600
openpickle.tailXXXX.ts.net 서버의 볼트에만 저장합니다. 이름은 비밀값 없이 입력하세요.
유형     [ 웹 로그인                        ▾ ]
이름     [ 예: cgv-main (inkTertiary)         ]
허용 호스트 (쉼표로 구분)
         [ cgv.co.kr                          ]
로그인 ID [ ••••••••                          ]
비밀번호   [ ••••••••••••                     ]
[   닫기   ]   [      볼트에 저장      ]
```
- **보안 계약 그대로**: `ModalBottomSheet(properties = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn, dismissOnBackPress = !saving, dismissOnClickOutside = !saving))` — `FLAG_SECURE`. Compose BOM이 `properties`를 지원하지 않으면 **볼트만 기존 `AlertDialog` + `SecureOn` 유지**(보안 > 모양).
- `LocalTextToolbar` → `noVaultTextToolbar`(복사/붙여넣기/잘라내기 비활성), Ctrl/Cmd+C·X `onPreviewKeyEvent` 차단, 모든 필드 `PasswordVisualTransformation()`, `remember`만 사용(`rememberSaveable` 금지), `VaultItemInput.toString()` redacted 유지.
- 유형: `ExposedDropdownMenuBox`(r12 필드, chevron_down 16dp). 라벨 `VaultItemKind.label` 그대로: **웹 로그인 / 카드 / 주소 / 비밀 키**. 변경 시 `fields = emptyMap()` 그대로.
- 필드 동적 구성 그대로: `kind.fields.forEach { VaultField(label, required) }` — 라벨 `field.label + if (required) "" else " (선택)"` 그대로. 길이 제한 `label.take(100)` / `hosts.take(5_100)` / 값 `take(8_000)` 그대로.
- **상태 안내(인라인 스트립)** — v3 표현: 배경 `surfaceSubtle` `#F6F6F7`, r12dp, 패딩 9×12dp, 12sp/17. 문구 그대로:
  - `Saved` → "볼트에 저장했습니다." (`ink`)
  - `SignInRequired` → "서버 연결 인증을 확인하세요." (`danger`)
  - `Invalid` → "필수 항목과 허용 호스트를 확인하고 값 다시 입력하세요." (`danger`)
  - `Unavailable` → "이 서버에서 볼트를 사용할 수 없습니다." (`danger`)
  - `Unconfirmed` → "저장 결과를 확인하지 못했습니다. 중복 저장을 피하려면 다시 입력하기 전에 서버 볼트 목록을 확인하세요." (`warning`)
  - `host == null` → "서버를 HTTPS로 설정해야 저장할 수 있습니다." (`danger`, 필드 비활성)
- `blocked = saving || result == Unconfirmed || result == Saved || host == null` 그대로 — 차단 시 필드·버튼 비활성. 버튼 라벨 "저장 중…" / "볼트에 저장", "닫기".
- 시트 높이는 내용만큼(최대 화면 높이), 본문 `verticalScroll`, 하단 액션 바 고정.

### 6.9.1 볼트 목록 시트 — `VaultSheet.kt`

```
핸들
볼트                                     (↻)     20/28 600
서버에 암호화해 저장한 항목 · 값은 다시 볼 수 없습니다   12 inkTertiary
──────────────────────────────────────────────
cgv-main                              지우기    16/24 600 · 오른쪽은 글자 버튼
유형        웹 로그인
허용 호스트  cgv.co.kr, m.cgv.co.kr
만든 날      12월 20일 (일) 09:00
──────────────────────────────────────────────
[     추가     ]   [          닫기          ]
```
- 서버 연결 시트의 "볼트" 행을 누르면 열린다. "추가"는 §6.9 입력 시트를 열고, 입력 시트를 닫으면 목록을 다시 읽는다.
- 이 시트도 `SecureFlagPolicy.SecureOn`. 서버는 값을 돌려주지 않고, 앱은 이름·유형·허용 호스트·만든 날만 읽는다.
- 지우기는 §6.7 확인을 받은 뒤 한 번만 보낸다. 이름이 같은 항목이 둘일 수 있어 질문 아래에 허용 호스트(3줄까지)와 만든 날을 함께 보인다. 답을 받지 못하면 "지워졌는지 확인하지 못했습니다. 목록에 남아 있으면 다시 지워 주세요."라고 하고 목록을 다시 읽는다. 스스로 다시 지우지 않는다.
- 상태: 볼트가 꺼짐 "이 서버에서 볼트를 사용할 수 없습니다."("추가" 비활성) / 인증 실패 / HTTPS 아님 / 읽기 실패 / 빈 목록 "저장한 항목이 없습니다."를 나눠 보인다.

- "고치기"는 §6.9 입력 시트를 "저장한 값 고치기"로 연다. 이름과 허용 호스트는 글로만 보이고, 적은 값만 바뀐다. 앱이 모르는 유형에는 없다. 고치기는 다시 보내도 같은 값이라 결과를 모르면 다시 적어 저장하게 한다.
- 로그인 카드로 저장한 항목은 "저장한 곳"에 그때의 호스트를 보인다.

### 6.9.2 로그인 카드 — `LoginCards.kt`

```
(자물쇠 13) 로그인 필요                 9:43 남음    입력창 위의 카드
naver.com                                       16/600 고정폭
지금 열린 주소 nid.naver.com                      12 고정폭 · 사이트와 다를 때만
[ 경고 스트립 ]                                   danger · 있을 때만
[   그만두기   ]   [     로그인 적기     ]
```
- 비서가 로그인 화면에서 멈추면 뜬다. 여럿이면 먼저 온 것부터 하나씩 보인다. "로그인 적기"나 알림을 누르면 시트가 열린다.
- 시트: "FLAG_SECURE" 캡션 · 제목 "로그인 저장"(고칠 때 "저장한 로그인 고치기") · 사이트와 주소와 경고 · "아이디 또는 이메일" · "비밀번호" · "'저장하고 로그인'을 누르면 저장한 뒤 바로 …" · 글자 버튼 "저장만 하기", "저장하지 않고 직접 로그인" · 하단 [닫기][저장하고 로그인].
- 사이트는 서버가 보낸 그대로 고정폭 글꼴로 적는다. rn 과 m, l 과 1 이 달라 보이게 하려는 것이다. 앱에서 고칠 수 없다.
- 열린 화면에 "Google로 계속하기" 버튼이 있거나 사이트가 비어 있으면, 막힌다는 것과 다른 길을 서버가 보낸 글(`note`)로 카드와 시트에 적는다(12 inkSecondary).
- 이야기하던 사이트 없이 "볼트 열어"라고 하면 뜨는 카드는 제목이 "로그인 저장"이고 사이트 자리에 "어느 사이트의 로그인인지도 적어 주세요"를 보인다. 시트 맨 위에 "사이트 주소" 칸이 있고, 저장만 할 수 있으며 "저장하지 않고 직접 로그인"은 없다. 서버가 받지 않으면 서버의 까닭을 그대로 보인다.
- 바로 로그인할 수 없으면 하단은 [닫기][저장만 하기]이고 "저장만 합니다. 칸에 넣기 전에 승인 카드로 다시 묻습니다."라고 적는다.
- 보안은 §8 #1~4 그대로다. 두 칸 모두 가리고, 스스로 다시 보내지 않는다. 서버가 한 번만 저장하므로 결과를 모르면 다시 누르게 한다.
- 시트를 닫아도 카드는 남는다. "저장하지 않고 직접 로그인"을 누르면 넘겨받은 화면이 바로 열린다.

### 6.10 스케줄 시트 — `ScheduleListDialog.kt`, `ScheduleEditor.kt`

```
핸들
스케줄                                   (↻)     20/28 600 · 새로고침 40dp 아이콘 버튼(20dp, inkSecondary)
서버에 등록된 스케줄 · 누르면 고칠 수 있습니다   12 inkTertiary
──────────────────────────────────────────────
아침 브리핑                             끄기   16/24 600 · 오른쪽은 켜기/끄기 글자 버튼
평일 09:00 · ● 켜짐                            12 inkSecondary · success 5dp 점
조건: 비가 온다 (지금 아님 · 맞으면 멈춤)      12 inkSecondary
다음 실행   내일 09:00                         13 tnum ink
최근 실행   완료 · 오늘 09:01                  13 inkSecondary
오늘 서울은 맑고 최고 8도입니다.               12 inkSecondary, 결과 첫 줄
──────────────────────────────────────────────
[     추가     ]   [          닫기          ]
```
- 목록: 제목(`titleSmall`, maxLines 2) → 언제 실행되는지 · 점 + 켜짐/꺼짐 → 조건 → `다음 실행`(켜짐일 때만, 모르면 "확인할 수 없음") → `최근 실행` 상태와 시각 → 완료했을 때 결과 첫 줄. 라벨 열 64dp, 12sp `inkTertiary`.
  - 언제: "12월 31일 (목) 09:00 한 번" / "매일 09:00" / "평일 09:00" / "매주 월·수 09:00" / "매월 말일 09:00" / "1시간 30분마다" / 모르는 종류는 "유형 미확인". 기기와 시간대가 다르면 시간대를 붙인다.
  - 상태: `running` "실행 중"(`ink` 600) / `completed` "완료"(`inkSecondary`) / `failed` "실패"(`danger` 600) / `null` "아직 없음"(`inkTertiary`) / 그 외 "상태 미확인". 실행 중인 것이 있으면 5초마다 다시 읽는다.
  - 켜짐 = `success` 5dp 점 + `inkSecondary` "켜짐"; 꺼짐 = `minor` 5dp 점 + `inkTertiary` "꺼짐" — **색만으로 전달하지 않는다**.
- 만들기·고치기: 이름, 무엇을 할지, 언제(한 번·매일·매주·매월·간격), 조건, "조건이 맞으면 끄기", "지난 실행과 같으면 알리지 않기". 고칠 때는 "켜 두기", "지금 한 번 실행", "이 스케줄 지우기"(§6.7 확인을 받음)가 더 있다.
  - 고르는 칸은 48dp, r12. 고른 것은 `ink` 테두리와 굵은 글씨로 보인다. 요일은 여러 개를 고르고 "평일만"으로 한 번에 고른다. 날짜와 시각은 시스템 선택기로 고른다.
  - 고칠 때는 바꾼 값만 보낸다. 보내는 동안 버튼과 입력을 막고, 실패하면 입력을 그대로 두고 이유를 보인다. 고친 내용이 있으면 바깥을 눌러도 닫히지 않는다.
  - 만들기의 답을 받지 못하면 다시 보내지 않고 목록에서 만들어졌는지 확인한다. 사용자가 다시 저장해도 목록부터 보고, 이미 만들어졌으면 또 만들지 않고 그 스케줄을 지금 입력대로 고친다.
  - 서버는 지난 시각의 "한 번" 스케줄을 켜면 바로 실행한다. 그래서 새 시각을 고르기 전에는 켜지 않는다.
- 상태별 UI (`ScheduleListState`):
  - 로딩: **스켈레톤 행 3개** — 제목 60% / 메타 40% 폭의 r10 블록 12dp 높이, `#F2F2F4`(다크 `#1E1E22`), 접근성 라벨 "스케줄을 확인하는 중…". 모션 줄이기 시 정적.
  - `Unsupported` "이 서버에서 스케줄 목록을 제공하지 않습니다."
  - `SignInRequired` "목록을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요."
  - `InsecureConnection` "스케줄 목록을 보려면 HTTPS 서버 연결이 필요합니다."
  - `Unavailable` "스케줄 목록을 확인하지 못했습니다. 다시 확인할 수 있습니다." + "새로고침"
  - 빈 목록: 아이콘 + "등록된 스케줄이 없습니다."
- 행 구분: 1dp `hairline`(마지막 행 제외), 행 패딩 13/14dp.

### 6.11 공통 안내 스트립 (Notice)

볼트 저장 결과 등 인라인 안내: `surfaceSubtle` 배경, r12dp, 패딩 9×12dp, 12sp/17, `ink`/`danger`/`warning` 텍스트(아이콘 선택: check / alert-circle 14dp). **배지 칩(컬러 배경)은 v3에서 쓰지 않는다.**

### 6.12 채팅은 하나 — `ChatScreen.kt`

- 대화를 나누거나 고르지 않는다. 새 대화, 대화 목록, 사이드 채팅이 없다. 예약 실행과 뒤에서 끝난 일의 결과도 이 채팅에 비서의 글로 온다. 앞에 사용자의 글이 없을 수 있다.
- 날짜가 바뀌는 곳에 가운데 정렬 날짜 줄: `labelMedium` 12sp `inkTertiary`, 위 18dp, "12월 27일 일요일". 올해가 아니면 "2025년 12월 31일 수요일". 이 기기의 시간대를 따른다.
- 알림을 누르면 채팅이 열리고 알림과 `task_id` 가 같은 답으로 간다. 승인 카드가 있어도 카드가 아니라 답으로 가고, 옮기는 동안 글이나 진행이 바뀌어도 그대로 답으로 간다. 최근 글에 없으면 앞의 글을 4번까지 더 불러와 찾고, 그래도 없으면 보던 자리에 둔다.
- 예약 알림과 답변은 종류끼리 묶고, 묶음을 누르면 가장 최근 답으로 간다. 승인, 직접 확인, 로그인 카드는 묶지 않는다. 채팅만 열려도 카드로 보인다.
- 승인 알림을 누르면 그 승인의 카드로 간다. 앱이 뒤에 있는 동안 온 카드는 앱을 열 때 한꺼번에 보고, 알림을 누르지 않고 열었으면 첫 카드로 간다.
- 답, 승인, 직접 확인, 로그인 알림을 누르면 열려 있던 설정·목록 시트, 첨부 시트, 지난 글 찾기(날짜 고르기 포함), 크게 보던 사진을 닫는다. 찾던 말은 남아 있으므로 쓰던 글로 보지 않는다. 저장하는 중이거나 쓰던 글이 있는 시트와 넘겨받은 화면은 닫지 않는다. 채팅은 그 아래에서 답으로 가 있어, 닫으면 바로 보인다.

### 6.13 기록 읽기

- 채팅의 id 는 `GET /api/v1/conversations/main` 의 응답을 쓴다. 이 기기에는 대화 id 도 제목도 저장하지 않으며, 예전 앱이 저장한 값(`chat_session`)은 앱을 열 때 지운다.
- `main` 이 404 나 405 면 옛 서버다. 상태 줄(§6.2)과 빈 화면에 "지금 서버에서는 채팅을 열 수 없습니다. 서버를 업데이트한 뒤 다시 연결해 주세요."를 보인다.
- 첫 연결·재연결(`session.ready`)과 앱으로 돌아올 때 `GET /api/v1/conversations/{id}/messages?limit=50` 으로 최근 글을 다시 읽어 합친다(`mergeServerHistory`). `tool`/`system` 기록은 그리지 않는다.
- 위로 올려 맨 위에 가까워지면 `next_cursor` 로 앞의 50개를 이어 읽는다. 읽던 글은 제자리에 있다(`rowToHold`). 실패하면 "앞의 대화를 불러오지 못했습니다." + "다시 불러오기".
- 못 본 사이 50개보다 많이 쌓였으면 사이를 빈 채로 두지 않고, 최근 글부터 앞으로 다시 이어 읽는다(`hasGap`).
- 병합 규칙: 같은 id 는 서버 문장이 정본, 서버 id 를 모르는 낙관적 사용자 말풍선(`u-N`)은 같은 역할·문장의 서버 메시지 한 건과 한 번만 짝지어 중복을 막는다. 보내기 전부터 있던 같은 글과는 짝짓지 않는다. 저장된 글은 서버 시각 순서, 아직 저장되지 않은 글(쓰는 중인 답·보내지 못한 초안)은 맨 뒤다.
- `chat.delta` / `chat.completed` / `chat.merged` / `tool.started` / `task.updated` 는 `conversation_id` 가 이 채팅과 같을 때만 반영한다. 뒤에서 도는 일의 `error` 도 섞지 않는다. 승인 요청은 어느 대화에서 와도 보인다.
- 답이 나오는 중에 다른 글이 오거나 다음 글을 보내면 쓰는 중인 답 앞에 넣는다. 서버에 저장되는 순서와 같아 다시 읽어도 순서가 바뀌지 않는다.
- 알림을 눌러 답을 찾을 때는 못 본 글부터 맞춘 뒤 찾는다. 그 순간 서버에 닿지 못하면 다시 연결됐을 때 찾는다.
- 찾은 옛 글로 갈 때 아직 불러오지 않은 자리면 `from_message_id`(날짜로 가면 `since`)로 그 글부터 50개를 읽어 최근 글 앞에 둔다(`openPast`). 최근 글은 버리지 않으므로 옛 글을 읽는 동안에도 새 답과 승인 카드는 맨 아래에 온다.
- 옛 글과 최근 글 사이에 아직 읽지 않은 곳은 그 자리에 한 줄("사이의 대화를 불러오는 중…")로 있다(`SkippedHistory`). 다가간 쪽부터 50개씩 채우고, 다 채우면 줄이 없어진다. 실패하면 "사이의 대화를 불러오지 못했습니다." + "다시 불러오기". 다른 옛 글을 찾아가면 앞서 열어 둔 옛 글은 버린다.
- 승인 목록을 읽는 사이 승인 이벤트가 오면 늦은 목록으로 덮지 않고 다시 읽는다.

### 6.14 빈 채팅 · 긴 타임라인 (UJ-010, UJ-066)

- 기록을 다 읽었는데 메시지와 승인 카드가 없을 때만 중앙 `bodyMedium` 안내: "메시지를 입력해 대화를 시작하세요." 불러오는 중에는 이 안내 대신 "지난 대화를 불러오는 중…"을 표시한다. 최근 50개가 모두 툴 기록이면 빈 채팅으로 보지 않고 앞의 글을 이어 읽는다.
- 답이 나오는 중이나 승인 카드가 있을 때 보낸 글은 그 위에 놓인다. 아래가 화면보다 길면 맨 아래 대신 보낸 글로 간다. 보낸 글의 답이 나오기 시작하면 다시 맨 아래를 따라간다. 승인 카드가 남아 있으면 보낸 글로 한 번만 가고, 그 뒤에는 카드와 버튼을 제자리에 둔다.
- 타임라인은 안정적인 ID와 콘텐츠 유형을 쓰는 `LazyColumn`으로 표시한다. 순서는 앞의 글을 불러오는 줄, 날짜 줄과 글, 승인 카드다.
- 마지막 메시지를 읽는 중에는 스트리밍과 키보드 크기 변화에 맞춰 맨 아래를 따라간다. 위로 스크롤하거나 플링하는 동안에는 화면을 끌어내리지 않는다.
- 승인 카드는 최근 글 아래에 있다. 새로 오면 카드의 위 끝으로 가고, 이미 카드를 보고 있으면 움직이지 않는다. 카드가 보이는 동안 위에 글이 더 와도 카드와 버튼은 제자리에 있다. 키보드나 안내 줄이 올라와 버튼이 가려지면 가려진 만큼만 올린다. 승인이 남아 있으면 다른 답이 끝나도 안내 줄을 지우지 않는다. 처리가 끝나면 읽던 자리로 돌아간다.

### 6.15 Google 연결 시트 — `GoogleSheet.kt`

- 서버 연결 시트의 "Google 연결" 행에서 연다. 계정, 연결한 날, 빠진 권한(`warning` 텍스트)을 보인다. 서버에 설정이 없으면 그렇게 알리고 연결 버튼을 보이지 않는다.
- "연결하기"는 서버에서 주소를 받아 바로 브라우저로 연다. 주소는 10분 안에 한 번만 쓸 수 있어 저장하거나 화면과 로그에 남기지 않고, HTTPS 가 아니면 열지 않는다.
- 앱으로 돌아오면 상태를 다시 읽는다. 연결됐다는 말은 서버의 상태로만 한다.
- 해제는 확인을 받는다. 서버의 연결만 지우고 Google 쪽 권한을 취소하지 못했으면 그대로 알린다.

### 6.16 지난 글 찾기 — `FindScreen.kt`

- 앱바의 돋보기로 연다. 채팅을 모두 덮는 한 화면에 글로 찾기, 날짜로 가기, 사진·영상과 파일 모아 보기를 둔다. 무엇을 누르든 채팅의 그 자리로 간다.
- 맨 위: 닫기 아이콘 + 찾을 말 칸(48dp, r12, `surfaceSubtle`, 앞에 `search` 17dp, 글이 있으면 뒤에 지우기). 처음 열면 키보드가 올라오고, 앞서 찾던 말이 남아 있으면 결과를 가리지 않게 올리지 않는다.
- **말을 적으면** 0.3초 뒤 맞는 글이 새것부터 나온다. 한 줄에 쓴 사람("나" / "오픈 피클")과 때, 맞은 부분 둘레의 글을 세 줄까지 보인다. 맞은 부분은 색이 아니라 `ink` 600 으로, 나머지는 `inkSecondary` 로 적는다. 없으면 "맞는 글이 없습니다."
- **말을 적지 않았으면** "날짜로 가기" 행(48dp)과 "사진·영상" / "파일" 고르기, 그 아래에 달마다 묶은 목록이 있다. 사진·영상은 세 칸짜리 정사각형, 파일은 이름과 종류·크기·때를 적은 행이다. 영상은 첫 장면을 보려고 받지 않고 재생 표시만 둔다.
- 날짜로 가면 그날의 첫 글로, 그날 글이 없으면 그 뒤의 첫 글로 간다. 그 뒤로도 없으면 "그날부터 지금까지 나눈 글이 없습니다."
- 찾아간 글은 화면 맨 위에 놓이고 바탕을 2초 동안 `hairline` 으로 칠했다가 0.4초에 걸쳐 없앤다. 날짜로 갔으면 날짜 줄이 맨 위다. 찾던 말은 남아 있어 다시 열면 다른 결과를 이어 볼 수 있다.
- 이 화면은 승인, 직접 확인, 로그인 카드를 가리므로, 기다리는 카드가 있으면 찾을 말 칸 아래에 "승인을 기다리는 일이 있습니다" / "직접 확인을 기다리는 일이 있습니다" / "로그인을 기다리는 일이 있습니다" 행을 두고 누르면 채팅의 그 카드로 간다. 누른 글의 자리를 불러오는 사이 새로 오면 옛 글로 옮기지 않고 화면만 닫아 그 카드를 보인다.
- 날짜는 시스템 선택기로 고르고 오늘까지만 고를 수 있다. 스케줄의 날짜·시각과 같은 모양이다(`themes.xml`): `card` 바탕, r18, 머리에 색을 칠하지 않고, 고른 날은 `ink` 원, 단추는 대문자로 바꾸지 않는다. 글자는 폰의 언어를 따른다.
- 찾기가 없던 서버면 "지금 서버에서는 지난 글을 찾을 수 없습니다. 서버를 업데이트해 주세요."만 보인다.

---

## 7. 모션

- **원칙**: 상태 변화만 알린다. 장식 모션 없음.
- **시트**: M3 `ModalBottomSheet` 기본 슬라이드 + 스크림 페이드.
- **유일한 "저작된 순간"**: 승인 카드 등장 — `chat` 승인 이벤트 수신 시 페이드 스루 + 4dp 상승(250ms, emphasized decelerate). (v2의 "승인 대기 스트립 펼침" 모션은 스트립 삭제로 없어짐.)
- **답을 준비하는 점**: 비서의 말풍선 안에서 점 셋이 1.3초에 한 번 5dp 를 차례로 오르내린다. 밝기는 그대로라 깜빡이지 않는다. 일이 돌고 있을 때만 움직이고, 승인 대기·끊김·멈춤에는 움직이지 않는다.
- **상태 전환**: 버튼 활성/비활성, 포커스, 칩→텍스트 색 = 150–200ms 크로스페이드.
- **금지**: bounce/elastic, 페이지 로드 시퀀스, 깜빡이는 점, 숫자 카운트업.
- **모션 줄이기**: `ANIMATOR_DURATION_SCALE == 0` 또는 `LocalMotionDurationScale` → 모든 전환 즉시 컷. 스켈레톤과 답을 준비하는 점은 정적.
- **스낵바**: 승인 결정 결과를 시트 닫힘과 함께 놓칠 수 있을 때만, 4초.

---

## 8. 보안 · 정직성 계약 (변경 금지 · 100% 보존)

이 섹션의 항목은 리디자인이 **절대 바꾸지 않는** 동작·문구다. 구현 PR 리뷰 체크리스트로 쓴다. (v2 §9와 동일 — 위치·표현만 v3.)

| # | 계약 | 코드 근거 (main `2fb228e`) | v3 UI에서의 위치·보존 방식 |
|---|---|---|---|
| 1 | 볼트 시트는 **FLAG_SECURE**(캡처·최근 앱 차단) | `VaultInputDialog.kt`, `VaultSheet.kt` `DialogProperties(securePolicy = SecureFlagPolicy.SecureOn)` | `ModalBottomSheet(properties = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn))`. 미지원 BOM이면 볼트만 기존 AlertDialog 유지. 상단 캡션 "FLAG_SECURE · 복사/캡처 차단" |
| 2 | 볼트 입력에서 **복사/붙여넣기/잘라내기 차단** | `noVaultTextToolbar`, `noClipboardWrites`(Ctrl/Cmd+C·X) | 그대로. `LocalTextToolbar` 제공, 키 이벤트 차단. 새 시트에서도 동일 Modifier |
| 3 | 볼트 비밀값은 **`rememberSaveable` 금지**·마스킹 | `remember`만, `PasswordVisualTransformation()` 전 필드 | 그대로. 초안/상태 저장 없음 |
| 4 | 볼트 저장 결과 6갈래 상태 구분 + 차단 | `VaultSave.Saved/SignInRequired/Invalid/Unavailable/Unconfirmed`, `blocked` | §6.9 인라인 안내 스트립, 문구·활성 조건 동일. `Unconfirmed`는 자동 재시도 없이 서버 목록 확인 안내 |
| 5 | **전송 거절(Rejected) vs 전송 미확인(Unconfirmed) 구분** | `ChatDeliveryIssue`, `chatExplicitlyRejected` 분류 | 말풍선 태그 "전송되지 않음"(danger)/"전송 미확인"(warning) + 복구 카드 문구 그대로 |
| 6 | **자동 재전송 금지**, 사용자 터치로만 재시도 | `FailedChatDraft`, `clientMessageId` | 복구 카드의 "삭제" / "재시도"(같은 `client_message_id` 재사용, 전송 중 비활성). 전송 실패해도 입력은 잠그지 않는다(#37) |
| 7 | 승인 카드의 **위험도·요약·도구·인자·만료** 항상 표시 | `ApprovalCard()`: `approval.risk`, `summary`, `toolName`, `arguments`, `expiresAt` | 헤더("승인 필요" + `위험도 HIGH`)·요약·2열 리스트(도구 + 모든 인자)·만료 행(`mm:ss 남음` + `HH:mm 만료`). 항목 누락 없음 |
| 8 | 승인 상태 4종 문구·조건 | `ApprovalAvailability`: Submitting "처리 중…", Expired "시간이 지나 하지 않았습니다. 다시 하려면 말해 주세요", RefreshRequired "대기 목록을 확인한 뒤 처리할 수 있습니다.", Actionable | §6.3 상태 줄, 문구 그대로. 버튼은 `Actionable`일 때만 활성 |
| 9 | 승인 결정 로직 불변 | `decide()` 최신 승인 대조, `decidingIds`, 결과 문구("승인 기록됨 · 도구 실행 결과는 별도 확인" 등) | 그대로. 버튼 표현만 변경(거절 → 승인 순서 유지) |
| 10 | 만료 시각은 서버 `expires_at` 기준, 만료 후 결정 불가 | `approvalAvailability(now)`, `resolveApprovalExpiry` | 1초 틱(`now`) 카운트다운. 만료 시 Expired 상태 + 버튼 비활성. 새 결정 경로 없음 |
| 11 | 연결 상태 문구 정직성 | "실시간 연결 중…", "연결 끊김 · N초 후 재연결", "연결할 수 없음 · 런타임 연결 설정을 확인하세요", "실시간 연결됨 · 승인 확인 중…", "실시간 연결됨 · 승인 목록 확인 실패", "실시간 연결됨" | 정상 = 6px 점(`contentDescription "실시간 연결됨"`), 비정상 = §6.2 얇은 상태 줄에 문구 그대로. "다시 연결"(`canRetryNow`) 유지 |
| 12 | 서버 주소 검증·토큰 검증·안내 문구 | `normalizeRuntimeUrl`, `isValidToken`, supportingText | 그대로. `isError` 보더/힌트만 `danger` |
| 13 | 서버 변경 시 이전 서버 대화·승인 제거 | `MainActivity` `key(active)` | 그대로 |
| 14 | 스케줄 화면은 **사용자가 누를 때만** 바꾸고 실행한다. 지우기는 확인을 받고, 결과를 모르면 스스로 다시 보내지 않는다 | `ScheduleListClient`: 자동 재전송 없음, 답을 놓친 만들기는 목록에서 확인 | §6.10. 결과는 첫 줄만 보인다. (v3 시안의 "읽기 전용"은 2026-12-27 만들기·고치기를 더하면서 바뀌었다) |
| 15 | 텔레메트리·새 권한·새 네트워크 호출 없음 | Manifest/코드 | 추가 없음. (2026-12-27 저장한 볼트 항목을 앱에서 보고 지울 수 있게 하면서 `GET`·`DELETE /api/v1/vault/items` 호출을 더했다. 사용자가 연결한 서버로만 보내고, 지우기는 확인을 받은 뒤에만 보낸다. 2026-12-28 로그인 카드(`/api/v1/vault/logins`)와 값 고치기(`PATCH /api/v1/vault/items/{id}`) 호출을 더했다. 사용자가 누를 때만 값을 보낸다) |
| 16 | 승인처럼 되돌리기 어려운 결정은 폰 터치로만 | AGENTS.md §2.6 | 그대로 (음성/글래스 승인 없음) |

**v3에서 바뀐 표시 형식(문구 아님)** — ① 만료 카운트다운 "만료까지 04:41 · 19:45 만료" → **"04:41 남음 · 19:45 만료"** (같은 두 값, brief 문구) ② 위험도 "위험도 HIGH" 칩 → 같은 문자열의 **"위험도" 회색 + "HIGH" 레드 텍스트**. 두 값 모두 화면에 그대로 있고 TalkBack 문구도 동일하다.
**v3에서 없어진 UI** — "승인 대기 N건 보기" 스트립(카드가 피드 안에 있고, 오면 피드가 그 카드로 가므로 중복. §6.14).
**새로 추가된 UI 텍스트**(사실 확인): 없음 — "런타임 주소와 토큰은 이 기기에 저장됩니다.", "서버에 등록된 스케줄 · 읽기 전용", 아이콘 `contentDescription`("서버 연결 설정", "전송", "새로고침")은 v2와 동일.

---

## 9. Jetpack Compose 매핑

새 파일: `android/app/src/main/java/com/openpickle/app/ui/theme/` (`Color.kt`, `Type.kt`, `Shape.kt`, `Theme.kt`). 의존성 추가 없음 — `androidx.compose.material3`(기존 BOM)의 `ModalBottomSheet`, `TopAppBar`, `Button`, `ExposedDropdownMenuBox`, `HorizontalDivider`, `Surface`만 쓴다. 아이콘은 `res/drawable` vector(shield, clock, lock, sliders, chevron-right, chevron-down, arrow-up, refresh, eye) 9개.

### 9.1 `Color.kt`

```kotlin
package com.openpickle.app.ui.theme

import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color

// ── Light · Monochrome, one signal ──────────────────────────────
val Canvas        = Color(0xFFFFFFFF)
val SurfaceSubtle = Color(0xFFF6F6F7)   // 거절/취소/닫기 버튼, 안내 스트립
val UserBubble    = Color(0xFFF2F2F4)   // 사용자 말풍선 필
val Ink           = Color(0xFF111113)
val InkSecondary  = Color(0xFF6E6E73)
val InkTertiary   = Color(0xFF71717A)   // #F6F6F7 위에서는 쓰지 않음 (4.47)
val Hairline      = Color(0xFFE8E8EC)
val HairlineSoft  = Color(0xFFF1F1F4)
val Cta           = Color(0xFF111113)
val OnCta         = Color(0xFFFFFFFF)
val Success       = Color(0xFF1F9D55)   // 점 전용
val Danger        = Color(0xFFC93B2B)   // HIGH · 실패 · 거절 · 볼트 오류
val Warning       = Color(0xFF9A5B00)   // MEDIUM · 재연결 · 전송 미확인
val Minor         = Color(0xFFA1A1A6)   // 장식 전용 (구분자·꺼짐 점·chevron)

// ── Dark ────────────────────────────────────────────────────────
val DarkCanvas       = Color(0xFF0C0C0E)
val DarkCard         = Color(0xFF161618)
val DarkSubtle       = Color(0xFF1E1E22)  // 말풍선 · 거절 버튼
val DarkHairline     = Color(0xFF26262A)
val DarkHairlineSoft = Color(0xFF1E1E22)
val DarkInk          = Color(0xFFF5F5F7)
val DarkInkSecondary = Color(0xFF9C9CA4)
val DarkInkTertiary  = Color(0xFF85858D)
val DarkCta          = Color(0xFFF5F5F7)
val DarkOnCta        = Color(0xFF111113)
val DarkSendOff      = Color(0xFF2A2A2F)
val DarkSuccess      = Color(0xFF30D158)
val DarkDanger       = Color(0xFFF06A5E)
val DarkWarning      = Color(0xFFE0A24A)
val DarkMinor        = Color(0xFF5E5E66)

/** M3 ColorScheme에 없는 v3 확장 역할 */
data class OpenPickleColors(
    val surfaceSubtle: Color, val userBubble: Color, val hairline: Color, val hairlineSoft: Color,
    val inkTertiary: Color, val success: Color, val warning: Color, val minor: Color,
    val cta: Color, val onCta: Color, val sendOff: Color,
)
val LightExtras = OpenPickleColors(
    surfaceSubtle = SurfaceSubtle, userBubble = UserBubble, hairline = Hairline, hairlineSoft = HairlineSoft,
    inkTertiary = InkTertiary, success = Success, warning = Warning, minor = Minor,
    cta = Cta, onCta = OnCta, sendOff = SurfaceSubtle,
)
val DarkExtras = OpenPickleColors(
    surfaceSubtle = DarkSubtle, userBubble = DarkSubtle, hairline = DarkHairline, hairlineSoft = DarkHairlineSoft,
    inkTertiary = DarkInkTertiary, success = DarkSuccess, warning = DarkWarning, minor = DarkMinor,
    cta = DarkCta, onCta = DarkOnCta, sendOff = DarkSendOff,
)
val LocalOpenPickleColors = staticCompositionLocalOf { LightExtras }

val LightColors = lightColorScheme(
    primary = Cta, onPrimary = OnCta,
    primaryContainer = SurfaceSubtle, onPrimaryContainer = Ink,
    secondary = InkSecondary, onSecondary = Canvas,
    secondaryContainer = SurfaceSubtle, onSecondaryContainer = Ink,
    tertiary = InkSecondary, onTertiary = Canvas,
    error = Danger, onError = Canvas,
    errorContainer = SurfaceSubtle, onErrorContainer = Danger,   // v3: 의미색 배경 없음
    background = Canvas, onBackground = Ink,
    surface = Canvas, onSurface = Ink,
    surfaceVariant = SurfaceSubtle, onSurfaceVariant = InkSecondary,
    surfaceTint = Canvas,
    outline = Hairline, outlineVariant = Hairline,
    scrim = Color(0x73000000),
    surfaceBright = Canvas,
    surfaceContainerLowest = Canvas, surfaceContainerLow = Canvas,
    surfaceContainer = SurfaceSubtle, surfaceContainerHigh = SurfaceSubtle,
    surfaceContainerHighest = SurfaceSubtle,
    inverseSurface = Ink, inverseOnSurface = Canvas,
)

val DarkColors = darkColorScheme(
    primary = DarkCta, onPrimary = DarkOnCta,
    primaryContainer = DarkSubtle, onPrimaryContainer = DarkInk,
    secondary = DarkInkSecondary, onSecondary = DarkCanvas,
    secondaryContainer = DarkSubtle, onSecondaryContainer = DarkInk,
    tertiary = DarkInkSecondary, onTertiary = DarkCanvas,
    error = DarkDanger, onError = DarkCanvas,
    errorContainer = DarkSubtle, onErrorContainer = DarkDanger,
    background = DarkCanvas, onBackground = DarkInk,
    surface = DarkCanvas, onSurface = DarkInk,
    surfaceVariant = DarkCard, onSurfaceVariant = DarkInkSecondary,
    surfaceTint = DarkCanvas,
    outline = DarkHairline, outlineVariant = DarkHairline,
    scrim = Color(0x8C000000),
    surfaceBright = DarkCard,
    surfaceContainerLowest = DarkCanvas, surfaceContainerLow = DarkCard,
    surfaceContainer = DarkCard, surfaceContainerHigh = DarkSubtle,
    surfaceContainerHighest = DarkSubtle,
    inverseSurface = DarkInk, inverseOnSurface = DarkCanvas,
)
```

> 카드·필드는 Material `Surface` 기본색에 맡기지 말고 `extras`(또는 `Color.Transparent` + `border(1.dp, extras.hairline)`)로 **명시**한다. v3는 tonal elevation 계층이 없다.

### 9.2 `Type.kt`

```kotlin
val OpenPickleTypography = Typography(
    titleLarge  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 20.sp, lineHeight = 28.sp, letterSpacing = (-0.1).sp),
    titleMedium = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 17.sp, lineHeight = 24.sp, letterSpacing = (-0.1).sp),
    titleSmall  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp, lineHeight = 24.sp, letterSpacing = (-0.1).sp),
    bodyLarge   = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 16.sp, lineHeight = 25.sp),                       // ≈1.55
    bodyMedium  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 14.sp, lineHeight = 20.sp),
    bodySmall   = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
        fontSize = 12.sp, lineHeight = 16.sp),
    labelLarge  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp, lineHeight = 20.sp),
    labelMedium = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Medium,
        fontSize = 12.sp, lineHeight = 16.sp),
    labelSmall  = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Medium,
        fontSize = 12.sp, lineHeight = 16.sp, letterSpacing = 0.2.sp),
)
val ChatUserStyle = TextStyle(fontFamily = FontFamily.Default, fontWeight = FontWeight.Normal,
    fontSize = 15.sp, lineHeight = 22.sp)
val MonoStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp)
val MonoCodeSpan = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 14.sp, lineHeight = 25.sp)
// 숫자·타임스탬프: .copy(fontFeatureSettings = "tnum")
// 희미 텍스트 12sp 미만 금지. 200% font scale에서 버튼 높이는 고정 46dp 유지(텍스트 maxLines 1 + ellipsis).
```

### 9.3 `Shape.kt`

```kotlin
val OpenPickleShapes = Shapes(
    extraSmall  = RoundedCornerShape(10.dp),  // 힌트 스트립·작은 블록
    small       = RoundedCornerShape(10.dp),  // 스켈레톤
    medium      = RoundedCornerShape(12.dp),  // 버튼·입력 필드
    large       = RoundedCornerShape(18.dp),  // 승인 카드·사용자 말풍선
    extraLarge  = RoundedCornerShape(26.dp),  // ModalBottomSheet 상단
)
val ComposerShape = RoundedCornerShape(28.dp)
val PillShape     = RoundedCornerShape(999.dp)
```

### 9.4 `Theme.kt`

```kotlin
@Composable
fun OpenPickleTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val colors = if (darkTheme) DarkColors else LightColors
    val extras = if (darkTheme) DarkExtras else LightExtras
    CompositionLocalProvider(LocalOpenPickleColors provides extras) {
        MaterialTheme(colorScheme = colors, typography = OpenPickleTypography,
            shapes = OpenPickleShapes, content = content)
    }
}
// MainActivity: MaterialTheme { Surface(...) } → OpenPickleTheme { ... }
// dynamicColor = false (정적 스킴 고정). edge-to-edge 유지.
```

### 9.5 컴포넌트 치환 요약 (v2 → v3)

| v2 | v3 | 계약 유지 |
|---|---|---|
| `OpenPickleTheme`(딜 그린 스킴) | `OpenPickleTheme`(모노크롬 스킴 + `OpenPickleColors` 확장) | 토큰 교체만 |
| TopAppBar + 연결 상태 줄 | TopAppBar + 6dp 점 / 비정상 시 얇은 상태 줄 | 상태 문구·"다시 연결" 유지 |
| 승인 대기 스트립(`errorContainer`) | 삭제(카드가 피드 안에 있음) | `pendingApprovals` 조건·카드 노출 그대로 |
| 승인 카드(회색 스코프 박스·위험도 칩·테두리 `outlineVariant`) | 1dp hairline 카드 + 배경 없는 2열 리스트 + `HIGH` 텍스트 + `04:41 남음` + 거절(회색)/승인(블랙) | 모든 필드·상태·`decide()` 유지 |
| 사용자 말풍선 `primaryContainer` | `userBubble #F2F2F4` 필 | 문구·태그 유지 |
| AI 본문 16/24 + 그린 링크 | AI 본문 16/25 + 잉크 밑줄 링크 | `parseAssistantReply` 그대로 |
| 복구 카드(회색 채움) | 1dp hairline 카드 | 문구·버튼 조건 유지 |
| 컴포저 바(상단 구분선) | 떠 있는 캡슐(28dp·헤어라인·미세 그림자) + 36dp 원형 ↑ | `send()`·조건 유지 |
| 시트 필드 `outline #6E786C` 46dp | 1dp hairline 44dp | 검증·문구·상태 유지 |
| 볼트 보안 배지 칩 | 자물쇠 12dp + 1줄 캡션 | FLAG_SECURE·복사 차단 등 §8 #1–4 유지 |
| 연결 시트 보조 행(회색 박스) | 헤어라인 플레인 행 | `onOpenSchedules`/`onOpenVault` 유지 |
| 스케줄 칩(유형·상태 4색) | 플레인 텍스트 + 켜짐 점 | 상태 분기·문구 유지 |

---

## 10. 검증 계획 (구현 PR에서 — v2와 동일)

1. **에뮬레이터 캡처** — API 35 전화 에뮬레이터에서 5개 화면 + 다크 + `font_scale 1.3`/`2.0`. 이 문서의 PNG는 HTML 목업이며 에뮬레이터 캡처가 아니다.
2. **다크/글자 크기** — `adb shell cmd uimode night yes`, `adb shell settings put system font_scale 1.3` 후 라벨 잘림·버튼 줄바꿈 확인.
3. **TalkBack** — 연결 점의 `contentDescription "실시간 연결됨"`, 승인 카드 읽기 순서(헤더 → 요약 → 인자 → 만료 → 버튼), "승인"/"거절" 역할, 아이콘 버튼 라벨.
4. **터치 타깃** — 모든 인터랙티브 요소 ≥48dp(보이는 버튼 46dp·아이콘 40dp의 히트 영역 확인).
5. **대비** — §3.3 표를 Compose 색으로 재검증. `inkTertiary`는 `#F6F6F7` 위에 올리지 않았는지 lint로 확인.
6. **계약 회귀** — 기존 JVM 테스트(`ApprovalAvailability`, `AssistantReply`, `ScheduleListClient`, `ConnectionSettings`, `VaultInputClient` 계열) 전부 통과 + §8 체크리스트 수동 확인.
7. **v2 항목 회귀 확인** — "승인 대기 스트립" 제거로 상태 알림이 사라지지 않았는지(승인 카드는 `pendingApprovals` 변화에 그대로 반응), 연결 비정상 상태에서 상태 줄이 조건대로 나타나는지.

---

## 11. 구현 순서 제안 (승인 후 별도 PR — 이번 작업은 저장소 미변경)

1. `ui/theme/{Color,Type,Shape,Theme}.kt` — v3 토큰으로 교체, `MainActivity` `OpenPickleTheme`.
2. `ChatScreen.kt` — TopAppBar(점)·(비정상) 상태 줄·승인 카드·말풍선·태스크 줄·복구 카드·컴포저 캡슐. 승인 대기 스트립 제거.
3. `ConnectionSettingsDialog.kt` — 시트 셸 + 필드(헤어라인 44dp) + 플레인 행 2개 + 하단 액션 바. 검증 로직 그대로.
4. `VaultInputDialog.kt` — 시트 셸 + `DialogProperties(securePolicy)`(미지원 시 AlertDialog 유지) + 캡션 1줄 + `ExposedDropdownMenuBox` + 안내 스트립.
5. `ScheduleListDialog.kt` — 시트 셸 + 스켈레톤 + 플레인 메타/상태 텍스트.
6. `res/drawable` 벡터 9개 + `contentDescription` 문자열.
7. `@Preview` 5종(라이트/다크) + 스크린샷 회귀.

---

## 12. 이번 시안에서 하지 않은 것 / 남은 결정

- **시안 단계에서는 저장소 코드 변경 없음** — 이 문서를 추가하기 전까지 Android 코드는 수정하지 않았다.
- **하단 `NavigationBar` 없음** — 최상위 목적지가 대화 하나(최상위 목적지가 2~3개가 되면 그때 compact `NavigationBar`/expanded `NavigationRail`).
- **다크 시트 3종은 시각화하지 않음** — 토큰(§3.2)은 정의했고 PNG는 라이트 시트만 보여준다.
- **볼트 시트의 `ModalBottomSheet` securePolicy 지원 여부**는 구현 시 Compose BOM 버전에서 확인 필요(미지원 시 볼트만 기존 AlertDialog 유지).
- **미리보기 렌더 서체**는 Pretendard(가용 폰트) — 실제 앱은 시스템 기본 서체(`FontFamily.Default`).
- **결정을 사용자가 뒤집을 수 있는 것**: ① 승인 카드 버튼 순서 "거절 → 승인" 유지(기본 거절 원칙) ② 승인 대기 스트립 삭제 ③ 정상 연결 상태를 문구 없이 점 하나로만 ④ 링크 밑줄 색을 잉크(무채색)로.
- **v2와 공유하는 미검증**: 실제 Compose 빌드/에뮬레이터 캡처는 시안 단계 범위 밖.
