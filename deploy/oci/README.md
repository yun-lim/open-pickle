# Oracle Cloud(ARM64, Ubuntu 24.04)에 설치하기

서버는 `127.0.0.1` 에만 열리고 DB 와 Redis 는 밖에서 접근할 수 없습니다. 폰은 Tailscale 사설망으로 연결하므로 80/443 을 쓰는 다른 서비스와 겹치지 않고, 인터넷에 새 포트를 열지 않습니다.

준비물: Docker(compose 포함), 서버와 폰에 로그인된 Tailscale, 관리 콘솔에서 켠 MagicDNS 와 HTTPS 인증서.

## 1. 설치

```bash
git clone https://github.com/yun-lim/open-pickle.git
cd open-pickle
sudo ./deploy/oci/install.sh
```

처음 실행할 때 임의의 토큰과 DB 비밀번호를 만들어 `deploy/oci/.env` 에 저장합니다. 이 파일은 커밋하지 마세요. 8010 포트를 이미 쓰고 있다면 첫 실행 때 `sudo OPEN_PICKLE_HOST_PORT=8011 ./deploy/oci/install.sh` 로 바꿉니다.

## 2. 폰에서 접속할 HTTPS 주소 만들기

```bash
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8010
sudo tailscale serve status
```

`https://<서버이름>.<tailnet>.ts.net:8443` 형태의 주소가 나옵니다. `tailscale funnel` 은 인터넷 전체에 공개하므로 쓰지 마세요.

## 3. 앱 연결

폰에서 Tailscale 을 켜고, 앱의 **설정**에 위 주소와 토큰을 넣습니다. 토큰은 서버에서 확인합니다.

```bash
sudo grep OPEN_PICKLE_API_TOKEN deploy/oci/.env
```

## DeepSeek 연결

키가 없으면 스텁 응답으로 동작합니다. 키가 생기면 서버에서 `sudo nano deploy/oci/.env` 로 `DEEPSEEK_API_KEY` 를 채우고 `install.sh` 를 다시 실행합니다. 키를 이슈나 채팅에 붙여 넣지 마세요.

DeepSeek 호환 서비스(예: CoralBricks)를 쓰면 같은 파일에 주소와 모델 이름도 추가합니다.

```bash
OPEN_PICKLE_DEEPSEEK_BASE_URL=https://inference.coralbricks.ai/v1
OPEN_PICKLE_DEEPSEEK_MODEL=deepseek-v4.1-flash-value
```

## Google 연결 (캘린더, Gmail, 할 일)

일정, 메일, 할 일을 다루려면 본인의 Google 계정으로 OAuth 클라이언트를 만듭니다. 이 값은 저장소, 이슈, 채팅에 넣지 마세요.

1. 캘린더를 쓰는 Google 계정으로 [개인용 모드 설정 페이지](https://console.cloud.google.com/auth/overview/personal)를 엽니다. 개인용 모드는 앱 심사가 필요 없고, 테스트 모드처럼 7일마다 연결이 끊기지 않습니다.
2. 유형은 **웹 애플리케이션**, 승인된 리디렉션 URI 는 `https://<서버이름>.<tailnet>.ts.net:8443/api/v1/connectors/google/callback` 으로 합니다. `.env` 의 `OPEN_PICKLE_PUBLIC_BASE_URL` 도 같은 주소여야 합니다.
3. 같은 프로젝트에서 [Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com), [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com), [Google Tasks API](https://console.cloud.google.com/apis/library/tasks.googleapis.com)를 켭니다.
4. `sudo nano deploy/oci/.env` 로 두 값을 넣고 `install.sh` 를 다시 실행합니다.

   ```bash
   OPEN_PICKLE_GOOGLE_CLIENT_ID=<클라이언트 ID>
   OPEN_PICKLE_GOOGLE_CLIENT_SECRET=<보안 비밀번호>
   ```
5. 앱에서 "구글 연결해 줘"라고 하고, 나온 링크를 Tailscale 이 켜진 기기에서 엽니다. 동의 화면에서는 모든 항목에 체크합니다. 예전에 캘린더만 연결했다면 캘린더는 그대로 되고, 메일과 할 일을 쓰려면 한 번 더 연결합니다.

## 웹페이지 읽기

웹페이지는 별도 컨테이너(`browser`)의 Chromium 으로 엽니다. 이 컨테이너에는 토큰과 키가 없고 인터넷, DB, Redis 에 직접 연결되지 않습니다. 모든 통신은 `api` 의 검사 프록시를 지나며 내부·사설 주소는 막힙니다. 메모리를 최대 1.5GB 까지 씁니다.

## 관리

`deploy/oci` 에서 실행합니다.

| 할 일 | 명령 |
| --- | --- |
| 업데이트 | `git pull && sudo ./install.sh` |
| 실행 중인 커밋 확인 | `curl -s http://127.0.0.1:8010/health` 의 `version` (예: `0.1.0+d068a5e`) |
| 로그 | `sudo docker compose logs -f api` |
| 멈추기 (데이터 유지) | `sudo docker compose down` |
| 백업 | `sudo docker compose exec -T postgres pg_dump -U openpickle openpickle > backup.sql` |

백업에는 대화에 붙인 사진과 문서가 **암호화되지 않은 채** 들어갑니다. 백업 파일도 대화 내용만큼 조심해서 보관하세요. 볼트는 암호문만 들어갑니다. `.env` 의 `OPEN_PICKLE_VAULT_KEY` 를 잃으면 볼트에 저장한 값은 복구할 수 없으니, 백업 파일과 다른 안전한 곳에 따로 보관하세요. 키를 바꿔도 기존 항목은 열리지 않습니다.

`docker compose down -v` 는 대화, 승인 기록, 볼트를 모두 지웁니다. 런타임은 한 개만 실행하세요.
