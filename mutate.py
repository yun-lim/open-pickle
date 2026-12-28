import pathlib, subprocess, sys, re
root = pathlib.Path(__file__).resolve().parent; which = sys.argv[1]
S = [
 ("멈추지 못한 답 되돌리기", "main.py", "                turn.stopping = False  # 멈추지 못했으므로", "                pass  # 멈추지 못했으므로"),
 ("멈추지 못한 맡긴 일 되돌리기", "jobs.py", "                job.stopping = False  # 멈추지 못했으므로", "                pass  # 멈추지 못했으므로"),
 ("옛 DB 에 칸 더하기", "postgres_store.py", "ALTER TABLE approvals ADD COLUMN IF NOT EXISTS settled TEXT;\n", ""),
 ("7일이 지난 일 빼기", "main.py", "        old = utcnow() - approval.created_at > SETTLE_WITHIN\n", "        old = False\n"),
 ("새 카드의 한 줄", "main.py", "summary=f\"{card.summary}\\n{FIRST_MAY_BE_DONE}\"", "summary=card.summary"),
 ("그 줄을 빼고 보이기", "approvals.py", "    return approval.summary.removesuffix(f\"\\n{FIRST_MAY_BE_DONE}\")", "    return approval.summary"),
 ("앞의 카드를 띄운 때부터 보기", "main.py", "shown_at = card_shown_at.set(approval.created_at)", "shown_at = card_shown_at.set(utcnow())"),
 ("확인하지 못하면 적지 않기", "main.py", "        raise CannotAskAgain from exc\n", "        raise ToolError(\"확인하지 못함\") from exc\n"),
 ("앱에 알리기", "main.py", "        if can_settle(approval, rt.tools):\n            await rt.publish(\"approval.updated\"", "        if False:\n            await rt.publish(\"approval.updated\""),
 ("읽기만 하는 일 빼기", "approvals.py", "        and not _only_reads(tools.get(approval.tool_name))\n", ""),
 ("지운 대화의 일 빼기", "approvals.py", "        and approval.summary != DELETED_TITLE\n", ""),
 ("기다리던 것 치우기", "main.py", "        if asking is None:\n            rt.approval_waiters.pop(asking_id, None)\n", "        pass\n"),
 ("모르는 채 끝난 답 저장", "main.py", " or bool(made) or unsure is not None", " or bool(made)"),
 ("다시 켤 때 답 저장", "main.py", "            if can_settle(unknown, rt.tools):\n", "            if False:\n"),
 ("밖에서 한 일이면 외부 글로 보기", "main.py", "            history.read_untrusted |= any(in_back for _, in_back in unsettled)\n", ""),
 ("부탁한 때와 대화로 실행하기", "main.py", "            if left is not None and left.get(\"asked_in\"):\n                await _as_asked(rt, left[\"asked_in\"])\n", ""),
 ("새 카드의 첫 줄", "main.py", '{"lines": [first, *card.lines]}', '{"lines": card.lines}'),
 ("페이지 카드의 첫 줄", "tools/browser_session.py", 'lines.insert(0, Line("", FIRST_MAY_BE_DONE))', 'pass'),
 ("다시 읽어 쓴 줄 보이기", "tools/registry.py", 'return tool if card.plain is None else replace(tool, plain=lambda _: card.plain)', 'return tool'),
 ("더한 줄은 빼고 견주기", "approvals.py", 'approved_card.set(asked_first(approval))', 'approved_card.set(approval.summary)'),
 ("페이지에서 먼저 됐는지 보기", "main.py", "        rt.browser_sessions.doing_again(job.id)\n", "        pass\n"),
 ("툴의 말을 대화에 두 번 적지 않기", "main.py", "shown_later = job is None and outcome.name != SETTLE", "shown_later = job is None"),
 ("내 기록에서 빼기", "tools/record.py", "u.name not in (NAME, SETTLE)", "u.name != NAME"),
 ("안내를 답으로 보내지 않기", "main.py", "            if unanswered and answer.endswith(UNSURE_SAID):\n                continue", "            if False:\n                continue"),
 ("매듭지은 것을 다음 답에 알리기", "main.py", "CARD_SAID in record or USER_SETTLED in record", "CARD_SAID in record"),
 ("말: 외부 글을 읽었으면 막기", "main.py", "                if read or (earlier is not None and earlier.read_untrusted):", "                if False:"),
 ("말: 매듭짓는 툴은 빼고 세기", "main.py", "o.name != SETTLE and registry.returns_untrusted(o.name)", "rt.tools.returns_untrusted(o.name)"),
 ("말: 그 일을 가리키는지 보기", "main.py", "                if about is not None and not await points_at(rt.store, about, user_message_id, text):", "                if False:"),
 ("말: 바로 앞의 답", "settling.py", "    if before is not None and before.task_id == approval.task_id:\n        return True\n", ""),
 ("말: 답장한 글", "settling.py", "    if message.reply_to_message_id:", "    if False:"),
 ("말: 낱말", "settling.py", "    if names & _keys(said):\n        return True\n", ""),
 ("말: 아무 일에나 쓰는 말", "settling.py", " - _ANY_WORK\n", "\n"),
 ("말: 되물은 것", "settling.py", "    return asked_back and", "    return False and"),
 ("말: 되물은 것은 둘 이상", "settling.py", ">= min(2, len(names))", ">= 1"),
 ("말: 되물었을 때만", "settling.py", ' and "?" in before.text', ""),
 ("실패 줄 감추기", "main.py", "receipt([o for o in outcomes if o.name != SETTLE], rt.tools)", "receipt(outcomes, rt.tools)"),
 ("다시 해서 됐으면 닫기", "main.py", "        await _close_redone(rt, approval_id)\n", "        pass\n"),
 ("닫은 것을 앱에 알리기", "main.py", '            if closed is not None:\n                await rt.publish("approval.updated", {"approval": closed.model_dump(mode="json")})\n', ""),
 ("닫은 것은 409", "main.py", '    if approval.settled == "redone":\n        raise ApprovalAlreadyDecided("그 뒤에 다시 해서 됐습니다")\n', ""),
 ("예약의 다른 차례", "main.py", '    return "schedule_id" not in left and await schedule_of(rt.store, new.task_id) is None', "    return True"),
 ("비슷한 일을 했으면 묻지 않기", "main.py", "            await _not_done_since(rt, tool, approval)\n", ""),
 ("같은 대상만", "main.py", " and card_about(tool, since.arguments) == about", ""),
 ("그사이 바뀐 일정", "tools/google_calendar.py", "        raise ToolError(CHANGED_SINCE.format(", "        return print(CHANGED_SINCE.format("),
 ("바뀐 때 견주기", "tools/google_calendar.py", "        if changed is None or datetime.fromisoformat(changed) <= shown_at:", "        if changed is None:"),
]
A = [
 ("다시 해서 됨", "UnsureActions.kt", '                    "redone" -> Text(', '                    "never" -> Text('),
 ("오류로 또 알리지 않기", "LiveAnswer.kt", "    if (bubbles.any { it.answers(error.taskId) && UNSURE_SAID in it.text }) return", "    if (false) return"),
 ("늦게 온 단추까지 내리기", "ChatScreen.kt", "LaunchedEffect(listState, bubbles, unsure, tailIndex,", "LaunchedEffect(listState, bubbles, tailIndex,"),
 ("카드 붙들기", "ChatScreen.kt", "remember(rows, olderCursor == null, unsure) { Any() }", "remember(rows, olderCursor == null) { Any() }"),
 ("다시 읽기", "ChatScreen.kt", "            launch { syncUnsure() }\n", ""),
 ("실패하면 서버에 적힌 것 보기", "ChatScreen.kt", "먼저 알려 줬으면 그대로 보인다.\n                syncUnsure()\n", "먼저 알려 줬으면 그대로 보인다.\n"),
 ("오래된 것부터", "UnsureActions.kt", "asReversed().filter", "filter"),
 ("옛 서버의 승인 거르기", "UnsureActions.kt", ".filter { it.execution == \"unknown\" }", ""),
 ("일의 이름은 둘 이상일 때만", "UnsureActions.kt", "if (items.size > 1) Text(", "if (true) Text("),
 ("다 쓴 답에만", "UnsureActions.kt", " || bubble.live != null || bubble.createdAt == null", ""),
 ("바로 바뀌기", "ChatScreen.kt", "                            unsure = unsure + listOf(d.approval).unsure()\n", ""),
 ("한 번에 한 번만", "ChatScreen.kt", "        if (approval.id in tellingIds) return\n", ""),
]
cases, base = (S, root/"server/app") if which == "server" else (A, root/"android/app/src/main/java/com/openpickle/app/ui")
again = {c[0] for c in S if c[0].startswith("말:")} | {"실패 줄 감추기","다시 해서 됐으면 닫기","닫은 것을 앱에 알리기","닫은 것은 409","예약의 다른 차례","비슷한 일을 했으면 묻지 않기","같은 대상만","그사이 바뀐 일정","바뀐 때 견주기","다시 해서 됨"}
for name, file, old, new in [c for c in cases if c[0] in again]:
    p = base/file; src = p.read_text()
    if src.count(old) != 1: print("MUT", name, "| 찾지 못함", src.count(old), flush=True); continue
    if len(sys.argv) > 2: print("ok", name); continue
    p.write_text(src.replace(old, new))
    cmd = ["python3", "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider", "tests/test_settle.py", "tests/test_stop.py", "tests/test_own_record.py", "tests/test_resume.py"] if which == "server" else ["bash", "./gradlew", ":app:testDebugUnitTest", "--tests", "*ChatScreenTest*", "--tests", "*LiveAnswerTest*"]
    try:
        r = subprocess.run(cmd, cwd=root/which, capture_output=True, text=True, timeout=900)
        last = [l for l in (r.stdout + r.stderr).splitlines() if re.search(r"FAILED|^e: | passed| failed|tests completed|BUILD S", l) and "Task" not in l]
        print("MUT", name, "|", " / ".join(last)[:420], flush=True)
    except subprocess.TimeoutExpired: print("MUT", name, "| 시간 초과", flush=True)
    finally: p.write_text(src)
