#!/usr/bin/env bash
# go.sh <커밋> [묶음…]. main 의 그 커밋으로 전체 실행 두 개(single-emulator, joined)를 시작한다. 묶음을 적으면 single-emulator 의 그 묶음만 돌린다. 결과는 collect.sh 로 모은다.
set -euo pipefail; cd "$(dirname "$0")/.."; git fetch -q
F="$(git rev-parse --verify "${1:?커밋을 적는다}^{commit}")"; shift
ALL="chat approvals cards notices handover sheets voice finish quote waits restarts answers stopping papers find"
# 아직 main 에 없는 기능은 그 코드가 든 커밋에서만 돌린다.
git cat-file -e "$F:server/app/tools/browser_login.py" 2>/dev/null && ALL="$ALL logins"; git cat-file -e "$F:server/app/cards.py" 2>/dev/null && ALL="$ALL plain"
PICK="${*:-$ALL}"
for g in $PICK; do case " $ALL " in *" $g "*) ;; *) echo "없는 묶음: $g"; exit 1 ;; esac; done
git merge-base --is-ancestor "$F" origin/main || { echo "main 에 없는 커밋: $F"; exit 1; }
[ -z "$(git status --short -- android server)" ] || { echo "android 나 server 가 바뀌어 있다"; exit 1; }
git log -1 --format='시험할 커밋: %H %s' "$F"; git log --oneline --merges -12 "$F" | cat
echo '3번의 알림 시험과 다른 곳(있으면 먼저 가져온다):'; git diff --stat HEAD origin/capy/ntf-tap-emulator -- tap-emu ':!tap-emu/*.patch' ':!tap-emu/.gitignore' | cat
echo "$F" > single-emu/REF; : > single-emu/fix.patch; { python3 -c 'import json,sys;print(json.dumps(sys.argv[1:]))' $PICK; date +%FT%T; } > single-emu/GROUPS
[ $# -gt 0 ] || { [ "$(cat joined/REF)" = "$F" ] && echo "joined 는 이미 이 커밋으로 돌렸다"; echo "$F" > joined/REF; grep -o '{name: [a-z-]*, api: [0-9]*' .github/workflows/joined.yml; }
echo "묶음: $PICK"
git add single-emu joined && git commit -q -m "chore(scratch): main ${F:0:7} 를 돌린다 ($([ $# -gt 0 ] && echo "$PICK" || echo 전체))" && git push -q origin HEAD:refs/heads/capy/single-chat-emulator; sleep 10
gh run list --repo yun-lim/open-pickle --commit "$(git rev-parse HEAD)" --json databaseId,name,status -q '.[]|[.databaseId,.name,.status]|@tsv'
