#!/usr/bin/env bash
# 그림과 영상 만들기에 쓸 AWS 를 준비하거나 모두 지운다. --apply 가 없으면 무엇을 하고 얼마가 드는지만 보여 준다.
set -euo pipefail
cd "$(dirname "$0")"
export AWS_REGION=us-west-2 AWS_DEFAULT_REGION=us-west-2 AWS_PAGER=""

usage() {
  cat <<'TEXT'
사용법: ./setup.sh [--apply] [선택]          만들거나 바꾼다
        ./setup.sh --delete [--apply]        만든 것을 모두 지운다

--apply 가 없으면 보여 주기만 한다. 다시 돌려도 되고, 바뀐 것만 고친다.

  --email <주소>       예산 알림을 받을 메일. 처음 만들 때 필요하다
  --budget <달러>      한 달 예산. 50%, 80%, 100% 를 쓰면 메일이 온다 (기본 50)
  --keep-warm <분>     마지막 그림 뒤에 그림 서버를 켜 두는 시간 (기본 15)
  --model <이름>       Hugging Face 의 모델 (기본 black-forest-labs/FLUX.2-klein-4B)
  --instance <종류>    GPU 종류 (기본 ml.g6.xlarge)
  --video              영상도 준비하고, 영상 모델(Luma Ray2)의 사용 약관에 동의한다. 적지 않으면 그림만 준비한다
  --new-key            서버가 쓰는 열쇠를 새로 만들고 전의 것을 지운다
  --seal <인증서>      .env 를 만들지 않고, 그 인증서의 열쇠로만 풀 수 있게 잠가 화면에 찍는다 (README)
TEXT
}

die() {
  echo "$*" >&2
  exit 1
}

apply='' delete='' new_key='' with_video='' email='' seal=''
budget=50
keep_warm=15
model=black-forest-labs/FLUX.2-klein-4B
instance=ml.g6.xlarge
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) apply=1 ;;
    --delete) delete=1 ;;
    --new-key) new_key=1 ;;
    --video) with_video=1 ;;
    --help) usage; exit ;;
    --email | --budget | --keep-warm | --model | --instance | --seal)
      [ $# -ge 2 ] || die "$1 의 값이 없습니다"
      case "$1" in
        --email) email=$2 ;;
        --budget) budget=$2 ;;
        --keep-warm) keep_warm=$2 ;;
        --model) model=$2 ;;
        --instance) instance=$2 ;;
        --seal) seal=$2 ;;
      esac
      shift
      ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done
