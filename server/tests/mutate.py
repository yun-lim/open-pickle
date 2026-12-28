"""임시: 찾아보기 카드의 조건을 하나씩 빼고 시험이 실패하는지 본다."""
import pathlib, re, subprocess, sys
S, W, L = (pathlib.Path("app/tools") / f for f in ("browser_session.py", "browser_window.py", "look_around.py"))
A = pathlib.Path("app/approvals.py")
M = [
    ("채팅이 아니어도", S, "not browser_in_chat.get() or session.in_job or ", ""),
    ("로그인한 창과 볼트를 쓴 창도", S, "window.sites or session.lent or session.from_vault or ", "session.lent or "),
    ("넘겨받은 창도", S, "window.sites or session.lent or session.from_vault or ", "window.sites or session.from_vault or "),
    ("보내지 않은 글이 있어도", S, "or session.unsent or", "or"),
    ("누르지 못했어도 보낸 것으로", S, 'session.unsent |= any(s.action == "fill" for s, _ in plan)', 'session.unsent |= any(s.action == "fill" for s, _ in plan) and act.steps[-1].action not in ("click", "enter")'),
    ("같은 페이지여도 보낸 것으로", S, "session.unsent &= answer is None", "session.unsent = False"),
    ("다른 페이지로 가도 남은 것으로", S, "session.unsent &= answer is None", "pass"),
    ("다음 페이지의 파일도", S, "approved=approved and not looking", "approved=approved"),
    ("결제나 신원 뒤에도", S, " or site in window.guarded", ""),
    ("새 창이 있어도", S, "session.context.pages == [session.page]", "True"),
    ("다른 사이트의 프레임도", S, "all(site_of(_host(element.frame.url)) == site for _, element in plan)", "True"),
    ("결제 프레임이 있어도", S, "not any(look_around.takes_payment(frame.url) for frame in frames)", "True"),
    ("이름을 몰라도", S, " or not element.named", ""),
    ("위험한 이름도(main 의 말)", S, "RISKY_LINK.search(words) or PAYING.search(words) or look_around", "look_around"),
    ("위험한 이름도(더한 말)", S, " or look_around.ASKS_AGAIN.search(words)", ""),
    ("보이는 이름만", S, 'words = f"{element.names} ', 'words = f"{element.name} '),
    ("고를 말은 안 봄", S, "{_words(step.text or '')}\"\n    if RISKY", "\"\n    if RISKY"),
    ("위험한 주소도", S, " and not _risky_address(to, logged_in=True)", ""),
    ("다른 사이트로 보내도", S, "site_of(_host(to)) == site_of(_host(element.frame.url)) and ", ""),
    ("글과 체크와 엔터도", S, 'step.action not in ("click", "select") or element.kind', "element.kind"),
    ("다음 답에서도", S, "allowed = browser_task_id.get(), session.page", "allowed = (session.window.looking or [None])[0], session.page"),
    ("다른 도메인에 다녀와도", W, " or (frame.parent_frame is None and site_of(top) != site)", ""),
    ("결제 화면이 떠도 이어 감", W, "if pays:\n", "if False:\n"),
    ("누구인지 적어도", S, "if who or (approved", "if (approved"),
    ("결제를 승인한 뒤에도", S, 'if who or (approved and PAYING.search(NOT_PAYING.sub(" ", plan[-1][1].names))):', "if who:"),
    ("첫 누르기가 안 되면 답도 실패로", A, "approval.card.title == look_around.TITLE", "False"),
    ("첫 누르기의 실패를 되풀이해 적음", A, "(o.ok or not o.looks_around)", "True"),
    ("첫 누르기의 실패를 적지 않음", A, "(o.approval_id and not o.looks_around)", "o.approval_id"),
]
only = sys.argv[1] if len(sys.argv) > 1 else ""
for name, file, a, b in M:
    if only not in name: continue
    text = file.read_text()
    if text.count(a) != 1:
        print(f"== {name}: 바꾸지 못함 ({text.count(a)})", flush=True); continue
    file.write_text(text.replace(a, b))
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "--tb=no", "-p", "no:cacheprovider", "tests/test_look_around.py"], capture_output=True, text=True).stdout
    file.write_text(text)
    failed = re.findall(r"^FAILED tests/test_look_around.py::(\S+)", out, re.M)
    print(f"== {name}: {'실패 ' + str(len(failed)) if failed else '!!! 통과함'} | {out.strip().splitlines()[-1]}", flush=True)
    for f in failed[:4]: print("     ", f.encode().decode("unicode_escape") if "\\u" in f else f, flush=True)
