#!/usr/bin/env bash
# 매일 한국 시각 새벽 4시에 백업하고 임시 DB 에 복원해 보도록 cron 에 건다. install.sh 가 부른다.
# 이미 건 것이 있으면 손으로 건 것이든 꺼 둔 것이든 그대로 둔다.
set -euo pipefail
cd "$(dirname "$0")"

file=/etc/cron.d/open-pickle-backup
log=/var/log/open-pickle-backup.log
# 저장소 폴더에 쓸 수 있는 계정이 root 권한을 얻지 못하게, cron 은 root 만 고칠 수 있는 복사본을 돌린다.
lib=/usr/local/lib/open-pickle

if [ "$(id -u)" -ne 0 ]; then
  echo "매일 백업은 root 만 걸 수 있습니다. 걸려면 sudo $PWD/daily-backup.sh 를 실행하세요." >&2
  exit 1
fi

copy_scripts() {
  install -d -m 755 -o root -g root "$lib"
  install -m 755 -o root -g root backup.sh restore.sh "$lib"
}

if [ -e "$file" ]; then
  if grep -q "$lib/" "$file"; then
    copy_scripts
  fi
  if grep -q '^[^#]*backup\.sh' "$file"; then
    echo "매일 백업이 걸려 있습니다: $file"
  else
    echo "매일 백업이 꺼져 있습니다. 다시 켜려면 $file 에서 줄 앞의 # 을 지우세요."
  fi
  exit
fi

found="$(grep -RlE '^[^#]*(open-?pickle-backup|(open-?pickle|deploy/oci).*backup\.sh)' \
  /etc/crontab /etc/cron.* /var/spool/cron /etc/systemd/system 2>/dev/null || true)"
if [ -n "$found" ]; then
  echo "매일 백업이 이미 걸려 있어 그대로 둡니다: ${found//$'\n'/, }"
  exit
fi

if ! command -v cron >/dev/null && ! command -v crond >/dev/null; then
  echo "cron 이 없어 매일 백업을 걸지 못했습니다. 'sudo apt install cron' 뒤에 sudo $PWD/daily-backup.sh 를 실행하세요." >&2
  exit 1
fi

copy_scripts
install -m 644 /dev/stdin "$file" <<CRON
# Open Pickle: 매일 한국 시각 새벽 4시(아래는 이 서버의 시각)에 백업하고 임시 DB 에 복원해 본다.
# 시각과 BACKUP_DIR, RETENTION_DAYS, KEEP_LAST 는 여기서 고친다. install.sh 는 이 파일이 있으면 바꾸지 않는다.
# 끄려면 backup.sh 줄 앞에 # 을 붙인다. 파일을 지우면 다음 install.sh 가 다시 건다.
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
$(date -d 'TZ="Asia/Seoul" 04:00' '+%-M %-H') * * * root umask 077; $lib/backup.sh >> $log 2>&1
CRON
echo "매일 백업을 걸었습니다: $file (기록은 $log)"
