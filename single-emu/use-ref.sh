#!/usr/bin/env bash
# 앱과 서버를 single-emu/REF 의 커밋 그대로 바꾼다.
cd "$(dirname "$0")/.."; REF="$(cat single-emu/REF)"
git cat-file -e "$REF^{commit}" 2>/dev/null || git fetch -q origin "$REF"
rm -rf android server && git checkout -q "$REF" -- android server && echo "tested commit: $(git log -1 --format='%h %s' "$REF")" && git diff --stat "$REF" -- android server
