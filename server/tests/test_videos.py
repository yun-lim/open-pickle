"""영상을 승인받아 사용자의 AWS 에 맡기고, 다 되면 부탁한 대화에 붙인다. 실제 AWS 는 부르지 않는다."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr

from app import media, videos
from app.aws import MAX_VIDEO_BYTES, Aws, signed_headers
from app.store import MAIN_CONVERSATION_ID, InMemoryStore
from app.tools.about import NO_IMAGES, NO_VIDEOS
from app.tools.memory import DISPLAY_ZONE
from app.turns import ADD_TO_ANSWER

from .conftest import TOKEN
from .test_about_me import about
from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_notifications import wait_for_outbox
from .test_background_jobs import add_gate, jobs, messages, offered, wait_for_job
from .test_files import ask, attach, jpeg, replay, send, upload
from .test_images import (
    AWS,
    BUCKET,
    KEY_ID,
    SECRET,
    FakeAws,
    cancel_last,
    last_message,
    reject,
    told,
)
from .test_resume import note_of, notices, restart, wait_until_running
from .test_runtime import decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import disconnect
from .test_turns import say, talk, until  # noqa: F401
from .test_vault import KEY as VAULT_KEY
from .test_vault import PASSWORD, add, inject

ORDER = {"title": "빵집 소개", "prompt": "A slow dolly shot of a warm bakery at dawn"}
MP4 = b"\x00\x00\x00\x20ftypisom" + bytes(200)
BEDROCK = "bedrock-runtime"
LAST = {"video": "", "arn": ""}


def refusal(status, code):
    return httpx.Response(status, headers={"x-amzn-errortype": code})


class FakeBedrock(FakeAws):
    """맡긴 영상은 finish_video 를 부를 때까지 나오지 않는다. 한 번에 하나만 만들고, 같은 token 은 한 번만 받는다."""

    def __init__(self):
        super().__init__()
        self.orders = {}
        self.status = {}
        # 받기는 했는데 답이 끊긴 횟수
        self.lose = 0
        # 만드는 중에 다른 영상을 맡기면 할 답과, 이미 받은 token 을 다시 보내면 할 답
        self.full = refusal(429, "ThrottlingException")
        self.again = None

    def __call__(self, request):
        if not request.url.host.startswith(BEDROCK):
            return super().__call__(request)
        self.headers.append(dict(request.headers))
        if refused := self.refuse.get((BEDROCK, request.method)):
            if isinstance(refused, Exception):
                raise refused
            return refused
        if request.method == "POST":
            assert request.url.path == "/async-invoke"
            body = json.loads(request.content)
            if body["clientRequestToken"] in self.orders:
                if self.again is not None:
                    return self.again
            elif "InProgress" in self.status.values():
                return self.full
            arn = f"arn:aws:bedrock:us-west-2:123456789012:async-invoke/{len(self.orders) + 1}"
            arn = self.orders.setdefault(body["clientRequestToken"], (arn, body))[0]
            self.status.setdefault(arn, "InProgress")
            if self.lose:
                self.lose -= 1
                raise httpx.ReadError("lost")
            return httpx.Response(200, json={"invocationArn": arn})
        arn = unquote(request.url.raw_path.decode().removeprefix("/async-invoke/"))
        where = {"s3OutputDataConfig": {"s3Uri": f"s3://{BUCKET}/{self.folder(arn)}"}}
        return httpx.Response(200, json={"status": self.status[arn], "outputDataConfig": where})

    def folder(self, arn):
        body = next(body for name, body in self.orders.values() if name == arn)
        uri = body["outputDataConfig"]["s3OutputDataConfig"]["s3Uri"]
        return f"{uri.removeprefix(f's3://{BUCKET}/')}/{arn.rpartition('/')[2]}"

    def finish_video(self, number=1, status="Completed", data=MP4):
        arn = list(self.status)[number - 1]
        self.status[arn] = status
        if status == "Completed":
            self.objects[f"{self.folder(arn)}/output.mp4"] = data


def use_fake_aws(client):
    fake = FakeBedrock()
    aws = Aws(SecretStr(KEY_ID), SecretStr(SECRET), httpx.MockTransport(fake))
    runtime = client.app.state.runtime
    runtime.images.aws = runtime.videos.aws = aws
    return fake


@pytest.fixture
def studio(deepseek, monkeypatch):  # noqa: F811
    monkeypatch.setattr(videos, "POLL_SECONDS", 0.02)

    def start(replies=(), **overrides):
        client, sent = deepseek([*replies] or [text_reply("네")], **AWS, **overrides)
        fake = use_fake_aws(client)
        client.post("/api/v1/devices/register", json={"device_id": "phone"})
        return client, sent, fake

    return start


def film(**changes):
    return tool_reply("create_video", json.dumps({**ORDER, **changes}))


def card(client, sent, *files, **changes):
    """영상을 부탁해 뜬 승인 카드."""
    client.app.state.runtime.router = replay(client, [film(**changes), text_reply("네")], sent)
    task_id = send(client, "영상 만들어 줘", *files).json()["task_id"]
    task = wait_for_task(client, task_id, "waiting_approval")
    return client.get(f"/api/v1/approvals/{task['approval_id']}").json()


def order(client, sent, *files, **changes):
    """영상을 부탁하고 승인한다."""
    approval = card(client, sent, *files, **changes)
    decide(client, approval["id"], "approve")
    wait_for_task(client, approval["task_id"], "completed")


def refused(client, sent, *files, **changes):
    """승인을 묻지 않고 거절한 이유."""
    client.app.state.runtime.router = replay(client, [film(**changes), text_reply("네")], sent)
    ask(client, "영상 만들어 줘", *files)
    return told(sent)


def wait_for_video(fake, count=1):
    deadline = time.monotonic() + 5
    while len(fake.orders) < count:
        assert time.monotonic() < deadline, "no video was ordered"
        time.sleep(0.02)


def video_log(client):
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    return [entry["action"] for entry in audit if entry["action"].startswith("video.")]


def wait_for_log(client, action):
    deadline = time.monotonic() + 5
    while action not in video_log(client):
        assert time.monotonic() < deadline, f"{action} was not recorded"
        time.sleep(0.02)


def date_log(client, at):
    """영상의 기록이 모두 그때 남은 것으로 바꾼다."""

    async def move():
        store = client.app.state.runtime.store
        if isinstance(store, InMemoryStore):
            for entry in store.audit_log:
                if entry["action"].startswith("video."):
                    entry["created_at"] = at
            return
        await store.pool.execute(
            "UPDATE audit_log SET created_at = $1 WHERE action LIKE 'video.%'", at
        )

    client.portal.call(move)


def test_the_signature_of_a_colon_in_the_address_matches_the_sdk():
    # botocore 1.43 이 같은 열쇠와 시각으로 만든 값
    arn = "arn%3Aaws%3Abedrock%3Aus-west-2%3A123456789012%3Aasync-invoke%2Fabc123def456"
    headers = signed_headers(
        "GET",
        httpx.URL(f"https://bedrock-runtime.us-west-2.amazonaws.com/async-invoke/{arn}"),
        "bedrock",
        "us-west-2",
        "AKIDEXAMPLE",
        "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        {"content-type": "application/json"},
        b"",
        datetime(2026, 12, 28, 1, 2, 3, tzinfo=UTC),
    )
    assert headers["authorization"].endswith(
        "Signature=9c6f0b175512222d7af1a4f65dab2b6455d5bacb5bb592c0605eff4968c82709"
    )


def test_a_video_is_approved_made_behind_the_chat_and_joins_it(studio, caplog):
    caplog.set_level("DEBUG")
    client, sent, fake = studio()
    approval = card(client, sent)
    # 접힌 알림에서 잘려도 금액은 보인다.
    assert approval["summary"] == "약 $3.75 · 영상 만들기 · 빵집 소개 · 5초 540p"
    assert wait_for_outbox(client, 1)[-1]["body"].startswith("약 $3.75 · ")
    assert approval["risk"] == "high" and approval["arguments"] == ORDER
    # 승인하기 전에는 아무것도 나가지 않고 돈도 세지 않는다.
    assert not fake.headers and not video_log(client)

    decide(client, approval["id"], "approve")
    wait_for_task(client, approval["task_id"], "completed")
    assert "보통 2~8분 걸리고 약 $3.75 가 듭니다" in told(sent)
    assert "오늘 1/3개, 이번 달 $3.75/$40" in told(sent)
    wait_for_video(fake)
    listed = client.app.state.runtime.tools.get("list_background_jobs").handler
    assert "'빵집 소개' 영상 → 하는 중, 영상을 만드는 중" in client.portal.call(listed, {})
    ((token, (_, body)),) = fake.orders.items()
    assert body["modelId"] == "luma.ray-v2:0"
    assert body["modelInput"] == {
        "prompt": ORDER["prompt"], "duration": "5s", "resolution": "540p"
    }
    uri = body["outputDataConfig"]["s3OutputDataConfig"]["s3Uri"]
    assert uri == f"s3://{BUCKET}/video/{token}"

    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        fake.finish_video()
        completed = receive_until(ws, "chat.completed")[-1]["data"]
    wait_for_job(client, "completed")
    message = last_message(client)
    assert message["text"] == "'빵집 소개' 영상을 만들었습니다."
    (file,) = message["attachments"]
    assert completed["attachments"] == [file]
    assert (file["kind"], file["mime"], file["name"]) == ("video", "video/mp4", "빵집 소개.mp4")
    assert file["size"] == len(MP4) and file["width"] is None
    response = client.get(f"/api/v1/files/{file['id']}")
    assert response.content == MP4 and response.headers["content-type"] == "video/mp4"
    assert wait_for_outbox(client, 3)[-1]["body"] == "'빵집 소개' 영상: 다 만들었습니다"

    page = client.get("/api/v1/chat/messages", params={"conversation_id": MAIN_CONVERSATION_ID})
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    everywhere = "".join([caplog.text, page.text, json.dumps(audit, default=str), json.dumps(sent)])
    assert SECRET not in everywhere and KEY_ID not in everywhere

    # 다음 영상도 다시 묻고, 거절하면 만들지 않고 나머지 답은 한다.
    approval = card(client, sent, seconds=9, quality="720p", ratio="9:16")
    assert approval["summary"] == "약 $13.50 · 영상 만들기 · 빵집 소개 · 9초 720p"
    reject(client, approval)
    assert len(fake.orders) == 1 and len(jobs(client)) == 1


def test_a_picture_can_be_the_first_frame(studio):
    client, sent, fake = studio()
    photo = attach(client, "가게.jpg", jpeg((1000, 700), color="blue"))
    approval = card(client, sent, photo, file_id=photo, ratio="4:3")
    assert approval["summary"].startswith("약 $3.75 · ")
    assert approval["summary"].endswith(" · AWS 로 보낼 사진: 가게.jpg")
    decide(client, approval["id"], "approve")
    wait_for_task(client, approval["task_id"], "completed")
    wait_for_video(fake)
    ((_, body),) = fake.orders.values()
    frame = body["modelInput"]["keyframes"]["frame0"]
    assert body["modelInput"]["aspect_ratio"] == "4:3" and frame["type"] == "image"
    assert frame["source"]["type"] == "base64" and frame["source"]["media_type"] == "image/jpeg"
    image = Image.open(io.BytesIO(base64.b64decode(frame["source"]["data"])))
    assert image.size == (1000, 700)
    fake.finish_video()
    wait_for_job(client, "completed")

    # 만든 영상은 첫 장면으로 쓸 수 없고, 모델은 영상을 보지 못한다.
    made = last_message(client)["attachments"][0]["id"]
    assert "사진만 고칠 수 있습니다" in refused(client, sent, file_id=made)
    read = client.app.state.runtime.tools.get("read_file").handler
    assert "영상의 내용은 볼 수 없다" in client.portal.call(read, {"file_id": made}).text


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"title": " "}, "title 을 적어 주세요"),
        ({"prompt": "a" * 1_201}, "1,200자 이하"),
        ({"seconds": 30}, "seconds 은 5, 9 가운데"),
        ({"quality": "4k"}, "quality 은 540p, 720p 가운데"),
        ({"ratio": "2:1"}, "ratio 은"),
        ({"file_id": "file_none"}, "그런 파일이 없습니다"),
    ],
)
def test_a_wrong_order_is_explained_without_asking(studio, changes, reason):
    client, sent, fake = studio()
    assert reason in refused(client, sent, **changes)
    assert not fake.headers and client.get("/api/v1/approvals").json()["items"] == []


def test_a_photo_the_model_would_refuse_is_told_before_asking(studio):
    client, sent, _ = studio()
    # 세로가 512px 보다 길어도 모델에 보내는 크기(긴 변 2,048px)로 줄이면 짧다.
    for size in ((800, 511), (5000, 1000)):
        photo = attach(client, "a.jpg", jpeg(size))
        assert "512px 이상이어야" in refused(client, sent, photo, file_id=photo)


def test_values_in_the_vault_are_not_filmed(studio):
    client, sent, _ = studio(vault_key=VAULT_KEY)
    inject(client, add(client)["id"], "password")
    assert "볼트에 있는 값은" in refused(client, sent, prompt=f"A card that says {PASSWORD}")


@pytest.mark.parametrize(
    ("limits", "again", "reason"),
    [
        ({"video_daily_count": 1}, {}, "영상 1개를 모두 맡겼습니다"),
        ({"video_monthly_usd": 7}, {}, "한 달에 $7 까지만 씁니다. 이번 달에 $3.75 를 썼고"),
        ({}, {"seconds": 9, "quality": "720p"}, "이 영상은 약 $13.50 라 만들 수 없습니다"),
    ],
)
def test_the_limits_are_kept_before_asking(studio, limits, again, reason):
    client, sent, fake = studio(**limits)
    first = {} if limits else {"seconds": 9, "quality": "720p"}
    for number in range(1 if limits else 2):
        order(client, sent, **first)
        wait_for_video(fake, number + 1)
        fake.finish_video(number + 1)
        wait_for_job(client, "completed", number + 1)
    assert reason in refused(client, sent, **again)
    assert len(fake.orders) == (1 if limits else 2)

    # 지난달에 만든 것은 세지 않는다.
    this_month = datetime.now(DISPLAY_ZONE).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    date_log(client, this_month - timedelta(seconds=1))
    assert "영상 만들기" in card(client, sent, **again)["summary"]


def test_cards_waiting_together_do_not_pass_the_limit(studio):
    client, sent, fake = studio(video_daily_count=1)
    cards = [card(client, sent), card(client, sent)]
    for approval in cards:
        decide(client, approval["id"], "approve")
        wait_for_task(client, approval["task_id"], "completed" if approval is cards[0] else "failed")
    assert video_log(client).count("video.sent") == 1
    wait_for_video(fake)
    assert len(fake.orders) == 1


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (refusal(403, "AccessDeniedException"), "권한이 없습니다"),
        (refusal(400, "ValidationException:http://x"), "영상 모델이 부탁을 받지 않았습니다"),
        # 다른 데서 맡긴 영상을 만드는 중이면 여기서는 알 수 없다.
        (refusal(429, "ThrottlingException"), "이번 영상은 맡기지 않아 돈이 들지 않았습니다"),
        (refusal(400, "ServiceQuotaExceededException"), "몇 분 뒤 다시 부탁해 주세요"),
    ],
)
def test_a_video_aws_did_not_take_costs_nothing(studio, answer, reason):
    client, sent, fake = studio(video_daily_count=1)
    fake.refuse[BEDROCK, "POST"] = answer
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert reason in job["error"]
    wait_until_idle(client)
    assert video_log(client) == ["video.sent", "video.refused"]
    fake.refuse.clear()
    order(client, sent)
    assert "오늘 1/3개" in told(sent) or "오늘 1/1개" in told(sent)


def hand_over(card):
    return tool_reply(ADD_TO_ANSWER, json.dumps({"card": card}))


def closed_card(client, approval_id):
    """닫힌 승인 카드. 나중에 눌러도 실행되지 않는다."""
    assert decide(client, approval_id, "approve").status_code == 409
    return client.get(f"/api/v1/approvals/{approval_id}").json()


def test_a_word_that_changes_a_waiting_video_brings_a_new_price(talk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(videos, "POLL_SECONDS", 0.02)
    # 10초는 만들 수 없어 9초로 고쳐 부른다.
    replies = [film(), film(seconds=10), film(seconds=9), text_reply("만들고 있어요")]
    client, old, _ = talk(replies, [hand_over("change")], **AWS)
    fake = use_fake_aws(client)
    first = say(client, "빵집 영상 만들어 줘")
    old_card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    second = say(client, "10초로 바꿔 줘")
    until(lambda: len(old) == 3)
    wait_for_task(client, second["task_id"], "completed")
    new_card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    closed = closed_card(client, old_card)
    assert (closed["status"], closed["arguments"]) == ("rejected", ORDER)
    assert not fake.headers and not video_log(client)
    summary = client.get(f"/api/v1/approvals/{new_card}").json()["summary"]
    assert summary == "약 $6.75 · 영상 만들기 · 빵집 소개 · 9초 540p"

    decide(client, new_card, "approve")
    wait_for_task(client, first["task_id"], "completed")
    assert "오늘 1/3개, 이번 달 $6.75/$40" in told(old)
    wait_for_log(client, "video.started")
    ((_, body),) = fake.orders.values()
    assert body["modelInput"]["duration"] == "9s"
    assert video_log(client) == ["video.sent", "video.started"]


def test_a_word_that_stops_a_waiting_video_costs_nothing(talk):  # noqa: F811
    client, old, _ = talk([film(), text_reply("만들지 않을게요")], [hand_over("stop")], **AWS)
    fake = use_fake_aws(client)
    first = say(client, "빵집 영상 만들어 줘")
    approval_id = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    second = say(client, "아니 하지 마")
    answer = wait_for_task(client, first["task_id"], "completed")["result"]
    wait_for_task(client, second["task_id"], "completed")
    assert answer == "만들지 않을게요" and len(old) == 2
    assert closed_card(client, approval_id)["status"] == "rejected"
    wait_until_idle(client)
    assert not fake.headers and not video_log(client) and not jobs(client)


def test_one_video_is_made_at_a_time(studio):
    client, sent, fake = studio()
    waiting = card(client, sent)
    order(client, sent)
    wait_for_video(fake)
    # 묻지 않고 거절하고, 먼저 떠 있던 카드를 승인해도 맡기지 않는다.
    assert "지금 다른 영상을 만드는 중입니다" in refused(client, sent)
    assert client.get("/api/v1/approvals").json()["items"][0]["id"] == waiting["id"]
    decide(client, waiting["id"], "approve")
    error = wait_for_task(client, waiting["task_id"], "failed")["error"]
    assert "지금 다른 영상을 만드는 중입니다" in error
    assert len(fake.orders) == len(jobs(client)) == 1 and video_log(client).count("video.sent") == 1

    fake.finish_video()
    wait_for_job(client, "completed")
    order(client, sent)
    assert "오늘 2/3개, 이번 달 $7.50" in told(sent)
    wait_for_video(fake, 2)


@pytest.mark.parametrize("again", [False, True])
def test_aws_goes_on_with_a_canceled_video(studio, again):
    client, sent, fake = studio()
    order(client, sent)
    wait_for_log(client, "video.started")
    cancel_last(client)
    if again:
        restart(client)
    assert "취소한 영상도 끝까지 만듭니다" in refused(client, sent)
    fake.finish_video()
    order(client, sent)
    wait_for_video(fake, 2)


def test_a_lost_answer_does_not_make_the_video_twice(studio):
    client, sent, fake = studio()
    fake.lose = 2
    order(client, sent)
    wait_for_log(client, "video.started")
    assert len(fake.orders) == 1
    fake.finish_video()
    wait_for_job(client, "completed")


def test_a_video_that_may_have_been_ordered_is_counted(studio):
    client, sent, fake = studio(video_daily_count=1)
    fake.lose = 99
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert "맡겼는지 알 수 없습니다" in job["error"]
    assert "1개를 모두 맡겼습니다" in refused(client, sent)


@pytest.mark.parametrize(
    "again",
    [
        refusal(400, "ConflictException"),
        refusal(400, "ServiceQuotaExceededException"),
        refusal(403, "AccessDeniedException"),
        refusal(429, "ThrottlingException"),
    ],
)
def test_a_video_aws_took_is_counted_though_it_refuses_the_second_try(studio, again):
    client, sent, fake = studio(video_daily_count=1)
    fake.lose, fake.again = 1, again
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert "돈이 나갔을 수 있어" in job["error"] and "부탁해" not in job["error"]
    wait_until_idle(client)
    assert video_log(client) == ["video.sent"] and len(fake.orders) == 1
    fake.finish_video()
    assert "1개를 모두 맡겼습니다" in refused(client, sent)


@pytest.mark.parametrize(
    ("status", "data", "reason"),
    [
        ("Failed", MP4, "이 영상을 만들지 못했습니다. 값이 들었을 수 있어"),
        ("Completed", b"<html>", "MP4 영상이 아닙니다"),
        ("Completed", bytes(MAX_VIDEO_BYTES + 1), "너무 커서"),
    ],
)
def test_a_failed_video_is_told_with_its_reason(studio, status, data, reason):
    client, sent, fake = studio()
    order(client, sent)
    wait_for_video(fake)
    fake.finish_video(status=status, data=data)
    (job,) = wait_for_job(client, "failed")
    assert reason in job["error"]
    message = last_message(client)
    assert message["text"].startswith("'빵집 소개' 영상을 만들지 못했습니다.\n\n")
    assert not message["attachments"]


def receive(client, sent, job_id):
    """다시 받아 달라고 해서 모델이 받은 툴 결과."""
    call = tool_reply("receive_video", json.dumps({"job_id": job_id}))
    client.app.state.runtime.router = replay(client, [call, text_reply("네")], sent)
    ask(client, "다시 받아 줘")
    return told(sent)


@pytest.mark.parametrize(
    "answer",
    [refusal(403, "AccessDeniedException"), httpx.Response(200, json={"state": "Completed"})],
)
def test_a_video_that_was_paid_for_can_be_received_again(studio, answer):
    client, sent, fake = studio(video_daily_count=1)
    fake.refuse[BEDROCK, "GET"] = answer
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert "값은 이미 들었고" in job["error"] and "3일" in job["error"]
    wait_until_idle(client)
    told_user = messages(client, MAIN_CONVERSATION_ID)
    assert sum('"다시 받아 줘" 라고 하면' in text for text in told_user) == 1

    fake.refuse.clear()
    assert "돈은 더 들지 않습니다" in receive(client, sent, job["id"])
    fake.finish_video()
    (done,) = wait_for_job(client, "completed")
    assert done["id"] == job["id"] and done["error"] is None
    (file,) = last_message(client)["attachments"]
    assert file["name"] == "빵집 소개.mp4"
    assert len(fake.orders) == 1 and video_log(client).count("video.sent") == 1
    # 또 부탁해도 같은 파일을 다시 붙이지 않는다.
    assert "이미 받아" in receive(client, sent, job["id"])
    wait_until_idle(client)
    assert files_in_chat(client) == [file["id"]]


def files_in_chat(client):
    page = client.get("/api/v1/chat/messages", params={"conversation_id": MAIN_CONVERSATION_ID})
    return [file["id"] for m in page.json()["items"] for file in m["attachments"]]


def failed_to_receive(client, sent, fake):
    """값은 냈지만 받지 못하고 끝난 영상의 일."""
    fake.refuse[BEDROCK, "GET"] = refusal(403, "AccessDeniedException")
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    wait_until_idle(client)
    fake.refuse.clear()
    return job


def test_a_finished_video_is_above_the_answer_that_says_so(studio):
    client, sent, fake = studio()
    job = failed_to_receive(client, sent, fake)
    fake.finish_video()
    assert "이번 답 바로 위에" in receive(client, sent, job["id"])
    page = client.get("/api/v1/chat/messages", params={"conversation_id": MAIN_CONVERSATION_ID})
    video, answer = [m for m in page.json()["items"] if m["role"] == "assistant"][-2:]
    assert [file["name"] for file in video["attachments"]] == ["빵집 소개.mp4"]
    assert answer["text"] == "네" and not answer["attachments"]


@pytest.mark.parametrize(
    ("status", "data", "reason"),
    [("Failed", MP4, "영상을 만들지 못했습니다"), ("Completed", b"<html>", "MP4 영상이 아닙니다")],
)
def test_the_answer_knows_that_a_video_could_not_be_received_again(studio, status, data, reason):
    client, sent, fake = studio()
    job = failed_to_receive(client, sent, fake)
    fake.finish_video(status=status, data=data)
    result = receive(client, sent, job["id"])
    assert "다시 받지 못했고" in result and reason in result


def test_the_answer_does_not_wait_long_for_a_slow_video(studio, monkeypatch):
    monkeypatch.setattr(videos, "RECEIVE_SECONDS", 0.05)
    client, sent, fake = studio()
    job = failed_to_receive(client, sent, fake)
    fake.finish_video()
    slow = fake.objects.copy()
    fake.objects.clear()
    assert "벌써 받았다고 하지 마세요" in receive(client, sent, job["id"])
    fake.objects.update(slow)
    wait_for_job(client, "completed")


def test_only_a_video_aws_still_has_can_be_received_again(studio):
    client, sent, fake = studio()
    fake.refuse[BEDROCK, "POST"] = refusal(403, "AccessDeniedException")
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    for job_id in (job["id"], "task_none"):
        assert "다시 받을 수 없습니다" in receive(client, sent, job_id)
    fake.refuse.clear()
    fake.refuse[BEDROCK, "GET"] = refusal(403, "AccessDeniedException")
    order(client, sent)
    wait_for_log(client, "video.started")
    (_, job) = sorted(wait_for_job(client, "failed", 2), key=lambda job: job["created_at"])
    date_log(client, datetime.now(UTC) - timedelta(days=3, seconds=1))
    assert "3일이 지나지 않은" in receive(client, sent, job["id"])


def test_a_video_is_not_received_twice_at_once(studio):
    client, sent, fake = studio()
    order(client, sent)
    (job,) = wait_for_job(client, "running")
    assert "아직 만들거나 받는 중" in receive(client, sent, job["id"])

    cancel_last(client)
    again = client.app.state.runtime.videos.receive_again

    async def ask_twice():
        asked = [again({"job_id": job["id"]}) for _ in range(2)]
        return await asyncio.gather(*asked, return_exceptions=True)

    first, second = client.portal.call(ask_twice)
    assert "영상을 다시 받습니다" in first and "아직 만들거나 받는 중" in str(second)
    fake.finish_video()
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert len(files_in_chat(client)) == len(fake.orders) == 1


def test_a_video_that_never_comes_is_given_up(studio, monkeypatch):
    monkeypatch.setattr(videos, "LONGEST", timedelta(seconds=0.2))
    client, sent, _ = studio()
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert "영상을 받지 못했습니다" in job["error"] and "3일" in job["error"]


def drop_while_writing(client, monkeypatch, action):
    """영상의 그 일을 적으려 할 때 DB 가 두 번 끊긴다."""
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    store = client.app.state.runtime.store
    write, drop = store.add_audit, disconnect(store, times=2)

    async def add_audit(*entry):
        if entry[1] == action:
            await drop()
        await write(*entry)

    monkeypatch.setattr(store, "add_audit", add_audit)


def test_a_video_aws_took_is_received_though_the_database_drops(studio, monkeypatch):
    client, sent, fake = studio()
    drop_while_writing(client, monkeypatch, "video.started")
    order(client, sent)
    wait_for_log(client, "video.started")
    assert video_log(client) == ["video.sent", "video.started"]
    fake.finish_video()
    wait_for_job(client, "completed")
    assert last_message(client)["attachments"][0]["name"] == "빵집 소개.mp4"
    assert len(fake.orders) == 1


def test_a_video_aws_refused_costs_nothing_though_the_database_drops(studio, monkeypatch):
    client, sent, fake = studio(video_daily_count=1)
    drop_while_writing(client, monkeypatch, "video.refused")
    fake.refuse[BEDROCK, "POST"] = refusal(403, "AccessDeniedException")
    order(client, sent)
    (job,) = wait_for_job(client, "failed")
    assert "권한이 없습니다" in job["error"] and "돈이 나갔을" not in job["error"]
    assert video_log(client) == ["video.sent", "video.refused"]
    fake.refuse.clear()
    assert "영상 만들기" in card(client, sent)["summary"]


def test_a_canceled_video_is_still_paid_for(studio):
    client, sent, fake = studio(video_daily_count=1)
    order(client, sent)
    wait_for_video(fake)
    assert "영상의 값은 취소해도 든다고" in cancel_last(client)
    fake.finish_video()
    time.sleep(0.1)
    assert jobs(client, "canceled") and last_message(client)["text"].startswith("네")
    assert "1개를 모두 맡겼습니다" in refused(client, sent)


def test_a_video_goes_on_after_a_restart(studio):
    client, sent, fake = studio()
    order(client, sent)
    wait_for_log(client, "video.started")
    restart(client)
    restart(client)
    # 다시 켠 뒤에도 보이고 취소할 수 있다.
    listed = client.app.state.runtime.tools.get("list_background_jobs").handler
    assert "하는 중, 영상을 만드는 중" in client.portal.call(listed, {})
    fake.finish_video()
    wait_for_job(client, "completed")
    wait_until_idle(client)
    restart(client)
    texts = messages(client, MAIN_CONVERSATION_ID)
    assert texts.count("'빵집 소개' 영상을 만들었습니다.") == 1
    assert not any("끝내지 못했습니다" in text for text in texts)
    assert sum("다 만들었습니다" in body for _, body in notices(client)) == 1
    assert len(fake.orders) == 1 and video_log(client) == ["video.sent", "video.started"]


def test_a_video_aws_had_not_taken_before_a_restart_is_told_and_counted(studio, monkeypatch):
    client, sent, fake = studio(video_daily_count=1)
    monkeypatch.setattr(videos, "POLL_SECONDS", 60)
    fake.refuse[BEDROCK, "POST"] = httpx.ConnectError("down")
    order(client, sent)
    restart(client)
    wait_until_idle(client)
    lost = "맡기신 일을 끝내지 못했습니다: '빵집 소개' 영상"
    (text,) = [text for text in messages(client, MAIN_CONVERSATION_ID) if lost in text]
    assert "돈이 나갔을 수 있어" in text and "부탁해" not in text
    assert "1개를 모두 맡겼습니다" in refused(client, sent)


def test_an_answer_that_goes_on_after_a_restart_does_not_order_again(studio):
    client, sent, fake = studio()
    ran, _ = add_gate(client)
    replies = [film(), tool_reply("slow"), film(), text_reply("만들고 있어요")]
    client.app.state.runtime.router = replay(client, replies, sent)
    task_id = send(client, "영상 만들고 찾아 줘").json()["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    decide(client, approval_id, "approve")
    wait_until_running(ran)
    wait_for_log(client, "video.started")
    restart(client)
    assert "만들고 있어요" in wait_for_task(client, task_id, "completed")["result"]
    assert "create_video" not in offered(sent[-1]) and len(fake.orders) == 1
    # 그림과 달리 이어서 만들고 있으므로 멈췄다고 하지 않는다.
    assert "함께 멈췄고" not in note_of(sent[-1])
    fake.finish_video()
    wait_for_job(client, "completed")


def test_an_answer_that_goes_on_after_a_restart_tells_about_the_money(studio, monkeypatch):
    client, sent, fake = studio()
    monkeypatch.setattr(videos, "POLL_SECONDS", 60)
    fake.lose = 1
    ran, _ = add_gate(client)
    replies = [film(), tool_reply("slow"), text_reply("끝")]
    client.app.state.runtime.router = replay(client, replies, sent)
    task_id = send(client, "영상 만들고 찾아 줘").json()["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    decide(client, approval_id, "approve")
    wait_until_running(ran)
    wait_for_video(fake)
    restart(client)
    wait_for_task(client, task_id, "completed")
    note = note_of(sent[-1])
    assert "돈이 나갔을 수 있어" in note and "함께 멈췄고" not in note


def leave_a_video(client):
    """영상을 끄기 전에 맡겨 아직 받지 못한 영상."""
    runtime = client.app.state.runtime

    async def left_over():
        task = await runtime.store.create_task(
            kind="background", conversation_id=MAIN_CONVERSATION_ID, title="'빵집 소개' 영상"
        )
        uri = f"s3://{BUCKET}/video/{task.id}"
        arn = await runtime.videos.aws.start_video(task.id, videos.MODEL, {}, uri)
        started = {"arn": arn, "title": "빵집 소개"}
        await runtime.store.add_audit("system", videos.STARTED, task.id, started)

    client.portal.call(left_over)


def test_a_video_is_received_after_videos_are_turned_off(studio):
    client, _, fake = studio(video_daily_count=0)
    leave_a_video(client)
    restart(client)
    fake.finish_video()
    wait_for_job(client, "completed")
    assert last_message(client)["attachments"][0]["name"] == "빵집 소개.mp4"


def test_a_video_can_be_received_again_after_videos_are_turned_off(studio):
    client, sent, fake = studio(video_daily_count=0)
    leave_a_video(client)
    date_log(client, datetime.now(UTC) - videos.KEPT - timedelta(seconds=1))
    restart(client)
    assert client.app.state.runtime.tools.get("receive_video") is None
    fake.finish_video()

    leave_a_video(client)
    fake.refuse[BEDROCK, "GET"] = refusal(403, "AccessDeniedException")
    restart(client)
    job = max(wait_for_job(client, "failed", 2), key=lambda job: job["created_at"])
    assert '"다시 받아 줘" 라고 하면' in job["error"]
    fake.refuse.clear()
    fake.finish_video(2)
    call = tool_reply("receive_video", json.dumps({"job_id": job["id"]}))
    client.app.state.runtime.router = replay(client, [call, text_reply("네")], sent)
    ask(client, "그 영상 다시 받아 줘")
    assert "receive_video" in offered(sent[-1]) and "create_video" not in offered(sent[-1])
    rules = sent[-1]["messages"][0]["content"]
    assert media.NO_VIDEO in rules and media.TAKEN_ONLY in rules
    assert "대화에 올렸습니다" in told(sent)
    assert len(files_in_chat(client)) == 1


def test_a_card_from_before_a_restart_still_makes_the_video(studio):
    client, sent, fake = studio()
    approval = card(client, sent)
    restart(client)
    decide(client, approval["id"], "approve")
    wait_for_task(client, approval["task_id"], "completed")
    wait_for_video(fake)
    fake.finish_video()
    wait_for_job(client, "completed")


def test_videos_can_be_turned_off_without_pictures(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")], **AWS, video_daily_count=0)
    ask(client, "안녕")
    assert "create_image" in offered(sent[-1])
    assert not {"create_video", "receive_video"} & offered(sent[-1])
    assert media.NO_VIDEO not in sent[-1]["messages"][0]["content"]
    ask(client, "빵집 영상 만들어 줘")
    assert media.NO_VIDEO in sent[-1]["messages"][0]["content"]
    ask(client, "빵집 배너 그려 줘", conversation_id=None)
    assert NO_VIDEOS in about(client) and NO_IMAGES not in about(client)


def test_a_video_cannot_be_uploaded(studio):
    client, _, _ = studio()
    assert upload(client, "a.mp4", MP4).status_code == 422