[[ $budget =~ ^[1-9][0-9]*$ ]] || die "--budget 은 1 이상의 정수여야 합니다"
[[ $keep_warm =~ ^[1-9][0-9]*$ ]] || die "--keep-warm 은 1 이상의 정수여야 합니다"
[[ $model =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "--model 은 '만든 곳/이름' 이어야 합니다"
[[ $instance =~ ^ml\.[a-z0-9.-]+$ ]] || die "--instance 는 ml.g6.xlarge 같은 이름이어야 합니다"
[[ -z $email || ($email == ?*@?* && $email != *[[:space:]\"\\]*) ]] || die "--email 이 메일 주소가 아닙니다"
[ -z "$seal" ] || openssl x509 -in "$seal" -noout || die "--seal 은 openssl 로 만든 인증서 파일이어야 합니다"

endpoint=open-pickle-image
role=open-pickle-image-server
user=open-pickle-media
budget_name=open-pickle
logs=/aws/sagemaker/Endpoints/$endpoint
video_model=luma.ray-v2:0
container=763104351884.dkr.ecr.$AWS_REGION.amazonaws.com/vllm:omni-sagemaker-cuda-v1.10
scaling=(
  --service-namespace sagemaker
  --resource-id "endpoint/$endpoint/variant/main"
  --scalable-dimension sagemaker:variant:DesiredInstanceCount
)

# 목록에서 골라 낸 이름. 없으면 빈 글이다.
names() {
  local found
  found=$(aws "$@" --output text) || return
  [ "$found" = None ] || echo "$found"
}

# ---- 보여 주기 ----

show_cost() {
  local price
  case "$instance" in
    ml.g6.xlarge) price=1.1267 ;;
    ml.g6e.xlarge) price=2.6054 ;;
    *)
      echo "  $instance 의 시간당 요금은 https://aws.amazon.com/sagemaker/ai/pricing/ 에서 확인하세요"
      return
      ;;
  esac
  awk -v price=$price -v warm="$keep_warm" 'BEGIN {
    printf "  GPU 는 켜져 있을 때만 시간당 $%.4f 입니다. 꺼져 있으면 0원입니다\n", price
    printf "  한 번 켜서 한 장 그리면 켜는 데 약 10분, 그린 뒤 %d분이라 약 $%.2f 입니다\n", warm, price * (10 + warm) / 60
    printf "  서버의 하루 상한(기본 120분)을 날마다 다 쓰면 하루 $%.2f, 30일 $%.2f 입니다\n", price * 2, price * 60
  }'
  echo "  이 스크립트도 그림 서버를 처음 만들 때 한 번 켭니다"
  [ -z "$with_video" ] || echo "  영상은 만들 때만 1초에 \$0.75(540p)나 \$1.50(720p)입니다. 5초 540p 하나가 \$3.75 이고, 서버는 기본으로 한 달 \$40 까지만 씁니다"
  echo "  S3, 로그, 알람 두 개는 모두 더해 한 달에 1달러가 안 됩니다"
}

# 한도의 번호와 값. 신청한 적이 없는 한도는 기본값 목록에만 있다.
gpu_quota() {
  local list found
  for list in list-service-quotas list-aws-default-service-quotas; do
    found=$(names service-quotas $list --service-code sagemaker \
      --query "Quotas[?QuotaName=='$instance for endpoint usage'].[QuotaCode,Value]" 2>/dev/null) || return 0
    [ -z "$found" ] || { echo "$found"; return; }
  done
}

show_quota() {
  local code value
  read -r code value <<<"$(gpu_quota)"
  case "$value" in
    '') echo "  확인하지 못했습니다. AWS 에 로그인했는지 보세요" ;;
    0 | 0.0)
      echo "  $instance 를 한 대도 켤 수 없는 계정입니다. 아래로 1대를 신청하세요"
      echo "  적은 수는 보통 저절로 승인되지만 AWS 가 사람을 거치면 며칠 걸릴 수 있습니다"
      echo "  aws service-quotas request-service-quota-increase --region $AWS_REGION --service-code sagemaker --quota-code $code --desired-value 1"
      return 1
      ;;
    *) echo "  $instance ${value%.0}대까지 켤 수 있습니다" ;;
  esac
}

show_plan() {
  local key_goes="$PWD/.env 에 적는다" video='준비하지 않는다. 쓰려면 --video 를 붙인다'
  [ -z "$seal" ] || key_goes="$seal 로 잠가 화면에 찍는다"
  [ -z "$with_video" ] || video="Bedrock 의 Luma Ray2. 이 계정으로 사용 약관에 동의한다: https://aws.amazon.com/legal/bedrock/third-party-models/"
  cat <<TEXT
만들 것 ($AWS_REGION)
  S3 버킷      open-pickle-media-<계정 번호>: 맡긴 사진과 만든 그림, 영상을 잠시 둔다. 모두 3~4일 뒤 지워진다. 그림은 서버가 받고 바로 지운다
  그림 서버    $endpoint: $instance 에 $model
  켜고 끄기    그림을 맡기면 1대를 켜고, 마지막 그림 $keep_warm분 뒤 0대로 줄인다
  영상 모델    $video
  IAM 역할     $role: 그림 서버가 그 버킷과 자기 로그만 쓴다
  IAM 사용자   $user: Open Pickle 서버가 그림과 영상을 맡기고 받기만 한다. 열쇠는 $key_goes
  예산 알림    $budget_name: 계정 전체가 한 달 \$$budget 의 50%, 80%, 100% 를 쓰면 메일을 보낸다. 크레딧으로 낸 것도 센다
  로그         $logs: 14일 뒤 지워진다

들 수 있는 돈
$(show_cost)

GPU 한도
TEXT
}

