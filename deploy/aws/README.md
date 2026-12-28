# AWS 에 그림과 영상 만들기 준비하기

채팅에서 "배너 그려 줘", "이 사진 배경을 바꿔 줘", "빵집 소개 영상 만들어 줘" 라고 하면 본인의 AWS 계정에서 만듭니다. 이 폴더의 `setup.sh` 가 필요한 것을 모두 만들고, 모두 지웁니다. 준비하지 않으면 그림과 영상 툴이 없고, 부탁하면 아직 연결되지 않았다고 답합니다. 붙인 사진에 글자를 넣는 것은 서버가 하므로 준비하지 않아도 됩니다.

- **그림 모델**: [FLUX.2 [klein] 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B). 새로 그리기와 사진 고치기를 함께 합니다. 라이선스는 Apache 2.0 입니다. SageMaker 의 `ml.g6.xlarge` 한 대에서 돌고, 쓰지 않으면 0대입니다.
- **영상 모델**: [Luma Ray2](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-luma-ai-ray2.html). Bedrock 에 있는 것을 그대로 부르므로 켜 둘 서버가 없습니다. 소리 없는 5초나 9초 영상을 만들고, 사진이나 그림을 첫 장면으로 쓸 수 있습니다. 쓰려면 이 계정으로 [Luma 의 사용 약관](https://aws.amazon.com/legal/bedrock/third-party-models/)에 동의해야 합니다. 스크립트에 `--video` 를 붙였을 때만 동의하고 영상을 준비합니다. 붙이지 않으면 그림만 준비합니다.
- **어디**: 둘 다 오리건(`us-west-2`).
- **AWS 로 나가는 것**: 그림과 영상의 설명, 거기 쓸 사진입니다. 배너나 초대장에 넣을 글자는 서버가 그림 위에 얹으므로 나가지 않습니다. 본인 계정의 S3 버킷에 잠시 놓이고 3~4일 뒤 지워집니다. 그림은 받고 바로 지웁니다. 대화의 다른 내용은 보내지 않습니다.

## 시간과 돈

### 영상

| | 5초 | 9초 |
| --- | --- | --- |
| 540p (1초에 $0.75) | $3.75 | $6.75 |
| 720p (1초에 $1.50) | $7.50 | $13.50 |

보통 2~8분 걸립니다(2026년 12월 가격). 만들 때마다 앱의 승인 카드에 길이, 화질, 예상 금액이 보이고, 승인해야 만듭니다. 서버는 하루 3개, 한 달 $40 를 넘는 부탁을 묻지 않고 거절합니다. AWS 가 받은 뒤에는 취소하거나 실패해도 쓴 돈으로 셉니다. 받았는지 모를 때도 그렇습니다. 이 금액은 가격표로 셈한 어림이고 정확한 값은 AWS 의 청구서입니다.

AWS 는 이 모델의 영상을 한 번에 하나만 만듭니다. 만드는 중에 또 부탁하면 끝난 뒤 다시 부탁하라고 답합니다. 취소한 영상도 AWS 는 끝까지 만들므로 그동안은 새로 맡길 수 없습니다. 값을 낸 영상을 받지 못했으면 3일 안에 "다시 받아 줘" 라고 하세요. 새로 만들지 않고 S3 에 있는 것을 다시 받습니다.

하루와 한 달 상한은 Open Pickle 서버가 지킵니다. `deploy/aws` 가 만든 열쇠가 새면 그 열쇠로는 상한 없이 영상을 맡길 수 있고, 예산 메일만 옵니다. 샌 것 같으면 바로 `--new-key` 로 바꾸세요.

영상 값은 Bedrock 이 아니라 AWS Marketplace 의 Luma AI 이름으로 청구됩니다. [AWS Activate 크레딧의 약관](https://aws.amazon.com/awscredits/)은 Bedrock 에서 부른 다른 회사 모델이면 이런 청구에도 쓸 수 있다고 적고 있지만, 다른 프로모션 크레딧은 안 될 수 있습니다. 첫 영상을 만든 뒤 꼭 확인하세요(아래 준비 8).

### 그림

GPU 는 켜져 있는 동안만 시간당 $1.1267 입니다(2026년 12월, `us-west-2`).

| | 시간 | 금액 |
| --- | --- | --- |
| 꺼져 있을 때 첫 그림 | 켜는 데 약 10분 | |
| 켜져 있을 때 다음 그림 | 1~2분 | |
| 마지막 그림 뒤 켜 두기 | 15분 | |
| 한 번 켜서 그리고 꺼질 때까지 | 약 25분 | 약 $0.47 |
| 하루 상한(120분)을 다 쓴 날 | 120분 | $2.25 |
| 날마다 상한을 다 쓴 한 달 | 60시간 | $67.60 |

서버는 하루 20장, 켜 두는 시간 120분을 넘는 부탁을 받지 않습니다. 켜고 끄는 일은 AWS 의 알람이 하므로 서버가 멈춰도 GPU 가 켜진 채 남지 않습니다. S3, 로그, 알람은 모두 더해 한 달에 1달러가 안 됩니다.

맡긴 그림을 취소해도 AWS 에서는 거둘 수 없어, 켜기 시작한 그림 서버는 켜졌다가 저절로 꺼질 때까지 값이 나갑니다. 하루 상한에도 그만큼 셉니다.

## 준비

1. [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) 를 설치하고 관리자 권한으로 임시 로그인합니다. `aws login` 이면 브라우저로 로그인하고 긴 열쇠를 만들지 않습니다.
2. 무엇을 만들고 얼마가 드는지, 계정의 GPU 한도가 되는지 봅니다. 아무것도 바꾸지 않습니다. 영상도 쓰려면 여기와 다음 명령에 `--video` 를 붙입니다.

   ```bash
   ./setup.sh
   ```
3. 만듭니다. 그림 서버가 한 번 켜질 때까지 기다리므로 10~30분 걸립니다. 메일은 예산 알림을 받을 주소입니다. `--video` 를 붙이면 Luma 의 약관에 동의합니다.

   ```bash
   ./setup.sh --apply --email <메일>
   ```
4. `deploy/aws/.env` 에 적힌 줄을 서버의 `deploy/oci/.env` 에 옮겨 적고 `install.sh` 를 다시 실행합니다. 열쇠가 들어 있으니 옮긴 뒤 `deploy/aws/.env` 는 지우고, 저장소, 이슈, 채팅에 넣지 마세요.
5. 20분쯤 뒤 정말 꺼졌는지 확인합니다. `0` 이 나와야 합니다.

   ```bash
   aws sagemaker describe-endpoint --region us-west-2 --endpoint-name open-pickle-image \
     --query 'ProductionVariants[0].CurrentInstanceCount'
   ```
   `0` 이 아니면 `./setup.sh --delete --apply` 로 지우세요. 켜져 있는 동안은 돈이 나갑니다.
6. 꺼진 것을 확인했으면 채팅에서 그림을 하나 부탁하고, 올라올 때까지 몇 분 걸리는지 잽니다. 그 값을 서버의 `OPEN_PICKLE_IMAGE_WARM_UP_MINUTES` 에 적습니다. 기본값 10분은 AWS 글에 나온 값이고, 실제보다 짧으면 하루 상한을 넘길 수 있습니다. 25분 걸리는데 10분으로 두고 취소를 되풀이하면 하루에 160분 넘게 켜집니다.
7. `--video` 로 준비했으면 영상도 하나 부탁합니다. 가장 짧고 싼 것이 5초 540p, 약 $3.75 입니다. 대화에 올라오지 않으면 알림에 적힌 이유를 봅니다. 권한이 없다고 나오면 모델이 열렸는지 확인합니다. `AVAILABLE` 이 나와야 합니다.

   ```bash
   aws bedrock get-foundation-model-availability --region us-west-2 --model-id luma.ray-v2:0 \
     --query agreementAvailability.status --output text
   ```
8. 하루 뒤 AWS 콘솔의 Billing 에서 Luma AI 의 청구에 크레딧이 쓰였는지 봅니다. 쓰이지 않았으면 카드로 나가는 돈입니다. 영상을 끄려면 서버에 `OPEN_PICKLE_VIDEO_DAILY_COUNT=0` 을 적습니다.

기다리는 동안 30초마다 한 줄씩 나옵니다. 도중에 끊기거나 창이 닫히면 스크립트가 켜던 그림 서버를 지우고 끝냅니다. 같은 명령을 다시 돌리면 됩니다. 컴퓨터가 꺼져 지우지 못했을 때도 다시 돌리면 켜던 그림 서버를 그대로 이어서 씁니다. 다시 돌리지 않을 것이면 GPU 값이 계속 나가지 않게 `./setup.sh --delete --apply` 로 지우세요.

### CloudShell 에서 돌리기

관리자 로그인을 다른 기기로 옮기고 싶지 않으면 AWS 콘솔의 [CloudShell](https://us-west-2.console.aws.amazon.com/cloudshell/home?region=us-west-2) 에서 돌립니다. 로그인되어 있고 AWS CLI 도 있습니다. 열쇠는 서버만 풀 수 있게 잠가서 옮깁니다.

1. 서버에서 한 번 쓸 열쇠와 인증서를 만듭니다. `seal.pem` 은 남이 봐도 되고, `seal.key` 는 서버 밖으로 내보내지 않습니다.

   ```bash
   (umask 077 && openssl req -x509 -newkey rsa:3072 -nodes -days 2 -subj /CN=open-pickle -keyout seal.key -out seal.pem)
   cat seal.pem
   ```
2. CloudShell 에 그 내용을 `seal.pem` 으로 저장하고 돌립니다. 영상도 쓰려면 `--video` 를 붙입니다. `.env` 를 만들지 않고, 잠근 글을 끝에 찍습니다.

   ```bash
   ./setup.sh --apply --email <메일> --seal seal.pem
   ```
3. 찍힌 글을 `BEGIN CMS` 와 `END CMS` 줄까지 서버의 `sealed.pem` 에 옮겨 풀고, 다 쓴 것을 지웁니다.

   ```bash
   openssl cms -decrypt -inform PEM -inkey seal.key -in sealed.pem | sudo tee -a deploy/oci/.env >/dev/null
   rm seal.key seal.pem sealed.pem
   ```

CloudShell 은 20~30분 동안 키를 누르지 않으면 끊깁니다. 화면에 글이 나오는 것은 누른 것으로 치지 않으니 기다리는 동안 가끔 Enter 를 누르세요. 끊겼으면 같은 명령을 다시 돌리면 됩니다. 잠근 글을 옮기기 전에 끊겼으면 `--new-key` 를 붙여 열쇠를 새로 만드세요.

### GPU 한도

계정마다 켤 수 있는 GPU 수가 정해져 있습니다. `ml.g6.xlarge` 의 기본값은 1대이지만 새 계정은 0대일 수 있습니다. 0대이면 스크립트가 아무것도 만들지 않고 신청 명령을 보여 줍니다. 적은 수는 보통 바로 승인되고, AWS 가 직접 검토하면 며칠 걸릴 수 있습니다.

### 만드는 것

| 이름 | 무엇 |
| --- | --- |
| `open-pickle-media-<계정 번호>` | S3 버킷. 밖에서 볼 수 없고 넣은 것은 3~4일 뒤 지워진다 |
| `open-pickle-image` | SageMaker 비동기 엔드포인트와 모델, 켜고 끄는 알람 `-on`, `-off` |
| `open-pickle-image-server` | 그림 서버의 IAM 역할. 그 버킷에서 읽고 쓰고 자기 로그를 남긴다 |
| `open-pickle-media` | Open Pickle 서버의 IAM 사용자. 그 엔드포인트와 (`--video` 일 때) Luma Ray2 에 맡기고 상태를 보고, 그 버킷에 올리고 받고 지우는 것만 한다. 약관에 동의할 권한은 없다 |
| Luma Ray2 의 약관 동의 | `--video` 일 때만. 이 계정에서 모델을 여는 것이고 돈이 들지 않는다 |
| `open-pickle` | 예산 알림. 계정 전체가 한 달 $50 의 50%, 80%, 100% 를 쓰면 메일이 온다 |
| `/aws/sagemaker/Endpoints/open-pickle-image` | 그림 서버의 로그. 14일 뒤 지워진다 |

예산 알림은 크레딧으로 낸 돈도 셉니다. AWS 의 기본값은 크레딧을 빼고 세어, 크레딧이 남아 있는 동안에는 아무리 써도 알리지 않습니다. 알림은 메일만 보내고 쓰는 것을 막지는 않습니다.

## 바꾸기

바꿀 것을 붙여 다시 돌리면 됩니다. 적지 않은 것은 기본값으로 돌아가므로, 전에 바꾼 것도 함께 적으세요. 적지 않아도 예산 알림은 그대로 둡니다. **영상을 쓰고 있으면 아래 명령마다 `--video` 를 함께 적으세요.** 빼면 영상 권한이 없어지고 서버에 `OPEN_PICKLE_VIDEO_DAILY_COUNT=0` 을 적으라고 나옵니다.

```bash
./setup.sh --apply --keep-warm 10                       # 마지막 그림 뒤에 켜 두는 시간(분)
./setup.sh --apply --email <메일> --budget 30           # 예산
./setup.sh --apply --model <이름> --instance <GPU 종류>  # 그림 서버를 지우고 새로 만든다
./setup.sh --apply --new-key                            # 열쇠를 새로 만들고 전의 것을 지운다
./setup.sh --apply --video                              # 영상도 준비한다. Luma 의 약관에 동의한다
```

모델이나 켜 두는 시간을 바꿨으면 서버의 `OPEN_PICKLE_IMAGE_MODEL`, `OPEN_PICKLE_IMAGE_KEEP_WARM_MINUTES` 도 같게 합니다. 스크립트가 끝에 적을 줄을 보여 줍니다. 그림만 쓰다가 영상을 켤 때는 서버의 `OPEN_PICKLE_VIDEO_DAILY_COUNT=0` 을 지웁니다. 영상이 생기기 전(2026년 12월 28일 전)의 스크립트로 그림만 준비한 서버에는 이 줄이 없어, 영상 툴이 보이지만 승인하면 권한이 없다고 실패합니다(돈은 들지 않습니다). 이 줄을 직접 적거나 `--video` 로 다시 준비하세요. 그림 모델은 [vLLM-Omni](https://github.com/vllm-project/vllm-omni) 가 그림 모델로 지원하고 Hugging Face 에서 동의 없이 받을 수 있는 것이어야 합니다. 하루 상한은 서버의 [환경 변수](../../README.md#주요-환경-변수-serverenvexample)로만 바꿉니다.

## 모두 지우기

```bash
./setup.sh --delete           # 무엇을 지울지 보기
./setup.sh --delete --apply
```

서버의 `.env` 에 적은 AWS 줄도 지우고 `install.sh` 를 다시 실행하면 그림과 영상 툴이 사라집니다. 이미 받은 그림과 영상은 대화에 남습니다. Luma 의 약관 동의는 다른 데서도 쓸 수 있어 지우지 않습니다. 돈이 들지 않고, 거두는 명령은 `--delete` 가 보여 줍니다.
