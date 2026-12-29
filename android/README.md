# Open Pickle Android (Thin APK)

Kotlin 2.1 + Jetpack Compose 로 만든 얇은 클라이언트입니다. 모델 키·대화 DB 는 없고,
사용자 개인 런타임(FastAPI)에 Bearer 토큰으로 붙습니다.

## 구성

```text
app/src/main/java/com/openpickle/app/
├── MainActivity.kt                진입점, 서버 연결 설정, 클라이언트 생성
├── data/RuntimeApiClient.kt       REST + /ws/chat WebSocket (OkHttp, kotlinx.serialization)
├── ui/ChatScreen.kt               하나뿐인 채팅 + 승인 카드(승인/거절)
├── data/ConnectionSettings.kt     서버 주소·토큰 검증과 저장
├── ui/SettingsSheets.kt           설정 화면과 거기서 여는 창
├── ui/ConversationSheet.kt        대화 내보내기와 모두 지우기
├── ui/JobSheet.kt                 맡긴 일: 하고 있는 일과 끝난 일의 목록
├── ui/ConnectionSettingsDialog.kt 서버 연결 창
├── ui/ScheduleListDialog.kt       스케줄 목록, 켜고 끄기, 지우기, 지금 실행 (입력은 ScheduleEditor.kt)
├── ui/VaultSheet.kt               볼트 항목 목록, 지우기 (입력은 VaultInputDialog.kt)
├── ui/GoogleSheet.kt              Google 계정 연결 상태, 브라우저로 연결, 해제
├── data/PhoneLookups.kt           폰에서 찾기: 서버가 물은 것에 답하고 권한 묻기 (찾는 일은 PhoneContacts.kt, PhoneCalendar.kt)
├── ui/PhoneSheet.kt               폰에서 찾기를 켜고 끄기
└── ui/Voice.kt                    받아쓰기
```

## 폰에 설치하기

1. GitHub 에 로그인한 뒤 Actions → Android → 최근 `main` 실행에서 `open-pickle-debug-apk` 를 받습니다.
2. 압축을 풀고 `app-debug.apk` 를 폰에 설치합니다.
3. 앱을 처음 열면 나오는 **서버 연결**에 서버 주소와 토큰(`OPEN_PICKLE_API_TOKEN`)을 넣습니다. 나중에는 오른쪽 위 **설정**에서 바꿉니다.

CI 는 실행마다 다른 디버그 키로 서명합니다. "앱이 설치되지 않음"이 나오면 기존 앱을 지우고 다시 설치하세요. 이때 저장한 주소와 토큰도 지워집니다.

## 연결 설정

- 주소는 `https://` 여야 합니다. `http://` 는 Tailscale(`*.ts.net`), `localhost`, `127.0.0.1`, `10.0.2.2` 에서만 됩니다.
- 토큰은 앱 전용 저장소에만 저장하고 백업에서 제외합니다.
- 앱에서 저장하기 전에는 `gradle.properties` 의 `openpickle.runtimeUrl`, `openpickle.apiToken` 을 씁니다. 실제 토큰은 커밋하지 마세요.

실기기를 USB 로 연결해 테스트할 때는 `adb reverse tcp:8000 tcp:8000` 을 실행하고 주소에 `http://127.0.0.1:8000` 을 넣습니다.

## 말로 묻기

입력 칸의 마이크를 누르고 말합니다. 말이 끊겨도 저절로 끝나거나 보내지 않습니다.

- 중지를 누르면 받아쓴 글이 입력 칸에 들어가 고칠 수 있고, 전송을 누르면 바로 보냅니다. 답은 글로 옵니다.
- 휴대폰에 설치된 음성 인식을 씁니다. 오픈 피클 서버에는 글만 갑니다. 음성 인식 앱(예: Google)은 소리를 자기 서버로 보낼 수 있습니다.
- Android 13부터는 앱이 녹음한 소리를 음성 인식에 넘겨 한 번에 끝까지 듣습니다. 녹음한 소리는 저장하지 않습니다.
- 넘긴 소리를 읽지 않는 음성 인식이나 Android 12 이하에서는 음성 인식이 직접 듣습니다. 말이 끊길 때마다 다시 시작해 소리가 날 수 있습니다.
- 인터넷이 없으면, 휴대폰에 한국어가 설치된 기기 안 음성 인식으로 이어 듣습니다. 없으면 받아쓴 글을 남기고 알립니다.
- 앱을 떠나거나 연결 설정을 열거나 1분 동안 말소리가 없으면 듣기를 멈추고, 그때까지 받아쓴 글은 입력 칸에 남깁니다.
- 전송을 눌렀어도 마지막 말을 제때 다 옮기지 못하면 보내지 않습니다. 글을 입력 칸에 남기고 확인해 달라고 알립니다.

## 빌드

```bash
cd android
bash ./gradlew :app:assembleDebug :app:testDebugUnitTest
```

- JDK 17, Android SDK Platform 35, Build Tools 34.0.0이 필요합니다.
- Gradle 8.9 Wrapper가 포함되어 있습니다. 배포 파일 SHA-256과 CI의 wrapper JAR 검증을 사용합니다.
- `minSdk 26`, `targetSdk 35`, `namespace = com.openpickle.app`

## 권한

| 권한 | 이유 |
| --- | --- |
| `INTERNET`, `ACCESS_NETWORK_STATE` | 개인 런타임 통신 |
| `RECORD_AUDIO` | 받아쓰기. 마이크를 처음 누를 때 묻는다 |
| `READ_CONTACTS`, `READ_CALENDAR` | 폰에서 찾기. 처음 찾을 때나 설정에서 켤 때 묻는다. 읽기만 하고 맞는 것만 서버로 보낸다 |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_SPECIAL_USE` | 앱을 닫아도 알림 받기 |
| `POST_NOTIFICATIONS` | 승인 요청/완료 알림 |
| `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN` | AR 글래스 BLE 허브 확장 포인트 (미사용이어도 동작) |

## Week 1 에서 아직 스텁인 것

- `ChatScreen`: 채팅은 서버에 하나뿐입니다(`GET /api/v1/conversations/main` 이 있는 서버가 필요합니다). 실시간 연결 상태를 표시하고, 재연결하거나 앱으로 돌아오면 대기 승인과 최근 글을 다시 가져옵니다. 승인 결정과 채팅 전송은 자동으로 재시도하지 않습니다. 알림 리스너/outbox 폴링은 Day 7.
- BLE 글래스 허브 없음 (Week 2).