# ---- 만들기 ----

make_bucket() {
  echo "S3 버킷"
  local found
  found=$(names s3api list-buckets --query "Buckets[?Name=='$bucket'].Name")
  if [ -z "$found" ]; then
    aws s3api create-bucket --bucket "$bucket" \
      --create-bucket-configuration "LocationConstraint=$AWS_REGION" >/dev/null
  fi
  aws s3api put-public-access-block --bucket "$bucket" --expected-bucket-owner "$account" \
    --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-lifecycle-configuration --bucket "$bucket" --expected-bucket-owner "$account" \
    --lifecycle-configuration '{"Rules": [{
      "ID": "expire", "Status": "Enabled", "Filter": {"Prefix": ""},
      "Expiration": {"Days": 3}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}
    }]}' >/dev/null
}

make_budget() {
  [ -n "$email" ] || return 0
  echo "예산 알림"
  local percent alerts=''
  for percent in 50 80 100; do
    alerts+="${alerts:+,}{
      \"Notification\": {\"NotificationType\": \"ACTUAL\", \"ComparisonOperator\": \"GREATER_THAN\",
        \"Threshold\": $percent, \"ThresholdType\": \"PERCENTAGE\"},
      \"Subscribers\": [{\"SubscriptionType\": \"EMAIL\", \"Address\": \"$email\"}]
    }"
  done
  drop_budget
  # 크레딧을 빼고 세면 크레딧이 남아 있는 동안 쓴 돈이 늘 0 이라 알림이 오지 않는다.
  aws budgets create-budget --account-id "$account" --budget "{
    \"BudgetName\": \"$budget_name\", \"BudgetType\": \"COST\", \"TimeUnit\": \"MONTHLY\",
    \"BudgetLimit\": {\"Amount\": \"$budget\", \"Unit\": \"USD\"},
    \"CostTypes\": {\"IncludeCredit\": false, \"IncludeRefund\": false}
  }" --notifications-with-subscribers "[$alerts]"
}

# 다른 회사의 모델은 계정에서 한 번 약관에 동의해야 열린다. 서버의 IAM 사용자에게는 동의할 권한을 주지 않는다.
open_video_model() {
  [ -n "$with_video" ] || return 0
  echo "영상 모델"
  local offer left=12 instead="그림만 쓰려면 --video 를 빼세요"
  [ "$(video_access)" != AVAILABLE ] || return 0
  offer=$(names bedrock list-foundation-model-agreement-offers --model-id "$video_model" --query 'offers[0].offerToken') &&
    aws bedrock create-foundation-model-agreement --model-id "$video_model" --offer-token "$offer" >/dev/null ||
    die "영상 모델의 약관에 동의하지 못했습니다. $instead"
  until [ "$(video_access)" = AVAILABLE ]; do
    left=$((left - 1))
    [ "$left" -gt 0 ] || die "약관에 동의했지만 영상 모델이 아직 열리지 않았습니다. 15분쯤 뒤 다시 돌리세요. $instead"
    sleep 10
  done
}

video_access() {
  names bedrock get-foundation-model-availability --model-id "$video_model" --query agreementAvailability.status
}

# 방금 만든 IAM 역할이 AWS 에 퍼질 때까지 2분쯤 다시 한다.
make_model() {
  local left=12
  until aws sagemaker create-model --model-name "$1" \
    --execution-role-arn "arn:aws:iam::$account:role/$role" \
    --primary-container "{\"Image\": \"$container\", \"Environment\": {\"SM_VLLM_MODEL\": \"$model\"}}" >/dev/null; do
    left=$((left - 1))
    [ "$left" -gt 0 ] || return 1
    echo "  10초 뒤 다시 합니다"
    sleep 10
  done
}

