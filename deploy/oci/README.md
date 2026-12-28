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

모델에는 한 번에 요청 하나만 보내고 나머지는 줄을 세웁니다. 여러 요청을 함께 받는 키면 `OPEN_PICKLE_MODEL_MAX_CONCURRENT=3` 처럼 늘립니다. `0` 은 제한하지 않습니다.

## 상한 바꾸기

답 하나와 뒤에서 하는 작업의 단계, 시간, 토큰 같은 상한은 `deploy/oci/.env` 에 적고 `install.sh` 를 다시 실행하면 바뀝니다. 적지 않거나 비워 두면 기본값을 씁니다. 이름과 기본값은 [환경 변수 표](../../README.md#주요-환경-변수-serverenvexample)에 있습니다.

```bash
OPEN_PICKLE_AGENT_MAX_STEPS=20
OPEN_PICKLE_JOB_MAX_SECONDS=3600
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

## 그림 만들기

채팅에서 그림을 그리고 사진을 고치려면 본인의 AWS 계정에 그림 서버를 준비합니다. 만드는 스크립트, 드는 돈, 서버에 넣을 값은 [`deploy/aws/README.md`](../aws/README.md)에 있습니다.

## 개선 요청 보내기

채팅에서 "이 버튼이 너무 작아"처럼 말하면, 승인한 글만 정해 둔 주소로 보냅니다. `sudo nano deploy/oci/.env` 로 아래 값을 넣고 `install.sh` 를 다시 실행합니다. 주소와 열쇠는 비밀 값이니 저장소, 이슈, 채팅에 넣지 마세요. 비워 두면 보내지 않고 적어 두기만 합니다.

```bash
OPEN_PICKLE_IMPROVE_WEBHOOK_URL=<Capy 자동화의 웹훅 주소>
```

어떻게 됐는지는 서버가 공개 저장소의 이슈와 PR 에서 읽습니다. 자동화의 작업자에게 아래를 지키게 하세요.

- 이슈와 PR 의 본문에 **`개선 요청: req_…` 만 적은 줄**을 하나 넣습니다. 서버는 이 줄만 읽으므로, 다른 문장에서 id 를 말하는 것은 괜찮습니다.
- 이 줄은 **그 요청을 끝내는 PR 하나에만** 적습니다. PR 을 여럿으로 나누면 마지막 것에만 적거나, 모두 열어 이 줄을 적은 뒤에 합치기 시작합니다. 이 줄이 있는 PR 이 모두 합쳐져 서버에 올라가야 올린 것이 됩니다.
- 이슈와 PR 은 **저장소에 쓸 수 있는 본인 계정(`yun-lim`)으로** 엽니다. 누구나 id 를 보고 적을 수 있어 저장소 주인과 협업자의 것만 믿습니다. `capy-ai[bot]` 같은 봇이 열면 소식이 오지 않습니다.
- 하지 않기로 하면 이슈를 `not planned` 로 닫습니다. 다른 이슈와 겹치면 `duplicate` 로 닫습니다. 이것은 하지 않는다는 뜻으로 보지 않습니다.
- 자동화의 AI triage 는 끕니다. 켜져 있으면 받은 요청을 건너뛸 수 있고, 서버는 보낸 것으로만 압니다.

서버에 올라가거나 하지 않기로 하면 채팅과 폰 알림으로도 알립니다. 지금 도는 커밋으로 판단하므로, 머지한 뒤 `install.sh` 를 실행해야 올라간 것이 됩니다.

받는 쪽이 이 서버에 닿을 수 있으면 직접 알려도 됩니다. `OPEN_PICKLE_IMPROVE_TOKEN` 에 `openssl rand -hex 32` 로 만든 값을 넣고 아래처럼 부릅니다. 상태의 종류는 [아키텍처 문서](../../docs/architecture.md)의 "개선 요청"에 있습니다.

```bash
curl -s -X POST http://127.0.0.1:8010/api/v1/improvements/<요청 id> \
  -H "Authorization: Bearer <OPEN_PICKLE_IMPROVE_TOKEN>" -H "Content-Type: application/json" \
  -d '{"status":"shipped","pr_url":"https://github.com/yun-lim/open-pickle/pull/1","note":"단추를 키웠습니다"}'
```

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
| 백업 (1회) | `sudo ./backup.sh` (아래 [백업과 복원](#백업과-복원)) |

볼트는 암호문만 들어갑니다. `.env` 의 `OPEN_PICKLE_VAULT_KEY` 를 잃으면 볼트에 저장한 값은 복구할 수 없으니, 백업 파일과 다른 안전한 곳에 따로 보관하세요. 키를 바꿔도 기존 항목은 열리지 않습니다.

업데이트는 하던 답과 뒤에서 하던 작업이 끝난 뒤에 서버를 바꿉니다. 5분까지 기다리고, 그래도 끝나지 않으면 바꿉니다. 더 짧게 하려면 `sudo OPEN_PICKLE_UPDATE_WAIT_SECONDS=30 ./install.sh` 처럼 적습니다. 끊긴 답은 새 서버가 30분 안에 한 번 이어서 하고, 뒤에서 하던 작업은 멈췄다고 알립니다.

`docker compose down -v` 는 대화, 승인 기록, 볼트를 모두 지웁니다. 런타임은 한 개만 실행하세요.

### 이전 버전으로 되돌리기

옛 서버는 새 버전이 DB 에 적은 것을 읽지 못할 수 있습니다. `deploy/oci` 에서 서버를 멈추고 백업한 뒤, 돌아갈 버전에 맞게 DB 를 고치고 옛 커밋을 설치합니다. 다시 최신으로 올릴 때는 `git checkout main` 뒤에 평소처럼 업데이트합니다.

```bash
sudo docker compose stop api
sudo ./backup.sh
git ls-tree --name-only <돌아갈 커밋> ../../server/app/{videos,images,jobs}.py
```

**`videos.py` 가 나오지 않으면** 만든 영상을 모르는 버전입니다. 그대로 돌아가면 영상이 있는 대화를 읽지 못합니다. 영상을 보통 파일로 바꿉니다. 옛 버전에서도 받을 수 있고, 다시 최신으로 올린 뒤에도 보통 파일로 남습니다.

```bash
sudo docker compose exec -T postgres psql -U openpickle -d openpickle -1 -v ON_ERROR_STOP=1 <<'SQL'
UPDATE files SET kind = 'text' WHERE kind = 'video';
SQL
```

**`images.py` 도 나오지 않으면** 사진의 크기(`files` 의 `width`, `height`)를 적기 전 버전입니다. 그대로 돌아가면 파일을 내려받지 못하고, 사진이 있는 대화에서는 어떤 말에도 답하지 못합니다. 위의 것에 더해 두 칸을 지웁니다. 파일은 그대로 남고, 다시 최신으로 올리면 그 전에 받은 사진의 크기만 비어 있습니다.

```bash
sudo docker compose exec -T postgres psql -U openpickle -d openpickle -1 -v ON_ERROR_STOP=1 <<'SQL'
ALTER TABLE files DROP COLUMN IF EXISTS width, DROP COLUMN IF EXISTS height;
SQL
```

**`jobs.py` 도 나오지 않으면** 뒤에서 하는 긴 작업(`background` 태스크)이 생기기 전 버전입니다. 그대로 돌아가면 옛 서버가 켜지지 않거나 채팅이 막힙니다. 위의 둘에 더해 그 태스크를 보통 태스크로 바꿉니다. 결과와 대화는 그대로 남고, 끝나지 않은 작업은 실패로 남습니다. 승인을 기다리던 작업만은 옛 서버에서도 승인 카드가 남아, 만료되기 전에 승인하면 그 일이 실행됩니다. 원하지 않으면 거절합니다.

```bash
sudo docker compose exec -T postgres psql -U openpickle -d openpickle -1 -v ON_ERROR_STOP=1 <<'SQL'
DELETE FROM messages USING tasks
 WHERE tasks.id = messages.task_id AND tasks.kind = 'background' AND messages.role = 'user';
UPDATE tasks SET kind = 'chat' WHERE kind = 'background';
SQL
```

DB 를 고쳤으면 옛 커밋을 설치합니다.

```bash
git checkout <돌아갈 커밋> && sudo ./install.sh
```

## 백업과 복원

`backup.sh` 는 DB 전체를 `pg_dump -Fc`(사용자 지정 형식)로 `/root/open-pickle-backups/openpickle-<UTC 타임스탬프>.dump` 에 저장합니다. 폴더는 `700`, 파일은 `600` 권한으로 만들고, 기본 7일(`RETENTION_DAYS`)이 지난 `.dump` 는 지웁니다. `pg_dump` 가 실패하거나 빈 파일이 나오면 불완전한 파일을 지우고 비정상 종료합니다.

```bash
sudo ./deploy/oci/backup.sh
sudo BACKUP_DIR=/mnt/open-pickle-backups RETENTION_DAYS=14 ./deploy/oci/backup.sh
```

하루 한 번 새벽 4시에 백업하고 이어서 복원 검증까지 하려면 `sudo crontab -e` 에 아래 한 줄을 넣습니다. 저장소를 받은 경로에 맞게 `/home/ubuntu/open-pickle` 부분을 바꿉니다.

```cron
0 4 * * * /home/ubuntu/open-pickle/deploy/oci/backup.sh >> /var/log/open-pickle-backup.log 2>&1 && /home/ubuntu/open-pickle/deploy/oci/restore.sh >> /var/log/open-pickle-backup.log 2>&1
```

`restore.sh` 는 기본적으로 **검증 모드**입니다. 본 DB 는 건드리지 않고 임시 DB `openpickle_restore_check` 에 복원해 본 뒤, 핵심 테이블(`conversations`, `messages`, `files`, `memories`)의 행 수를 원본과 비교해 출력하고 임시 DB 를 지웁니다. 파일을 주지 않으면 `BACKUP_DIR` 에서 가장 최근 `.dump` 를 씁니다.

```bash
sudo ./deploy/oci/restore.sh
sudo ./deploy/oci/restore.sh /root/open-pickle-backups/openpickle-20261227T190000Z.dump
```

복원된 행이 0 인데 원본에는 있으면 검증 실패로 끝납니다. 백업 이후 원본에 대화가 쌓이거나 지워져 행 수가 다른 경우에는 차이를 `참고` 로 표시하고 통과합니다.

본 DB 를 실제로 되돌리려면 `--apply` 와 `--yes` 를 **둘 다** 줍니다. `--yes` 가 없으면 아무것도 바꾸지 않고 거부합니다. 이 모드는 `api` 컨테이너를 멈추고, 임시 DB 에 복원을 끝낸 뒤 DB 이름을 맞바꿉니다. 원래 DB 는 `openpickle_before_restore_<타임스탬프>` 로 남으니 새 DB 를 확인한 뒤 지웁니다.

```bash
sudo ./deploy/oci/restore.sh --apply --yes /root/open-pickle-backups/openpickle-20261227T190000Z.dump
```

> **경고: 백업 파일에는 첨부 문서·사진·대화 내용이 평문으로 들어갑니다.** 권한 600 으로 만들고, 외부 업로드(클라우드·메신저·이슈 첨부)는 하지 마세요. 볼트 항목만 암호문이며 `.env` 의 `OPEN_PICKLE_VAULT_KEY` 는 백업에 들어가지 않습니다. 키 역시 백업과 다른 안전한 곳에 보관하세요.
