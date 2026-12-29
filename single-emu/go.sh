#!/usr/bin/env bash
# go.sh <커밋> [묶음…]. main 의 그 커밋으로 전체 실행 두 개(single-emulator, joined)를 시작한다. 묶음을 적으면 그 묶음만 돌린다. 결과는 collect.sh 로 모은다.
set -euo pipefail; cd "$(dirname "$0")/.."; git fetch -q
F="$(git rev-parse --verify "${1:?커밋을 적는다}^{commit}")"; shift
ALL="chat approvals cards notices handover sheets closing race voice finish quote waits restarts answers stopping papers find"
JOINED="$(python3 -c "import json;print(*[x['name'] for x in json.load(open('joined/all.json'))])")"
# 아직 main 에 없는 기능은 그 코드가 든 커밋에서만 돌린다.
git cat-file -e "$F:server/app/tools/browser_login.py" 2>/dev/null && ALL="$ALL logins"; git cat-file -e "$F:server/app/cards.py" 2>/dev/null && ALL="$ALL plain"
git grep -q "직접 확인을 기다리는 일이 있습니다" "$F" -- android/app/src/main/java/com/openpickle/app/ui/SheetComponents.kt && ALL="$ALL behind"
U=android/app/src/main/java/com/openpickle/app/ui
has() { git grep -q "$1" "$F" -- "$2" && ALL="$ALL $3"; true; }
has settle_unsure server/app/settling.py unsure; has IMPROVE server/app/improvements.py improve; has PageFiles server/app/tools/browser_files.py webfiles; has SEND_AGAIN server/app/tools/browser_handover.py resend
has 'private val expected: MutableState' $U/HandoverSession.kt turn; has NEW_CARD_GUARD_MS $U/ChatComponents.kt twice; has DoneSteps $U/LiveBubble.kt steady; has 'uploads.remove' $U/ChatScreen.kt clip; has WIDE_MIN_DP $U/BrowserHandover.kt wide; has LOW_MAX_DP $U/SheetComponents.kt low; has VaultUsesState $U/VaultUsesSheet.kt vault; has RecordFormat $U/ConversationSheet.kt settings; has RecordFormat $U/ConversationSheet.kt exporting
# 규칙은 서버와 화면이 다른 PR 이라 둘 다 든 커밋에서만 돌린다.
git cat-file -e "$F:server/app/tools/rules.py" 2>/dev/null && git cat-file -e "$F:$U/RuleSheet.kt" 2>/dev/null && ALL="$ALL rules"
ONE=""; TWO=""
for g in ${*:-$ALL $JOINED}; do case " $ALL " in *" $g "*) ONE="$ONE $g"; continue ;; esac; case " $JOINED " in *" $g "*) TWO="$TWO $g" ;; *) echo "없는 묶음: $g"; exit 1 ;; esac; done
# BRANCH=1 이면 아직 main 에 없는 PR 브랜치에서 적은 묶음만 돌린다.
[ -n "${BRANCH:-}" ] && [ $# -gt 0 ] || git merge-base --is-ancestor "$F" origin/main || { echo "main 에 없는 커밋: $F"; exit 1; }
git merge-base --is-ancestor 14937bce "$F" || { echo "설정 화면(#198)이 없는 커밋은 이 시험으로 볼 수 없다: $F"; exit 1; }
[ -z "$(git status --short -- android server)" ] || { echo "android 나 server 가 바뀌어 있다"; exit 1; }
git log -1 --format='시험할 커밋: %H %s' "$F"; git log --oneline --merges -12 "$F" | cat
echo '3번의 알림 시험과 다른 곳(있으면 먼저 가져온다):'; git diff --stat HEAD origin/capy/ntf-tap-emulator -- tap-emu ':!tap-emu/*.patch' ':!tap-emu/.gitignore' | cat
# FIX=<파일> 이면 앱에 그 고침을 넣어 돌린다(캡처를 막은 화면의 그림을 찍을 때). 적지 않으면 커밋 그대로다.
if [ -n "${FIX:-}" ]; then cp "$FIX" single-emu/fix.patch; else : > single-emu/fix.patch; fi
[ -z "$ONE" ] || { echo "$F" > single-emu/REF; { python3 -c 'import json,sys;print(json.dumps(sys.argv[1:]))' $ONE; date +%FT%T; } > single-emu/GROUPS; }
[ -z "$TWO" ] || { echo "$F" > joined/REF; { echo $TWO; date +%FT%T; } > joined/GROUPS; }
echo "묶음:$ONE /$TWO"
git add single-emu joined && git commit -q -m "chore(scratch): main ${F:0:7} 를 돌린다 ($([ $# -gt 0 ] && echo "$*" || echo 전체))" && git push -q origin HEAD:refs/heads/capy/single-chat-emulator; sleep 10
gh run list --repo yun-lim/open-pickle --commit "$(git rev-parse HEAD)" --json databaseId,name,status -q '.[]|[.databaseId,.name,.status]|@tsv'