make_role() {
  echo "IAM 역할"
  local found trust
  trust="{\"Version\": \"2012-10-17\", \"Statement\": [{
    \"Effect\": \"Allow\", \"Action\": \"sts:AssumeRole\",
    \"Principal\": {\"Service\": \"sagemaker.amazonaws.com\"},
    \"Condition\": {\"ArnLike\": {\"aws:SourceArn\": \"arn:aws:sagemaker:$AWS_REGION:$account:*\"}}
  }]}"
  found=$(names iam list-roles --query "Roles[?RoleName=='$role'].RoleName")
  if [ -z "$found" ]; then
    aws iam create-role --role-name "$role" --assume-role-policy-document "$trust" >/dev/null
    aws iam wait role-exists --role-name "$role"
  fi
  # 로그인 토큰과 지표에는 대상을 좁히는 방법이 없다.
  aws iam put-role-policy --role-name "$role" --policy-name image-server --policy-document "{
    \"Version\": \"2012-10-17\", \"Statement\": [
      {\"Effect\": \"Allow\", \"Action\": \"s3:GetObject\", \"Resource\": \"arn:aws:s3:::$bucket/in/*\"},
      {\"Effect\": \"Allow\", \"Action\": [\"s3:PutObject\", \"s3:AbortMultipartUpload\"],
        \"Resource\": [\"arn:aws:s3:::$bucket/out/*\", \"arn:aws:s3:::$bucket/failed/*\"]},
      {\"Effect\": \"Allow\", \"Action\": [\"ecr:GetAuthorizationToken\", \"cloudwatch:PutMetricData\"], \"Resource\": \"*\"},
      {\"Effect\": \"Allow\",
        \"Action\": [\"ecr:BatchCheckLayerAvailability\", \"ecr:GetDownloadUrlForLayer\", \"ecr:BatchGetImage\"],
        \"Resource\": \"arn:aws:ecr:$AWS_REGION:763104351884:repository/vllm\"},
      {\"Effect\": \"Allow\",
        \"Action\": [\"logs:CreateLogGroup\", \"logs:CreateLogStream\", \"logs:DescribeLogStreams\", \"logs:PutLogEvents\"],
        \"Resource\": \"arn:aws:logs:$AWS_REGION:$account:log-group:$logs*\"}
    ]
  }"
}

# 이름에 내용의 번호를 붙여, 모델이나 GPU 를 바꿨을 때만 새로 만든다.
make_image_server() {
  local name found config=''
  name=$endpoint-$(printf '%s ' "$container" "$model" "$instance" | cksum | cut -d' ' -f1)
  found=$(names logs describe-log-groups --log-group-name-prefix "$logs" --query 'logGroups[].logGroupName')
  if [ -z "$found" ]; then
    aws logs create-log-group --log-group-name "$logs"
  fi
  aws logs put-retention-policy --log-group-name "$logs" --retention-in-days 14

  found=$(find_endpoint)
  if [ -n "$found" ] && [ "$found" != Failed ] && [ "$found" != Deleting ]; then
    config=$(names sagemaker describe-endpoint --endpoint-name "$endpoint" --query EndpointConfigName)
  fi
  trap turn_off EXIT
  if [ "$config" = "$name" ]; then
    echo "그림 서버는 전에 만든 것을 그대로 씁니다"
  else
    drop_image_server
    echo "그림 서버를 켭니다. 약 10분 걸리고 길면 30분입니다"
    make_model "$name"
    aws sagemaker create-endpoint-config --endpoint-config-name "$name" \
      --production-variants "[{
        \"VariantName\": \"main\", \"ModelName\": \"$name\", \"InstanceType\": \"$instance\", \"InitialInstanceCount\": 1,
        \"ContainerStartupHealthCheckTimeoutInSeconds\": 1800,
        \"InferenceAmiVersion\": \"al2023-ami-sagemaker-inference-gpu-4-1\"
      }]" \
      --async-inference-config "{
        \"OutputConfig\": {\"S3OutputPath\": \"s3://$bucket/out/\", \"S3FailurePath\": \"s3://$bucket/failed/\"},
        \"ClientConfig\": {\"MaxConcurrentInvocationsPerInstance\": 1}
      }" >/dev/null
    aws sagemaker create-endpoint --endpoint-name "$endpoint" --endpoint-config-name "$name" >/dev/null
  fi
  wait_until_on

  echo "켜고 끄기"
  aws application-autoscaling register-scalable-target "${scaling[@]}" --min-capacity 0 --max-capacity 1 >/dev/null
  # 지표가 끊겨도 켜진 채 남지 않게, 없는 값은 할 일이 없는 것으로 본다.
  scale_when off 0 MetricIntervalUpperBound --metric-name ApproximateBacklogSize --statistic Maximum \
    --comparison-operator LessThanThreshold --threshold 1 \
    --evaluation-periods "$keep_warm" --treat-missing-data breaching
  trap - EXIT
  scale_when on 1 MetricIntervalLowerBound --metric-name HasBacklogWithoutCapacity --statistic Average \
    --comparison-operator GreaterThanThreshold --threshold 0 \
    --evaluation-periods 1 --treat-missing-data notBreaching
}

