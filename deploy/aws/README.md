# AWS 에 그림 만들기 준비하기

채팅에서 "배너 그려 줘", "이 사진 배경을 바꿔 줘" 라고 하면 본인의 AWS 계정에 올린 그림 모델이 그립니다. 이 폴더의 `setup.sh` 가 필요한 것을 모두 만들고, 모두 지웁니다. 준비하지 않으면 그림 툴이 없고, 부탁하면 아직 연결되지 않았다고 답합니다.

- **모델**: [FLUX.2 [klein] 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B). 새로 그리기와 사진 고치기를 함께 합니다. 라이선스는 Apache 2.0 입니다.
- **어디서 도나**: SageMaker 의 `ml.g6.xlarge` 한 대, 오리건(`us-west-2`). 쓰지 않으면 0대입니다.
- **AWS 로 나가는 것**: 그림의 설명과 고칠 사진입니다. 본인 계정의 S3 버킷에 잠시 놓였다가 그림을 받으면 지워지고, 남은 것도 3일 뒤 지워집니다. 대화의 다른 내용은 보내지 않습니다.

## 시간과 돈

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

## 준비

1. [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) 를 설치하고 관리자 권한으로 임시 로그인합니다. `aws login` 이면 브라우저로 로그인하고 긴 열쇠를 만들지 않습니다.
2. 무엇을 만들고 얼마가 드는지, 계정의 GPU 한도가 되는지 봅니다. 아무것도 바꾸지 않습니다.

   ```bash
   ./setup.sh
   ```
3. 만듭니다. 그림 서버가 한 번 켜질 때까지 기다리므로 10~30분 걸립니다. 메일은 예산 알림을 받을 주소입니다.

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

도중에 끊기면 스크립트가 켜던 그림 서버를 지우고 끝냅니다. 컴퓨터가 꺼지거나 로그인이 끝나 지우지 못했으면 `./setup.sh --delete --apply` 를 돌리세요.

### GPU 한도

계정마다 켤 수 있는 GPU 수가 정해져 있습니다. `ml.g6.xlarge` 의 기본값은 1대이지만 새 계정은 0대일 수 있습니다. 0대이면 스크립트가 아무것도 만들지 않고 신청 명령을 보여 줍니다. 적은 수는 보통 바로 승인되고, AWS 가 직접 검토하면 며칠 걸릴 수 있습니다.

### 만드는 것

| 이름 | 무엇 |
| --- | --- |
| `open-pickle-media-<계정 번호>` | S3 버킷. 밖에서 볼 수 없고 3일 뒤 지워진다 |
| `open-pickle-image` | SageMaker 비동기 엔드포인트와 모델, 켜고 끄는 알람 `-on`, `-off` |
| `open-pickle-image-server` | 그림 서버의 IAM 역할. 그 버킷에서 읽고 쓰고 자기 로그를 남긴다 |
| `open-pickle-media` | Open Pickle 서버의 IAM 사용자. 그 엔드포인트에 맡기고 상태를 보고, 그 버킷에 올리고 받고 지우는 것만 한다 |
| `open-pickle` | 예산 알림. 계정 전체가 한 달 $50 의 50%, 80%, 100% 를 쓰면 메일이 온다 |
| `/aws/sagemaker/Endpoints/open-pickle-image` | 그림 서버의 로그. 14일 뒤 지워진다 |

예산 알림은 크레딧으로 낸 돈도 셉니다. AWS 의 기본값은 크레딧을 빼고 세어, 크레딧이 남아 있는 동안에는 아무리 써도 알리지 않습니다. 알림은 메일만 보내고 쓰는 것을 막지는 않습니다.

## 바꾸기

바꿀 것을 붙여 다시 돌리면 됩니다. 적지 않은 것은 기본값으로 돌아가므로, 전에 바꾼 것도 함께 적으세요. 적지 않아도 예산 알림은 그대로 둡니다.

```bash
./setup.sh --apply --keep-warm 10                       # 마지막 그림 뒤에 켜 두는 시간(분)
./setup.sh --apply --email <메일> --budget 30           # 예산
./setup.sh --apply --model <이름> --instance <GPU 종류>  # 그림 서버를 지우고 새로 만든다
./setup.sh --apply --new-key                            # 열쇠를 새로 만들고 전의 것을 지운다
```

모델이나 켜 두는 시간을 바꿨으면 서버의 `OPEN_PICKLE_IMAGE_MODEL`, `OPEN_PICKLE_IMAGE_KEEP_WARM_MINUTES` 도 같게 합니다. 스크립트가 끝에 적을 줄을 보여 줍니다. 모델은 [vLLM-Omni](https://github.com/vllm-project/vllm-omni) 가 그림 모델로 지원하고 Hugging Face 에서 동의 없이 받을 수 있는 것이어야 합니다. 하루 상한은 서버의 [환경 변수](../../README.md#주요-환경-변수-serverenvexample)로만 바꿉니다.

## 모두 지우기

```bash
./setup.sh --delete           # 무엇을 지울지 보기
./setup.sh --delete --apply
```

서버의 `.env` 에 적은 AWS 줄도 지우고 `install.sh` 를 다시 실행하면 그림 툴이 사라집니다. 이미 받은 그림은 대화에 남습니다.
