#!/usr/bin/env bash
# go.sh <커밋>. main 의 그 커밋으로 전체 실행 두 개(single-emulator, joined)를 시작한다. 결과는 collect.sh 로 모은다.
set -euo pipefail; cd "$(dirname "$0")/.."; git fetch -q
F="$(git rev-parse --verify "${1:?커밋을 적는다}^{commit}")"
git merge-base --is-ancestor "$F" origin/main || { echo "main 에 없는 커밋: $F"; exit 1; }
git log -1 --format='시험할 커밋: %H %s' "$F"; git log --oneline --merges -12 "$F" | cat
[ "$(cat single-emu/REF joined/REF | sort -u)" = "$F" ] && { echo "이미 이 커밋으로 돌렸다"; exit 1; }
echo '3번의 알림 시험과 다른 곳(있으면 먼저 가져온다):'; git diff --stat HEAD origin/capy/ntf-tap-emulator -- tap-emu ':!tap-emu/*.patch' ':!tap-emu/.gitignore' | cat
echo "$F" > single-emu/REF; echo "$F" > joined/REF; : > single-emu/fix.patch
grep 'matrix: {group' .github/workflows/single-emulator.yml; grep -o '{name: [a-z-]*, api: [0-9]*' .github/workflows/joined.yml
git add single-emu joined && git commit -q -m "chore(scratch): main ${F:0:7} 전체를 돌린다" && git push -q origin HEAD:refs/heads/capy/single-chat-emulator; sleep 10
gh run list --repo yun-lim/open-pickle --commit "$(git rev-parse HEAD)" --json databaseId,name,status -q '.[]|[.databaseId,.name,.status]|@tsv'