# 켜지거나 켜지 못할 때까지 30초마다 한 줄씩 적는다. 너무 오래 걸리면 AWS 가 Failed 로 끝낸다.
wait_until_on() {
  local status began=$SECONDS
  while :; do
    status=$(find_endpoint)
    case "$status" in
      InService) return ;;
      Creating | Updating | SystemUpdating) echo "  켜는 중, $(((SECONDS - began) / 60))분 지남" ;;
      *)
        names sagemaker describe-endpoint --endpoint-name "$endpoint" --query FailureReason >&2
        return 1
        ;;
    esac
    sleep 30
  done
}

# 켜고 끄기를 정하지 못한 채 끝나면 GPU 가 계속 켜져 있으므로 그림 서버를 지운다.
# 창이 닫혀 끝나는 중이면 글을 적을 수 없고 신호가 또 온다. 그래도 멈추지 않는다.
turn_off() {
  local found
  trap - EXIT
  trap '' HUP INT TERM PIPE
  set +e
  echo "끝까지 하지 못해 그림 서버를 지웁니다. 끄지 말고 기다려 주세요" >&2
  drop_image_server
  if found=$(find_endpoint) && [ -z "$found" ]; then
    echo "지웠습니다. 까닭을 고친 뒤 다시 돌리면 됩니다" >&2
  else
    echo "지우지 못했습니다. GPU 값이 계속 나갈 수 있으니 ./setup.sh --delete --apply 를 바로 돌리세요" >&2
  fi
  exit 1
}

find_endpoint() {
  names sagemaker list-endpoints --name-contains "$endpoint" \
    --query "Endpoints[?EndpointName=='$endpoint'].EndpointStatus"
}

# 조건이 되면 대수를 바꾼다: 이름, 대수, 기준에서 어느 쪽인지, 알람의 조건
scale_when() {
  local name=$endpoint-$1 count=$2 bound=$3 policy
  shift 3
  policy=$(aws application-autoscaling put-scaling-policy "${scaling[@]}" --policy-name "$name" \
    --policy-type StepScaling --step-scaling-policy-configuration "{
      \"AdjustmentType\": \"ExactCapacity\", \"Cooldown\": 60,
      \"StepAdjustments\": [{\"$bound\": 0, \"ScalingAdjustment\": $count}]
    }" --query PolicyARN --output text)
  aws cloudwatch put-metric-alarm --alarm-name "$name" --alarm-actions "$policy" \
    --namespace AWS/SageMaker --dimensions "Name=EndpointName,Value=$endpoint" --period 60 "$@"
}

