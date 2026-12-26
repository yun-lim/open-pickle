# Open Pickle Android (Thin APK)

Kotlin 2.1 + Jetpack Compose 로 만든 얇은 클라이언트입니다. 모델 키·대화 DB 는 없고,
사용자 개인 런타임(FastAPI)에 Bearer 토큰으로 붙습니다.

## 구성

```text
app/src/main/java/com/openpickle/app/
├── MainActivity.kt                진입점, 권한 요청(마이크·알림), 클라이언트 생성
├── data/RuntimeApiClient.kt       REST + /ws/chat WebSocket (OkHttp, kotlinx.serialization)
├── ui/ChatScreen.kt               채팅 말풍선 + 승인 카드(승인/거절) + 음성 세션 토글
└── service/VoiceSessionService.kt 포그라운드 음성 세션 (Week 1 스텁)
```

## 연결 설정

`gradle.properties` (또는 커밋하지 않는 `~/.gradle/gradle.properties`)에 값을 둡니다.

```properties
openpickle.runtimeUrl=http://10.0.2.2:8000     # 에뮬레이터 → 호스트 런타임
# openpickle.runtimeUrl=https://<host>.ts.net  # 실기기 + Tailscale
openpickle.apiToken=<OPEN_PICKLE_API_TOKEN>
```

실기기를 USB 로 연결해 테스트할 때:

```bash
adb reverse tcp:8000 tcp:8000
# 이 경우 runtimeUrl 은 http://127.0.0.1:8000 (network_security_config 에서 http 허용 필요)
```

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

- `VoiceSessionService`: 포그라운드 알림·상태까지. 오디오 브리지는 Day 5.
- `ChatScreen`: 실시간 연결 상태를 표시하고, 재연결 때 대기 승인을 다시 가져옵니다. 승인 결정과 채팅 전송은 자동으로 재시도하지 않습니다. 알림 리스너/outbox 폴링은 Day 7.
- BLE 글래스 허브 없음 (Week 2).
