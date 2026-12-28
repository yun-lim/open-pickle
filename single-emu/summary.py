"""묶음마다 results.json 을 모아 표 하나로 만든다. 끝까지 돌지 않은 묶음도 드러낸다."""
import json, os, sys
GROUPS = dict(chat="채팅", approvals="승인 카드", cards="승인 알림", notices="알림", handover="넘겨받기", sheets="기억·볼트·스케줄", voice="받아쓰기", quote="인용과 답장", waits="승인 카드의 시간", restarts="카드가 있을 때 껐다 켜기", answers="카드가 있을 때 답 알림", stopping="멈추기와 맡긴 일", papers="워드와 파워포인트", closing="닫히는 시트", race="시트 여닫기 100번", logins="로그인 저장 카드", plain="쉬운 말 승인 카드", behind="덮인 채팅의 알림", unsure="됐음과 안 됐음", improve="개선 요청", webfiles="웹에서 받은 파일", resend="다시 보내기 창", steady="멈추기 단추의 자리", clip="영상 올리기와 빼기", rules="규칙", find="지난 글 찾기", **{"close-now": "닫히는 시트(고치기 전)", "close-fixed": "닫히는 시트(고친 뒤)"}, finish="끝내고 닫기·돌리기·서버 바꾸기", **{"race-now": "시트 여닫기(고치기 전)", "race-fixed": "시트 여닫기(고친 뒤)"})
root, lines, fails = sys.argv[1], ["| 묶음 | 확인 | 실패 | 끝까지 | 크래시 | 로그에 비밀값 |", "|---|---|---|---|---|---|"], []
read = lambda p: open(p, encoding="utf8", errors="ignore").read() if os.path.exists(p) else ""
for g, name in GROUPS.items():
    d = f"{root}/full-{g}"; rows = json.loads(read(f"{d}/results.json") or "[]"); bad = [r for r in rows if not r["ok"]]
    if g == "chat":
        done = "exit 0" in read(f"{d}/smoke/run.log"); rows.append(0); 
        if not done: bad.append(dict(check="chat_ui_smoke.py", note=read(f"{d}/smoke/run.log")[-600:]))
    lines.append(f"| {name} | {len(rows)} | {len(bad)} | {'예' if 'TOTAL ' in read(f'{d}/run.log') else '아니요'} | {'있음' if (read(f'{d}/crash.txt') + read(f'{d}/smoke/crash.txt')).count('com.openpickle.app') else '없음'} | {read(f'{d}/token-in-log.txt').strip() or '?'} |")
    fails += [f"- **{name}** {r['check']}: `{str(r['note'])[:500]}`" for r in bad]
print("\n".join([f"시험한 커밋: {read('single-emu/REF').strip()}", "", *lines, "", *(fails or ["실패 없음"])]))