make_user() {
  echo "IAM 사용자"
  local found keys key secret video=''
  found=$(names iam list-users --query "Users[?UserName=='$user'].UserName")
  if [ -z "$found" ]; then
    aws iam create-user --user-name "$user" >/dev/null
    aws iam wait user-exists --user-name "$user"
  fi
  # Bedrock 은 맡긴 사람의 권한으로 영상을 버킷에 적는다.
  [ -z "$with_video" ] || video=",
      {\"Effect\": \"Allow\", \"Action\": \"bedrock:InvokeModel\",
        \"Resource\": [\"arn:aws:bedrock:$AWS_REGION::foundation-model/$video_model\", \"arn:aws:bedrock:$AWS_REGION:$account:async-invoke/*\"]},
      {\"Effect\": \"Allow\", \"Action\": \"bedrock:GetAsyncInvoke\", \"Resource\": \"arn:aws:bedrock:$AWS_REGION:$account:async-invoke/*\"},
      {\"Effect\": \"Allow\", \"Action\": [\"s3:PutObject\", \"s3:GetObject\"], \"Resource\": \"arn:aws:s3:::$bucket/video/*\"}"
  # ListBucket 이 없으면 S3 가 아직 없는 그림에 404 대신 403 을 돌려준다.
  aws iam put-user-policy --user-name "$user" --policy-name media --policy-document "{
    \"Version\": \"2012-10-17\", \"Statement\": [
      {\"Effect\": \"Allow\", \"Action\": [\"sagemaker:DescribeEndpoint\", \"sagemaker:InvokeEndpointAsync\"],
        \"Resource\": \"arn:aws:sagemaker:$AWS_REGION:$account:endpoint/$endpoint\"},
      {\"Effect\": \"Allow\", \"Action\": \"s3:ListBucket\", \"Resource\": \"arn:aws:s3:::$bucket\"},
      {\"Effect\": \"Allow\", \"Action\": [\"s3:PutObject\", \"s3:DeleteObject\"], \"Resource\": \"arn:aws:s3:::$bucket/in/*\"},
      {\"Effect\": \"Allow\", \"Action\": [\"s3:GetObject\", \"s3:DeleteObject\"],
        \"Resource\": [\"arn:aws:s3:::$bucket/out/*\", \"arn:aws:s3:::$bucket/failed/*\"]}$video
    ]
  }"

  echo
  keys=$(names iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId')
  if [ -n "$keys" ] && [ -z "$new_key" ]; then
    echo "끝났습니다. 열쇠는 전에 만든 것을 그대로 씁니다. 잃었으면 --new-key --apply 로 새로 만드세요"
    echo "서버의 .env 에 이 값이 있는지 확인하세요"
    settings
    return
  fi
  for key in $keys; do
    aws iam delete-access-key --user-name "$user" --access-key-id "$key"
  done
  read -r key secret < <(aws iam create-access-key --user-name "$user" \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)
  if [ -n "$seal" ]; then
    echo "끝났습니다. 아래를 BEGIN 과 END 줄까지 그대로 옮겨 서버에서 푸세요. 받지 못했으면 --new-key 로 다시 만드세요"
    all_settings "$key" "$secret" | openssl cms -encrypt -aes-256-cbc -outform PEM -recip "$seal"
    return
  fi
  (
    umask 077
    rm -f .env
    all_settings "$key" "$secret" >.env
  )
  echo "끝났습니다. $PWD/.env 의 줄을 서버의 .env 에 옮겨 적고 서버를 다시 켠 뒤 이 파일은 지우세요"
}

all_settings() {
  echo "OPEN_PICKLE_AWS_ACCESS_KEY_ID=$1"
  echo "OPEN_PICKLE_AWS_SECRET_ACCESS_KEY=$2"
  settings
}

settings() {
  echo "OPEN_PICKLE_IMAGE_BUCKET=$bucket"
  echo "OPEN_PICKLE_IMAGE_MODEL=$model"
  echo "OPEN_PICKLE_IMAGE_KEEP_WARM_MINUTES=$keep_warm"
  [ -n "$with_video" ] || echo "OPEN_PICKLE_VIDEO_DAILY_COUNT=0"
}

# ---- 지우기 ----

drop_image_server() {
  local found name
  aws cloudwatch delete-alarms --alarm-names "$endpoint-on" "$endpoint-off"
  found=$(names application-autoscaling describe-scalable-targets --service-namespace sagemaker \
    --resource-ids "endpoint/$endpoint/variant/main" --query 'ScalableTargets[].ResourceId')
  if [ -n "$found" ]; then
    aws application-autoscaling deregister-scalable-target "${scaling[@]}"
  fi
  drop_endpoint
  found=$(names sagemaker list-endpoint-configs --name-contains "$endpoint-" --query 'EndpointConfigs[].EndpointConfigName')
  for name in $found; do
    aws sagemaker delete-endpoint-config --endpoint-config-name "$name"
  done
  found=$(names sagemaker list-models --name-contains "$endpoint-" --query 'Models[].ModelName')
  for name in $found; do
    aws sagemaker delete-model --model-name "$name"
  done
}

# 켜지거나 줄어드는 중에는 AWS 가 지우기를 받지 않을 수 있어, 사라질 때까지 30분쯤 다시 한다.
drop_endpoint() {
  local found left=180
  while [ "$left" -gt 0 ]; do
    found=$(find_endpoint) || return
    [ -n "$found" ] || return 0
    [ "$found" = Deleting ] || aws sagemaker delete-endpoint --endpoint-name "$endpoint" || true
    left=$((left - 1))
    sleep 10
  done
  return 1
}

drop_budget() {
  local found
  found=$(find_budget)
  if [ -n "$found" ]; then
    aws budgets delete-budget --account-id "$account" --budget-name "$budget_name"
  fi
}

find_budget() {
  names budgets describe-budgets --account-id "$account" --query "Budgets[?BudgetName=='$budget_name'].BudgetName"
}

drop_all() {
  local found name
  echo "그림 서버"
  drop_image_server
  found=$(names logs describe-log-groups --log-group-name-prefix "$logs" --query 'logGroups[].logGroupName')
  for name in $found; do
    aws logs delete-log-group --log-group-name "$name"
  done
  found=$(names iam list-users --query "Users[?UserName=='$user'].UserName")
  if [ -n "$found" ]; then
    echo "IAM 사용자"
    found=$(names iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId')
    for name in $found; do
      aws iam delete-access-key --user-name "$user" --access-key-id "$name"
    done
    found=$(names iam list-user-policies --user-name "$user" --query 'PolicyNames[]')
    for name in $found; do
      aws iam delete-user-policy --user-name "$user" --policy-name "$name"
    done
    aws iam delete-user --user-name "$user"
  fi
  found=$(names iam list-roles --query "Roles[?RoleName=='$role'].RoleName")
  if [ -n "$found" ]; then
    echo "IAM 역할"
    found=$(names iam list-role-policies --role-name "$role" --query 'PolicyNames[]')
    for name in $found; do
      aws iam delete-role-policy --role-name "$role" --policy-name "$name"
    done
    aws iam delete-role --role-name "$role"
  fi
  found=$(names s3api list-buckets --query "Buckets[?Name=='$bucket'].Name")
  if [ -n "$found" ]; then
    echo "S3 버킷"
    aws s3 rm "s3://$bucket" --recursive --quiet
    aws s3api delete-bucket --bucket "$bucket" --expected-bucket-owner "$account"
  fi
  echo "예산 알림"
  drop_budget
  rm -f .env
  echo "모두 지웠습니다. 서버의 .env 에 적은 AWS 줄도 지우세요"
}

# ---- 시작 ----

if [ -n "$delete" ]; then
  cat <<TEXT
지울 것 ($AWS_REGION)
  그림 서버 $endpoint 와 그 로그, S3 버킷 open-pickle-media-<계정 번호> 와 든 것 모두
  IAM 사용자 $user 와 그 열쇠, IAM 역할 $role, 예산 알림 $budget_name
남는 것
  영상 모델의 약관 동의. 돈이 들지 않는다. 거두려면 다른 데서 쓰지 않는지 보고 아래를 돌린다
  aws bedrock delete-foundation-model-agreement --region $AWS_REGION --model-id $video_model
TEXT
else
  show_plan
  show_quota || [ -z "$apply" ] || exit 1
fi
if [ -z "$apply" ]; then
  echo
  echo "아직 아무것도 바꾸지 않았습니다. 그대로 하려면 --apply 를 붙이세요"
  exit
fi

echo
account=$(aws sts get-caller-identity --query Account --output text)
bucket=open-pickle-media-$account
if [ -n "$delete" ]; then
  drop_all
  exit
fi
[ -n "$email" ] || [ -n "$(find_budget)" ] || die "예산 알림을 받을 메일을 --email 로 적으세요"
make_bucket
make_budget
open_video_model
make_role
make_image_server
make_user
