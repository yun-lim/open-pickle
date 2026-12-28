"""Gmail 과 Google 할 일 툴 (#58). 가짜 Google 서버로 확인하고 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import base64
import email
import json
import time
from email import policy
from urllib.parse import parse_qs

import httpx
import pytest
from PIL import Image

from app.answer_check import MAYBE_DONE
from app.connectors import CALENDAR_EVENTS, CALENDAR_LIST
from app.files import ONLY_FOR_USER
from app.tools.browser_photo import _join
from app.tools.files import made_files
from app.tools.registry import ToolError

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_files import jpeg
from .test_google_calendar import (  # noqa: F401
    ACCOUNT,
    SETTINGS,
    FakeGoogle,
    attach,
    client,
    connected,
    open_link,
    refused,
    run,
)
from .test_office_files import NOTICE, hwp_notice, ole
from .test_runtime import decide, wait_for_task
from .test_video_scenes import attach_video

KIM = "kim@example.com"


def encoded(data):
    if isinstance(data, str):
        data = data.encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def part(mime, data, *, name="", charset="utf-8"):
    raw = data.encode(charset) if isinstance(data, str) else data
    return {
        "mimeType": mime,
        "filename": name,
        "headers": [{"name": "Content-Type", "value": f'{mime}; charset="{charset}"'}],
        "body": {"size": len(raw), "data": encoded(raw)},
    }


class FakeMail(FakeGoogle):
    def __init__(self):
        super().__init__()
        self.services |= {"gmail.googleapis.com": self.gmail, "tasks.googleapis.com": self.tasks}
        self.mail, self.drafts, self.sent_mail = {}, {}, []
        self.files = {}
        self.lists = {"list1": {"title": "내 할 일", "tasks": {}}, "list2": {"title": "장보기", "tasks": {}}}

    def receive(self, message_id, sender, subject, *parts, thread="t1", **headers):
        names = {"From": sender, "To": ACCOUNT, "Subject": subject, "Message-ID": f"<{message_id}@x>"}
        payload = {
            "mimeType": "multipart/mixed",
            "headers": [{"name": k, "value": v} for k, v in {**names, **headers}.items()],
            "parts": list(parts),
        }
        self.mail[message_id] = {
            "id": message_id,
            "threadId": thread,
            "labelIds": ["INBOX", "UNREAD"],
            "snippet": "내일 회의&#39;는",
            "internalDate": "1798250400000",
            "payload": payload,
        }

    def gmail(self, request, url):
        path = url.path.split("/users/me/")[1].split("/")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.content) if request.content else {}
        if path == ["messages"]:
            words = [w.partition(":")[2] or w for w in query.get("q", "").lower().split() if w != "or"]
            found = [m for m in self.mail.values() if not words or any(w in str(m).lower() for w in words)]
            return httpx.Response(200, json={"messages": [{"id": m["id"]} for m in found]} if found else {})
        if path[0] == "messages" and len(path) == 4:
            return httpx.Response(200, json={"data": encoded(self.files[path[3]])})
        if path[0] == "messages":
            found = self.mail.get(path[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        if path[0] == "threads":
            found = [m for m in self.mail.values() if m["threadId"] == path[1]]
            return httpx.Response(200, json={"messages": found}) if found else httpx.Response(404)
        if path == ["drafts"]:
            draft_id = f"d{len(self.drafts) + 1}"
            self.drafts[draft_id] = body["message"]
            reply = {"id": draft_id, "message": {"id": "m9", "threadId": body["message"].get("threadId", "t9")}}
            return httpx.Response(200, json=reply)
        if path == ["drafts", "send"]:
            self.sent_mail.append(self.drafts.pop(body["id"]))
            return httpx.Response(200, json={"id": "m9", "threadId": "t9", "labelIds": ["SENT"]})
        assert request.method == "DELETE"
        return httpx.Response(204 if self.drafts.pop(path[1], None) else 404)

    def tasks(self, request, url):
        path = url.path.split("/tasks/v1/")[1].split("/")
        if path[0] == "users":
            items = [{"id": k, "title": v["title"]} for k, v in self.lists.items()]
            return httpx.Response(200, json={"items": items})
        tasks = self.lists[path[1]]["tasks"]
        body = json.loads(request.content) if request.content else {}
        if len(path) == 3 and request.method == "GET":
            done = "showCompleted=true" in url.query
            shown = [t for t in tasks.values() if done or t["status"] != "completed"]
            return httpx.Response(200, json={"items": shown})
        if request.method == "POST":
            task = {"id": f"task{len(tasks) + 1}", "status": "needsAction", **body}
            tasks[task["id"]] = task
            return httpx.Response(200, json=task)
        if path[3] not in tasks:
            return httpx.Response(404)
        if request.method == "DELETE":
            del tasks[path[3]]
            return httpx.Response(204)
        if request.method == "PATCH":
            tasks[path[3]].update(body)
        return httpx.Response(200, json=tasks[path[3]])

    def letter(self):
        return email.message_from_bytes(
            base64.urlsafe_b64decode(self.sent_mail[-1]["raw"]), policy=policy.default
        )


@pytest.fixture
def google():
    fake = FakeMail()
    fake.receive("m1", f"김대리 <{KIM}>", "회의 시간", part("text/plain", "내일 회의 몇 시인가요?"))
    return fake


NOTE = {"to": [f"김대리 <{KIM}>"], "subject": "Re: 회의 시간", "body": "10시입니다.\n감사합니다."}


# --- 읽기 ---


def test_mail_is_found_and_read_as_text(connected, google):  # noqa: F811
    google.receive(
        "m2",
        f"김대리 <{KIM}>",
        "Re: 회의 시간",
        part("text/html", "<style>x{}</style><p>안건은<br>예산</p><a href='https://a.kr/x'>자료</a>", charset="euc-kr"),
    )
    google.receive("m3", ACCOUNT, "Re: 회의 시간", part("text/plain", "확인했습니다\n> 안건은\n> 예산"))
    found = run(connected, "gmail_search", query=f"from:{KIM}")["messages"]
    assert found[0]["from"] == f"김대리 <{KIM}>" and found[0]["snippet"] == "내일 회의'는"
    assert found[0]["date"] == "2026-12-26(토) 11:00" and found[0]["unread"] is True
    thread = run(connected, "gmail_read", thread_id=found[0]["thread_id"])
    assert [m["body"] for m in thread["messages"]] == [
        "내일 회의 몇 시인가요?",
        "안건은\n예산\n자료 (https://a.kr/x)",
        "확인했습니다",
    ]
    assert "authuser=owner%40example.com" in thread["link"]
    assert "찾은 메일이 없습니다" in run(connected, "gmail_search", query="subject:없는제목")["note"]


def test_long_threads_keep_the_latest_mail(connected, google):  # noqa: F811
    for n in range(4):
        google.receive(f"x{n}", KIM, "긴 메일", part("text/plain", f"{n}번 " + "가" * 12_000), thread="long")
    thread = run(connected, "gmail_read", thread_id="long")
    assert [m["message_id"] for m in thread["messages"]] == ["x2", "x3"]
    assert "2통" in thread["omitted"] and "10,000자만" in thread["messages"][-1]["cut"]


def test_an_attached_file_can_be_read_and_comes_with_the_answer(connected, google):  # noqa: F811
    file = {**part("text/csv", "", name="청구서.csv"), "body": {"attachmentId": "a1", "size": 20}}
    google.files["a1"] = "항목,금액\n전기,31000".encode()
    google.receive("m5", KIM, "청구서", part("text/plain", "첨부합니다"), file, thread="t5")
    assert run(connected, "gmail_read", thread_id="t5")["messages"][0]["attachments"] == [
        {"name": "청구서.csv", "size": 20}
    ]
    made = []
    read = connected.app.state.runtime.tools.get("gmail_read_attachment").handler
    read_file = connected.app.state.runtime.tools.get("read_file").handler

    async def call(name):
        made_files.set(made)
        result = await read({"message_id": "m5", "name": name})
        return result, await read_file({"file_id": made[0].id})

    result, again = connected.portal.call(call, "청구서.csv")
    assert "전기,31000" in result.text and "전기,31000" in again.text
    assert [f.name for f in made] == ["청구서.csv"]
    with pytest.raises(ToolError, match="청구서.csv"):
        connected.portal.call(call, "없는파일.pdf")


def test_a_vault_value_where_the_mail_is_cut_is_hidden(connected, google):  # noqa: F811
    """볼트에서 넣은 값이 메일이나 첨부의 잘리는 자리에 걸쳐도 앞뒤 조각이 남지 않는다."""
    runtime = connected.app.state.runtime
    runtime.vault._remember("password", "S3cret-pw-value")
    data = ("x" * 3990 + "S3cret-pw-value" + "y" * 100).encode()
    file = {**part("text/csv", "", name="표.csv"), "body": {"attachmentId": "a1", "size": len(data)}}
    google.files["a1"] = data
    body = "가" * 9_990 + " S3cret-pw-value 나"
    google.receive("m5", KIM, "표", part("text/plain", body), file, thread="t5")
    [mail] = run(connected, "gmail_read", thread_id="t5")["messages"]
    assert "10,000자만" in mail["cut"] and "S3" not in mail["body"]

    async def call():
        made_files.set([])
        return await runtime.tools.get("gmail_read_attachment").handler({"message_id": "m5", "name": "표.csv"})

    text = connected.portal.call(call).text
    assert "(2/2쪽)" in text and "S3cret" not in text and "value" not in text
    assert (text.count("x"), text.count("y")) == (3990, 100)


def test_an_attached_document_is_read_like_an_uploaded_one(connected, google):  # noqa: F811
    for number, (name, data) in enumerate({"공고.hwp": hwp_notice(), "옛 문서.doc": ole({"WordDocument": b"x"})}.items()):
        file = {**part("application/octet-stream", "", name=name), "body": {"attachmentId": f"o{number}", "size": len(data)}}
        google.files[f"o{number}"] = data
        google.receive(f"o{number}", KIM, "공고", part("text/plain", "첨부합니다"), file, thread=f"o{number}")
    made = []
    read = connected.app.state.runtime.tools.get("gmail_read_attachment").handler

    async def call(message_id, name):
        made_files.set(made)
        return await read({"message_id": message_id, "name": name})

    assert NOTICE[0] in connected.portal.call(call, "o0", "공고.hwp").text
    assert [(f.name, f.kind, f.mime) for f in made] == [("공고.hwp", "text", "application/x-hwp")]
    with pytest.raises(ToolError, match="옛 워드 형식"):
        connected.portal.call(call, "o1", "옛 문서.doc")


def test_a_page_photo_read_back_from_a_mail_is_not_shown_to_the_model(connected, google):  # noqa: F811
    photos = {"화면.jpg": _join([Image.new("RGB", (400, 300), "white")]).data, "영수증.jpg": jpeg()}
    read = connected.app.state.runtime.tools.get("gmail_read_attachment").handler

    async def call(message_id, name):
        made_files.set([])
        return await read({"message_id": message_id, "name": name})

    for number, (name, data) in enumerate(photos.items()):
        file = {**part("image/jpeg", "", name=name), "body": {"attachmentId": f"j{number}", "size": len(data)}}
        google.files[f"j{number}"] = data
        google.receive(f"j{number}", KIM, "사진", part("text/plain", "첨부합니다"), file, thread=f"j{number}")
    shown = [connected.portal.call(call, f"j{number}", name) for number, name in enumerate(photos)]
    assert [len(result.images) for result in shown] == [0, 1]
    assert [ONLY_FOR_USER in result.text for result in shown] == [True, False]


# --- 보내기 ---


def test_a_reply_is_sent_once_in_its_thread(connected, google):  # noqa: F811
    result = run(connected, "gmail_send", **NOTE, reply_to_message_id="m1")
    assert result["sent"] is True and result["to"] == [KIM] and "authuser=" in result["link"]
    assert len(google.sent_mail) == 1 and google.sent_mail[0]["threadId"] == "t1"
    letter = google.letter()
    assert letter["To"] == f"김대리 <{KIM}>" and letter["Subject"] == "Re: 회의 시간"
    assert letter["In-Reply-To"] == letter["References"] == "<m1@x>"
    assert letter.get_content().strip() == NOTE["body"]
    assert google.drafts == {}


def test_a_title_copied_with_unseen_characters_is_sent_as_shown(connected, google):  # noqa: F811
    title = "Re: \u202e견적\u200b\u2028확인\x85요청"
    result = run(connected, "gmail_send", **{**NOTE, "to": [f"김\u2028대리\u202e <{KIM}>"], "subject": title})
    letter = google.letter()
    assert result["subject"] == letter["Subject"] == "Re: 견적 확인 요청"
    assert letter["To"] == f"김 대리 <{KIM}>"
    assert "한 줄 제목" in refused(connected, "gmail_send", **{**NOTE, "subject": "\u200b"})


@pytest.mark.parametrize("sent", [True, False])
def test_a_lost_reply_is_settled_by_the_draft(connected, google, sent):  # noqa: F811
    """답을 받지 못해도 보냈는지 알아내고, 어느 쪽이든 두 번 보내지 않는다."""
    failure = httpx.ReadTimeout("lost") if sent else httpx.Response(503)
    tool = connected.app.state.runtime.tools.get("gmail_send")
    # 초안을 만드는 요청은 통과하고 보내는 요청에서 끊긴다.
    google.fail_next = [None, failure]
    if sent:
        assert json.loads(connected.portal.call(tool.handler, NOTE))["sent"] is True
    else:
        with pytest.raises(ToolError, match="보내지 못했습니다"):
            connected.portal.call(tool.handler, NOTE)
    assert len(google.sent_mail) == int(sent) and google.drafts == {}


def test_an_unknown_outcome_is_not_called_a_failure(connected, google):  # noqa: F811
    google.fail_next = [None, httpx.Response(503), httpx.Response(503)]
    tool = connected.app.state.runtime.tools.get("gmail_send")
    with pytest.raises(RuntimeError):
        connected.portal.call(tool.handler, NOTE)


def test_a_mail_that_may_be_sent_is_not_sent_again(deepseek, google):  # noqa: F811
    """보낸 뒤 답을 잃고, 초안이 남았는지 보려다 로그인 갱신에 한 번 실패한다."""
    send, said = tool_reply("gmail_send", json.dumps(NOTE)), text_reply("메일을 보냈습니다.")
    app, sent = deepseek([send, said, said, send, said], **SETTINGS)
    attach(app, google)
    open_link(app, google)
    gmail, token = google.services["gmail.googleapis.com"], google.token

    def fail_once(form):
        google.token = token
        return httpx.Response(500, json={"error": "server_error"})

    def lose_the_answer_and_the_login(request, url):
        response = gmail(request, url)
        if url.path.endswith("/drafts/send"):
            google.issued += 1
            google.token = fail_once
            raise httpx.ReadTimeout("lost")
        return response

    google.services["gmail.googleapis.com"] = lose_the_answer_and_the_login
    task = wait_for_task(app, chat(app, "10시라고 답장해 줘")["task_id"], "waiting_approval")
    decide(app, task["approval_id"], "approve")
    failed = wait_for_task(app, task["id"], "failed")
    assert "보냈는지 알 수 없습니다" in failed["error"] and len(google.sent_mail) == 1
    cards = app.portal.call(app.app.state.runtime.store.list_approvals)
    assert [card.id for card in cards] == [task["approval_id"]], "두 번째 승인 카드는 뜨지 않는다"
    assert app.get(f"/api/v1/approvals/{task['approval_id']}").json()["execution"] == "unknown"
    assert not any("tool_choice" in request for request in sent)


def test_a_draft_is_not_sent(connected, google):  # noqa: F811
    result = run(connected, "gmail_save_draft", **NOTE)
    assert result["saved_as_draft"] is True and result["sent"] is False
    assert len(google.drafts) == 1 and google.sent_mail == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"to": ["김대리"]}, "메일 주소가 아닙니다"),
        ({"to": []}, "받는 사람"),
        ({"subject": "제목\nBcc: a@b.kr"}, "한 줄 제목"),
        ({"body": " "}, "body"),
        ({"attachments": [{"file_id": "file_x", "name": "a.pdf"}]}, "파일이 아닙니다"),
        ({"reply_to_message_id": "none"}, "없는 메일"),
    ],
)
def test_bad_mail_is_refused_before_asking(connected, google, change, reason):  # noqa: F811
    assert reason in refused(connected, "gmail_send", **{**NOTE, **change})
    assert google.drafts == {} and google.sent_mail == []


def test_a_video_from_the_phone_cannot_be_attached(connected, google):  # noqa: F811
    video = {"file_id": attach_video(connected, 1), "name": "산책.mp4"}
    reason = refused(connected, "gmail_send", **NOTE, attachments=[video])
    assert "원본은 사용자의 폰에만" in reason and "메일 앱에서 직접" in reason
    assert google.drafts == {} and google.sent_mail == []


def test_the_card_names_everyone_and_warns_about_strangers(connected):  # noqa: F811
    tool = connected.app.state.runtime.tools.get("gmail_send")
    mail = {**NOTE, "cc": ["new@other.example", ACCOUNT]}
    connected.portal.call(tool.check, mail)
    assert tool.describe(mail) == (
        f"메일 보내기 · {KIM}, new@other.example (주고받은 적 없는 주소), {ACCOUNT} · Re: 회의 시간"
    )


def test_sending_waits_for_approval(deepseek, google):  # noqa: F811
    app, _ = deepseek(
        [tool_reply("gmail_send", json.dumps(NOTE)), text_reply("보냈습니다")], **SETTINGS
    )
    attach(app, google)
    open_link(app, google)
    task = wait_for_task(app, chat(app, "10시라고 답장해 줘")["task_id"], "waiting_approval")
    approval = app.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "high" and approval["arguments"] == NOTE and google.sent_mail == []
    decide(app, task["approval_id"], "approve")
    result = wait_for_task(app, task["id"], "completed")["result"]
    assert "✅ 메일 보내기: 승인 후 실행됨 · https://mail.google.com/" in result
    assert len(google.sent_mail) == 1


@pytest.mark.parametrize("since", ["mail", "draft", "nothing"])
def test_a_reply_is_not_sent_if_the_mail_went_on_while_waiting(deepseek, google, since):  # noqa: F811
    reply = json.dumps({**NOTE, "reply_to_message_id": "m1"})
    app, sent = deepseek([tool_reply("gmail_send", reply), text_reply("보냈습니다")], **SETTINGS)
    attach(app, google)
    open_link(app, google)
    task = wait_for_task(app, chat(app, "10시라고 답장해 줘")["task_id"], "waiting_approval")
    if since != "nothing":
        google.receive("m2", KIM, "Re: 회의 시간", part("text/plain", "회의는 취소입니다"))
        later = {"internalDate": str(int(time.time() * 1000) + 60_000)}
        google.mail["m2"] |= later | ({"labelIds": ["DRAFT"]} if since == "draft" else {})
    decide(app, task["approval_id"], "approve")
    ended = wait_for_task(app, task["id"], "failed" if since == "mail" else "completed")
    assert len(google.sent_mail) == (since != "mail") and google.drafts == {}
    if since == "mail":
        assert "새 메일이 이어져 보내지 않았습니다" in ended["error"]
        assert "gmail_read 로 읽어 보고" in str(sent[1]["messages"])


def test_an_older_connection_keeps_the_calendar_and_asks_for_the_rest(client, google):  # noqa: F811
    google.scope = f"openid email {CALENDAR_EVENTS} {CALENDAR_LIST}"
    assert open_link(client, google)[1].status_code == 400
    assert run(client, "calendar_list_events", start="2027-01-18")["events"] == []
    for name, arguments in (("gmail_search", {}), ("tasks_list", {})):
        with pytest.raises(ToolError, match="connect_google"):
            client.portal.call(client.app.state.runtime.tools.get(name).handler, arguments)


# --- 할 일 ---


def test_tasks_are_added_finished_and_removed(connected, google):  # noqa: F811
    milk = run(connected, "tasks_add", title="우유", list="장보기")
    bill = run(connected, "tasks_add", title="전기요금", due="2027-01-18", weekday="월", notes="31,000원")
    assert milk["list"] == "장보기" and bill["due"] == "2027-01-18(월)" and bill["list"] == "내 할 일"
    shown = run(connected, "tasks_list")
    assert [t["title"] for t in shown["tasks"]] == ["전기요금", "우유"]
    target = {k: milk[k] for k in ("task_id", "list_id", "title")}
    finished = run(connected, "tasks_update", **target, done=True)
    assert finished["done"] is True and finished["list"] == "장보기"
    assert [t["title"] for t in run(connected, "tasks_list")["tasks"]] == ["전기요금"]
    assert len(run(connected, "tasks_list", include_done=True)["tasks"]) == 2
    assert "전기요금" in refused(
        connected, "tasks_delete", **{**target, "list_id": "list1", "title": "우유"}
    )
    assert "지웠습니다" in run(connected, "tasks_delete", **target)
    assert google.lists["list2"]["tasks"] == {}


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"title": ""}, "title"),
        ({"title": "a", "due": "내일"}, "2027-01-18"),
        ({"title": "a", "due": "2027-01-18", "weekday": "화"}, "월요일"),
        ({"title": "a", "list": "없는 목록"}, "내 할 일, 장보기"),
    ],
)
def test_bad_tasks_are_refused(connected, google, arguments, reason):  # noqa: F811
    with pytest.raises(ToolError, match=reason):
        run(connected, "tasks_add", **arguments)
    assert not any(x["tasks"] for x in google.lists.values())


def test_a_lost_task_reply_does_not_invite_a_duplicate(connected, google):  # noqa: F811
    google.fail_next = [None, httpx.ReadTimeout("lost")]
    with pytest.raises(ToolError, match="tasks_list 로 확인"):
        run(connected, "tasks_add", title="우유")
    assert len(google.lists["list1"]["tasks"]) == 1


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("lost"), "503"])
@pytest.mark.parametrize("looking_again", [False, True])
def test_a_task_that_may_be_saved_is_not_added_again(deepseek, google, looking_again, failure):  # noqa: F811
    add, said = tool_reply("tasks_add", '{"title": "우유"}'), text_reply("우유를 할 일에 추가했습니다.")
    replies = [said, add, said, add, said] if looking_again else [add, said, said, add, said]
    app, sent = deepseek(replies, **SETTINGS)
    attach(app, google)
    open_link(app, google)
    if failure == "503":
        handle = google.services["tasks.googleapis.com"]

        def saved_but_503(request, url):
            response = handle(request, url)
            return httpx.Response(503) if request.method == "POST" else response

        google.services["tasks.googleapis.com"] = saved_but_503
    else:
        google.fail_next = [None, failure]
    result = wait_for_task(app, chat(app, "우유 사기 할 일에 추가해 줘")["task_id"], "completed")["result"]
    assert len(google.lists["list1"]["tasks"]) == 1 and len(sent) == 3
    assert result.startswith(MAYBE_DONE)
    assert not any("tool_choice" in request for request in sent)
    assert "tasks_list 로 확인한 뒤" in str(sent[2]["messages"])


def test_an_approved_task_change_that_got_no_reply_is_recorded_as_unknown(deepseek, google):  # noqa: F811
    arguments = {"task_id": "task1", "list_id": "list1", "title": "우유"}
    google.lists["list1"]["tasks"]["task1"] = {"id": "task1", "title": "우유", "status": "needsAction"}
    app, _ = deepseek(
        [tool_reply("tasks_delete", json.dumps(arguments)), text_reply("지웠습니다.")], **SETTINGS
    )
    attach(app, google)
    open_link(app, google)
    task = wait_for_task(app, chat(app, "우유 지워 줘")["task_id"], "waiting_approval")
    google.fail_next = [None, httpx.ReadTimeout("lost")]
    decide(app, task["approval_id"], "approve")
    failed = wait_for_task(app, task["id"], "failed")
    assert "됐는지 알 수 없습니다" in failed["error"]
    approval = app.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["execution"] == "unknown"
