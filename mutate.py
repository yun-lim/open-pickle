import pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1]); py = sys.argv[2]
cases = [
 ("그만에 바로 끊기", "app/main.py", "if turn.older and says_stop(text) and (stopped := await _stop_older(rt, turn)):", "if False and (stopped := ''):"),
 ("실행 중 잠금(채팅)", "app/main.py", "busy = job.busy if job is not None else rt.busy(task_id)", "busy = job.busy if job is not None else asyncio.Lock()"),
 ("모델 요청 끊기", "app/main.py", "            run.cancel()\n            await asyncio.wait({run})\n        await _close_cards", "            pass\n        await _close_cards"),
 ("승인 카드 닫기", "app/main.py", "        await _close_cards(rt, task_id)\n        earlier", "        earlier"),
 ("멈춘 답을 비서의 말로 두지 않기", "app/main.py", "if not answer or await _was_stopped(rt, message):", "if not answer:"),
 ("시작 전에 멈춘 일", "app/main.py", "filter(None, [earlier.failed(tools), *never_began])", "filter(None, [earlier.failed(tools)])"),
 ("하지 않은 일의 표시", "app/main.py", "            written = doubts.settle(written)\n        did", "        did"),
 ("넘기던 말 버리기", "app/turns.py", "        self._inbox = [said for said in self._inbox if not said.taken_by.cancelled()]\n", ""),
 ("예약 실행 409", "app/main.py", "if await schedule_of(rt.store, task_id) is not None:", "if False:"),
 ("단계 싣기", "app/main.py", "rt.steps.setdefault(task_id, []).append(label)", "pass"),
]
for name, file, old, new in cases:
    p = root/file; src = p.read_text()
    if src.count(old) != 1: print("MUT", name, "찾지 못함", src.count(old)); continue
    p.write_text(src.replace(old, new))
    try:
        r = subprocess.run([py, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "tests/test_stop.py"], cwd=root, capture_output=True, text=True, timeout=300)
        last = [l for l in r.stdout.splitlines() if l.startswith("FAILED") or " passed" in l or " failed" in l]
        print("MUT", name, "|", " / ".join(last)[:260], flush=True)
    except subprocess.TimeoutExpired: print(name, "| 시간 초과", flush=True)
    finally: p.write_text(src)
