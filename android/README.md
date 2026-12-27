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
├── ui/ConnectionSettingsDialog.kt 서버 연결 설정 창
├── ui/ScheduleListDialog.kt       스케줄 목록, 켜고 끄기, 지우기, 지금 실행 (입력은 ScheduleEditor.kt)
├── ui/GoogleSheet.kt              Google 계정 연결 상태, 브라우저로 연결, 해제
└── service/VoiceSessionService.kt 포그라운드 음성 세션 (Week 1 스텁)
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
| `RECORD_AUDIO` | 음성 세션 |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MICROPHONE` | 백그라운드 음성 세션 |
| `POST_NOTIFICATIONS` | 승인 요청/완료 알림 |
| `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN` | AR 글래스 BLE 허브 확장 포인트 (미사용이어도 동작) |

## Week 1 에서 아직 스텁인 것

- `VoiceSessionService`: 포그라운드 알림·상태까지. 오디오 브리지(#12)가 생기면 화면에 버튼과 마이크 권한 요청을 다시 연결합니다.
- `ChatScreen`: 채팅은 서버에 하나뿐입니다(`GET /api/v1/conversations/main` 이 있는 서버가 필요합니다). 실시간 연결 상태를 표시하고, 재연결하거나 앱으로 돌아오면 대기 승인과 최근 글을 다시 가져옵니다. 승인 결정과 채팅 전송은 자동으로 재시도하지 않습니다. 알림 리스너/outbox 폴링은 Day 7.
- BLE 글래스 허브 없음 (Week 2).
