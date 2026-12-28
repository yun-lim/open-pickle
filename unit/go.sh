# 지금 wt-quote 의 코드를 올리고 끝날 때까지 기다려 결과를 모은다.
cd ~/.capy/work/wt-scemu
B=$(git -C ../wt-quote rev-parse origin/main); echo $B > unit/REF
git -C ../wt-quote add -N android && git -C ../wt-quote diff --binary $B -- android > unit/fix.patch
date > unit/run
git add unit .github && git commit -q -m "chore(scratch): 화면 시험을 다시 돌린다" && git push -q origin HEAD:refs/heads/capy/single-chat-emulator
H=$(git rev-parse HEAD); R="--repo yun-lim/open-pickle"
for _ in $(seq 20); do ID=$(gh run list $R --commit $H --json databaseId -q '.[0].databaseId'); [ -n "$ID" ] && break; sleep 5; done
echo "run $ID"; gh run watch $ID $R --interval 20 > /dev/null 2>&1
gh run view $ID $R --json jobs -q '.jobs[]|[.databaseId,.name,.conclusion]|@tsv' | while read j name end; do sleep 1;
  echo "=== $name $end"
  gh api repos/yun-lim/open-pickle/actions/jobs/$j/logs | sed 's/^[^ ]* //' | grep -v 'grep -' | grep -E -A4 '^(RED|TOTAL|TIME|e: |[0-9]+:|\* What went wrong)|AssertionError: \(' > /tmp/unit-$name.txt
  grep -E '^(RED|TOTAL|e: )|went wrong|^>|AssertionError: \(' /tmp/unit-$name.txt | cut -c1-1400
done
