"""영상 만들기: Bedrock 의 Luma Ray2 에 맡기고, 다 되면 부탁한 대화에 붙인다.

한 번에 몇 달러가 들어 부를 때마다 승인을 받고, 하루 개수와 한 달 금액을 넘는 부탁은 묻기 전에 거절한다. 돈은
맡길 때 나가므로, 서버가 다시 시작해도 맡긴 영상은 이어서 받고, 받지 못했으면 그 사실을 알리고 다시 받게 한다.
맡겼는지 모를 때는 쓴 돈으로 센다.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import Any

from PIL import Image

from . import schemas as s
from .agent import CREATE_VIDEO, RECEIVE_VIDEO
from .aws import MAX_VIDEO_BYTES, Aws, AwsBusy, AwsError, AwsUnreachable
from .config import Settings
from .events import utcnow
from .files import FileRejected, video_file
from .jobs import FINISHED, BackgroundJobs, Job, job_origin
from .media import ONLY_IN_CHAT, Made, MediaFailed, photo_of, text_in, title_in
from .router import ToolSpec
from .store import Store
from .tools.memory import DISPLAY_ZONE
from .tools.registry import Line, Plain, Tool, ToolError

logger = logging.getLogger(__name__)

MODEL = "luma.ray-v2:0"
# 1초에 드는 달러 (us-west-2, 2026년 12월)
PRICES = {"540p": 0.75, "720p": 1.50}
SECONDS = (5, 9)
RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "9:21")
# 모델은 300토큰까지 받는다. 영어 한 토큰은 네 글자쯤이다.
PROMPT_MAX_CHARS = 1_200
# 첫 장면으로 쓸 사진의 가로와 세로 가운데 짧은 쪽
MIN_PHOTO_SIDE = 512
# 보통 5초는 2~5분, 9초는 4~8분 걸린다.
LONGEST = timedelta(minutes=30)
POLL_SECONDS = 10.0
SEND_TRIES = 5
DOWNLOAD_SECONDS = 180.0
# S3 에 남는 동안은 서버가 다시 시작해도 받을 수 있다.
KEPT = timedelta(days=3)
# 이미 다 만든 영상을 다시 받을 때 답하기 전에 기다리는 시간
RECEIVE_SECONDS = 30.0
# 감사 로그에 맡긴 일의 id 로 남기는, 영상을 맡기려 할 때와 AWS 가 받았을 때와 받지 않았을 때
SENT = "video.sent"
STARTED = "video.started"
REFUSED = "video.refused"
IF_CANCELED = "이미 맡긴 영상의 값은 취소해도 든다고 짧게 함께 알리세요."
ONE_AT_A_TIME = (
    "지금 다른 영상을 만드는 중입니다. AWS 는 한 번에 하나만 만들고, 취소한 영상도 끝까지 만듭니다. 몇 분 뒤 끝나면 다시 "
    "부탁해 주세요"
)
NOT_TAKEN = (
    "AWS 가 지금은 영상을 받지 않습니다. 앞서 맡긴 영상을 아직 만드는 중일 수 있으니 몇 분 뒤 다시 부탁해 주세요. 이번 "
    "영상은 맡기지 않아 돈이 들지 않았습니다"
)
MAYBE_PAID = (
    "영상을 맡겼는지 알 수 없습니다. 맡겼으면 돈이 나갔을 수 있어 이번 달에 쓴 돈으로 세었습니다. 또 만들면 값이 한 번 더 들 "
    "수 있습니다"
)
RECEIVE_AGAIN = (
    f"값은 이미 들었고, 영상은 맡긴 때부터 {KEPT.days}일 동안 AWS 의 S3 에 있습니다. 그 안에 \"다시 받아 줘\" 라고 하면 "
    "돈을 더 들이지 않고 다시 받아 봅니다"
)


@dataclass(frozen=True)
class Order:
    title: str
    prompt: str
    seconds: int
    quality: str
    ratio: str | None
    photo: str | None

    @property
    def usd(self) -> float:
        return PRICES[self.quality] * self.seconds


def _choice(arguments: dict[str, Any], name: str, choices: tuple[Any, ...], default: Any) -> Any:
    value = arguments.get(name) or default
    if value is not None and value not in choices:
        raise ToolError(f"{name} 은 {', '.join(map(str, choices))} 가운데 하나여야 합니다")
    return value


def _order(arguments: dict[str, Any]) -> Order:
    return Order(
        title=title_in(arguments),
        prompt=text_in(arguments, "prompt", PROMPT_MAX_CHARS),
        seconds=_choice(arguments, "seconds", SECONDS, SECONDS[0]),
        quality=_choice(arguments, "quality", tuple(PRICES), "540p"),
        ratio=_choice(arguments, "ratio", RATIOS, None),
        photo=arguments.get("file_id") or None,
    )


@contextmanager
def _telling(cost: str) -> Iterator[None]:
    """돈이 나갔을 수 있는 뒤에 실패하면 무슨 까닭이든 그 사실을 함께 알린다."""
    try:
        yield
    except MediaFailed:
        raise
    except (AwsError, FileRejected) as exc:
        raise MediaFailed(f"{exc}. {cost}") from None
    except Exception:
        logger.exception("could not make a video")
        raise MediaFailed(f"서버 내부 오류로 처리하지 못했습니다. {cost}") from None


async def may_have_paid(store: Store, task_id: str) -> bool:
    """AWS 에 보낸 영상인지. 받지 않았다고 AWS 가 답한 것만 뺀다."""
    log = {action for action, _ in await store.task_log(task_id)}
    return SENT in log and REFUSED not in log


class VideoMaker:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        jobs: BackgroundJobs,
        run: Callable[[Job, str, Callable[[], Awaitable[Made]]], Awaitable[None]],
        redact: Callable[[str], str],
        when_store_answers: Callable[[Callable[[], Awaitable[None]]], Awaitable[None]],
    ) -> None:
        self._settings = settings
        self._store = store
        self._jobs = jobs
        self._run = run
        self._redact = redact
        self._when_store_answers = when_store_answers
        self.aws = Aws(settings.aws_access_key_id, settings.aws_secret_access_key)
        # 확인하고 맡기는 사이에 다른 부탁이 끼어들지 않게 한다.
        self._starting = asyncio.Lock()
        # 이 서버가 마지막으로 맡아 만드는 영상
        self._making: asyncio.Task[None] | None = None

    async def describe(self, arguments: dict[str, Any]) -> str:
        """승인 카드의 제목. 얼마를 쓰고 무엇을 보내는지 알고 승인하게 하고, 잘려도 금액은 보이게 한다."""
        order = _order(arguments)
        parts = [f"약 ${order.usd:.2f}", "영상 만들기", order.title, f"{order.seconds}초 {order.quality}"]
        if order.photo is not None:
            parts.append(f"AWS 로 보낼 사진: {(await photo_of(self._store, order.photo)).name}")
        return " · ".join(parts)

    async def plain(self, arguments: dict[str, Any]) -> Plain:
        order = _order(arguments)
        lines = [
            Line("영상", order.title, ("title",)),
            Line("금액", f"약 ${order.usd:.2f}"),
            Line("길이", f"{order.seconds}초", ("seconds",)),
            Line("화질", order.quality, ("quality",)),
        ]
        if order.ratio is not None:
            lines.append(Line("비율", order.ratio, ("ratio",)))
        sent = "설명이"
        if order.photo is not None:
            sent = "설명과 사진이"
            photo = await photo_of(self._store, order.photo)
            lines.append(Line("첫 장면", photo.name, ("file_id",)))
            lines.append(Line("사진 ID", order.photo, aside=True))
        lines.append(Line("설명", order.prompt, ("prompt",), long=True))
        return Plain(("돈이 듦", f"{sent} 내 AWS 로 나감"), tuple(lines))

    async def check(self, arguments: dict[str, Any]) -> None:
        """승인을 묻기 전에 할 수 있는 부탁인지 본다."""
        await self._check(_order(arguments))

    async def _check(self, order: Order) -> tuple[int, float]:
        """맡겨도 되면 오늘 맡긴 개수와 이번 달에 쓴 돈을 돌려준다."""
        if self._redact(order.title + order.prompt) != order.title + order.prompt:
            raise ToolError("볼트에 있는 값은 영상에 넣을 수 없습니다")
        if order.photo is not None:
            await self._first_frame(order.photo)
        self._jobs.check_room()
        used = await self._check_limits(order)
        await self._check_free()
        return used

    async def _check_free(self) -> None:
        """AWS 는 이 모델의 영상을 한 번에 하나만 만든다. 취소했거나 다시 켜기 전에 맡긴 것은 AWS 에 묻는다."""
        making = self._making is not None and not self._making.done()
        if not making:
            since = utcnow() - LONGEST
            for *_, detail, _ in (await self._store.list_audit_since(since, STARTED))[-1:]:
                with suppress(AwsError):
                    making = (await self.aws.video_status(detail["arn"]))[0] == "InProgress"
        if making:
            raise ToolError(ONE_AT_A_TIME)

    async def start(self, arguments: dict[str, Any]) -> str:
        if job_origin.get() is None:
            raise ToolError(ONLY_IN_CHAT)
        order = _order(arguments)
        async with self._starting:
            count, spent = await self._check(order)
            request = await self._request(order)
            job = await self._jobs.begin(
                f"'{order.title}' 영상",
                lambda job: self._run(job, CREATE_VIDEO, partial(self._make, job.id, order, request)),
                doing="영상을 만드는 중",
                if_canceled=IF_CANCELED,
            )
            self._making = job.run
        return (
            f"영상을 맡겼습니다 (job_id: {job.id}). 보통 2~8분 걸리고 약 ${order.usd:.2f} 가 듭니다. 오늘 "
            f"{count + 1}/{self._settings.video_daily_count}개, 이번 달 ${spent + order.usd:.2f}/"
            f"${self._settings.video_monthly_usd}. 다 되면 영상이 이 대화에 올라오고 알림이 갑니다. 얼마나 걸리는지만 "
            "짧게 답하고, 벌써 만들었다고 하지 마세요."
        )

    async def _first_frame(self, file_id: str) -> bytes:
        jpeg = (await photo_of(self._store, file_id)).images[0]
        if min(Image.open(io.BytesIO(jpeg)).size) < MIN_PHOTO_SIDE:
            raise ToolError(f"사진이 작습니다. 가로와 세로가 모두 {MIN_PHOTO_SIDE}px 이상이어야 합니다")
        return jpeg

    async def _request(self, order: Order) -> dict[str, Any]:
        request: dict[str, Any] = {
            "prompt": order.prompt,
            "duration": f"{order.seconds}s",
            "resolution": order.quality,
        }
        if order.ratio is not None:
            request["aspect_ratio"] = order.ratio
        if order.photo is not None:
            data = base64.b64encode(await self._first_frame(order.photo)).decode()
            source = {"type": "base64", "media_type": "image/jpeg", "data": data}
            request["keyframes"] = {"frame0": {"type": "image", "source": source}}
        return request

    async def _check_limits(self, order: Order) -> tuple[int, float]:
        """하나 더 만들어도 되면 오늘 맡긴 개수와 이번 달에 쓴 돈을 돌려준다."""
        day = utcnow().astimezone(DISPLAY_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        sent, refused = {}, set()
        for action, task_id, detail, at in await self._store.list_audit_since(
            day.replace(day=1), SENT, REFUSED
        ):
            if action == SENT:
                sent[task_id] = (detail["usd"], at)
            else:
                refused.add(task_id)
        paid = [value for task_id, value in sent.items() if task_id not in refused]
        count = sum(at >= day for _, at in paid)
        spent = sum(usd for usd, _ in paid)
        if count >= self._settings.video_daily_count:
            raise ToolError(
                f"오늘 만들 수 있는 영상 {count}개를 모두 맡겼습니다. 자정이 지나면 다시 됩니다"
            )
        limit = self._settings.video_monthly_usd
        if spent + order.usd > limit:
            raise ToolError(
                f"영상에는 한 달에 ${limit} 까지만 씁니다. 이번 달에 ${spent:.2f} 를 썼고 이 영상은 약 "
                f"${order.usd:.2f} 라 만들 수 없습니다. 더 짧거나 화질이 낮은 영상, 그림은 될 수 있습니다"
            )
        return count, spent

    async def _make(self, task_id: str, order: Order, request: dict[str, Any]) -> Made:
        await self._store.add_audit("system", SENT, task_id, {"usd": order.usd})
        with _telling(MAYBE_PAID):
            arn = await self._send(task_id, request)
            started = {"arn": arn, "title": order.title}
            await self._write(STARTED, task_id, started)
        return await self._receive(task_id, **started)

    async def _write(self, action: str, task_id: str, detail: dict[str, Any]) -> None:
        """AWS 의 답을 적는다. DB 가 끊겼으면 돌아올 때까지 다시 해, 값을 낸 영상을 받을 수 있게 한다."""
        await self._when_store_answers(
            partial(self._store.add_audit, "system", action, task_id, detail)
        )

    async def _send(self, task_id: str, request: dict[str, Any]) -> str:
        """맡긴 영상의 이름. AWS 는 같은 token 을 한 번만 받으므로, 답을 잃으면 다시 보내도 두 번 만들지 않는다."""
        uri = f"s3://{self._settings.image_bucket}/video/{task_id}"
        lost: AwsUnreachable | None = None
        for left in reversed(range(SEND_TRIES)):
            try:
                return await self.aws.start_video(task_id, MODEL, request, uri)
            except AwsError as exc:
                if isinstance(exc, AwsUnreachable) and not isinstance(exc, AwsBusy):
                    lost = exc
                if lost is None:
                    await self._write(REFUSED, task_id, {})
                    raise MediaFailed(NOT_TAKEN if isinstance(exc, AwsBusy) else str(exc)) from None
                if not left or not isinstance(exc, AwsUnreachable):
                    # 다시 보낸 것은 받지 않았어도 답을 잃은 것은 받았을 수 있다.
                    raise lost from None
            await asyncio.sleep(POLL_SECONDS)
        raise AssertionError

    async def _receive(self, task_id: str, arn: str, title: str) -> Made:
        """영상이 나올 때까지 기다려 받는다. S3 의 사본은 저장하다 멈춰도 다시 받을 수 있게 두고, 3일 뒤 지워진다."""
        clock = asyncio.get_running_loop().time
        until = clock() + LONGEST.total_seconds()
        bucket = self._settings.image_bucket
        with _telling(RECEIVE_AGAIN):
            while clock() < until:
                with suppress(AwsUnreachable):
                    status, folder = await self.aws.video_status(arn)
                    if status == "Failed":
                        raise MediaFailed(
                            "영상 모델이 이 영상을 만들지 못했습니다. 값이 들었을 수 있어 이번 달에 쓴 돈으로 세었습니다. 설명이나 "
                            "사진이 모델의 규칙에 걸렸을 수 있으니 바꿔서 다시 부탁해 주세요"
                        )
                    if status == "Completed":
                        key = folder.removeprefix(f"s3://{bucket}/").strip("/") + "/output.mp4"
                        data = await self.aws.get(
                            bucket, key, seconds=DOWNLOAD_SECONDS, max_bytes=MAX_VIDEO_BYTES
                        )
                        if data is not None:
                            file_id = task_id.replace("task", "file")
                            return Made(video_file(file_id, f"{title}.mp4", data))
                await asyncio.sleep(POLL_SECONDS)
        raise MediaFailed(
            f"{LONGEST.seconds // 60}분이 지나도 영상을 받지 못했습니다. {RECEIVE_AGAIN}"
        )

    async def _taken(self, task_id: str) -> dict[str, str] | None:
        """AWS 가 받았고 S3 에서 아직 지워지지 않았을 영상이면 그 기록(STARTED)."""
        log = await self._store.list_audit_since(utcnow() - KEPT, STARTED)
        return next((detail for _, target, detail, _ in log if target == task_id), None)

    async def any_taken(self) -> bool:
        """다시 받아 달라고 할 수 있는 영상이 남아 있을 수 있는지."""
        return bool(await self._store.list_audit_since(utcnow() - KEPT, STARTED))

    def _go_on(self, task: s.Task, taken: dict[str, str]) -> Job:
        receive = partial(self._receive, task.id, **taken)
        return self._jobs.resume(
            task,
            lambda job: self._run(job, CREATE_VIDEO, receive),
            doing="영상을 만드는 중",
            if_canceled=IF_CANCELED,
        )

    async def resume(self, task: s.Task) -> bool:
        """서버가 다시 시작하기 전에 AWS 가 받은 영상이면 이어서 기다린다."""
        taken = await self._taken(task.id)
        if taken is not None:
            self._go_on(task, taken)
        return taken is not None

    async def receive_again(self, arguments: dict[str, Any]) -> str:
        """값은 냈지만 받지 못하고 끝난 영상을 다시 받는다. 새로 맡기지 않는다."""
        job_id = text_in(arguments, "job_id", 100)
        async with self._starting:
            task = await self._store.get_task(job_id)
            if task is not None and task.status not in FINISHED:
                raise ToolError("아직 만들거나 받는 중입니다. 다 되면 대화에 올라옵니다")
            if task is not None and task.status is s.TaskStatus.COMPLETED:
                raise ToolError("이미 받아 대화에 올린 영상입니다")
            taken = await self._taken(job_id)
            if task is None or taken is None:
                raise ToolError(
                    f"다시 받을 수 없습니다. AWS 가 받은 지 {KEPT.days}일이 지나지 않은 영상만 됩니다. "
                    "list_background_jobs 에서 job_id 를 확인하세요"
                )
            task = await self._store.update_task(job_id, status=s.TaskStatus.RUNNING, error=None)
            job = self._go_on(task, taken)
        # 이미 끝난 영상은 답보다 먼저 올라올 수 있으므로, 받은 뒤에 답하게 한다.
        with suppress(AwsError):
            if (await self.aws.video_status(taken["arn"]))[0] != "InProgress":
                await asyncio.wait({job.run}, timeout=RECEIVE_SECONDS)
        task = await self._store.get_task(job_id) or task
        if task.status is s.TaskStatus.COMPLETED:
            return (
                f"영상을 다시 받아 대화에 올렸습니다 (job_id: {task.id}). 돈은 더 들지 않았습니다. 이번 답 바로 위에 보이므로 "
                "위에 올렸다고 짧게 답하세요. 받는 중이라거나 곧 올라온다고 하지 마세요."
            )
        if task.status in FINISHED:
            raise ToolError(f"다시 받지 못했고, 그 까닭을 대화에 이미 알렸습니다. {task.error}")
        return (
            f"영상을 다시 받습니다 (job_id: {task.id}). 돈은 더 들지 않습니다. 다 받으면 영상이 이 대화에 올라오고 알림이 "
            "갑니다. 벌써 받았다고 하지 마세요."
        )

    def tools(self) -> list[Tool]:
        create = Tool(
            ToolSpec(
                CREATE_VIDEO,
                "짧은 영상을 만들거나, 붙인 사진이나 만든 그림을 움직이게 한다. 사용자가 영상을 만들어 달라고 할 때만 쓴다. "
                f"한 번에 1초당 ${PRICES['540p']}(540p)이나 ${PRICES['720p']:.2f}(720p)가 들어 부를 때마다 사용자가 "
                "금액을 보고 승인한다. 길이나 화질을 말하지 않았으면 정하지 말고 비운다. 뒤에서 만들어 끝나면 저절로 "
                "대화에 올라오므로 기다리거나 다시 부르지 않는다. 설명과 사진은 사용자의 AWS 로 나간다. 소리는 없고, 글자는 "
                "틀리게 나오므로 넣지 않는다. 실제 사람을 속이거나 해치는 영상과 성적인 영상은 만들지 않는다.",
                {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "무슨 영상인지 짧게. 예: 빵집 소개"},
                        "prompt": {
                            "type": "string",
                            "description": "보일 것을 묘사하는 영어 글, 150단어 이내. 대상과 움직임, 카메라의 움직임, "
                            "배경, 조명, 분위기를 적는다. 사진으로 시작하면 무엇이 어떻게 움직일지를 적는다",
                        },
                        "seconds": {
                            "type": "integer",
                            "enum": list(SECONDS),
                            "description": f"길이. 비우면 {SECONDS[0]}초",
                        },
                        "quality": {
                            "type": "string",
                            "enum": list(PRICES),
                            "description": "화질. 비우면 540p",
                        },
                        "ratio": {
                            "type": "string",
                            "enum": list(RATIOS),
                            "description": "가로:세로. 비우면 16:9. 사진으로 시작하면 그 사진과 가장 비슷한 것을 고른다",
                        },
                        "file_id": {
                            "type": "string",
                            "description": "첫 장면으로 쓸 사진이나 그림. file_ 로 시작하는 id",
                        },
                    },
                    "required": ["title", "prompt"],
                },
            ),
            s.RiskLevel.HIGH,
            self.start,
            title="영상 만들기 시작",
            optional=True,
            check=self.check,
            describe=self.describe,
            plain=self.plain,
        )
        return [create, self.receive_tool()]

    def receive_tool(self) -> Tool:
        return Tool(
            ToolSpec(
                RECEIVE_VIDEO,
                "값은 냈지만 받지 못하고 끝난 영상을 AWS 에서 다시 받는다. 사용자가 다시 받아 달라고 할 때 쓴다. 새로 만들지 "
                "않아 돈이 들지 않으므로 create_video 를 다시 부르지 않는다.",
                {
                    "type": "object",
                    "properties": {
                        "job_id": {
                            "type": "string",
                            "description": "그 영상을 맡은 일의 id. list_background_jobs 에서 본다",
                        }
                    },
                    "required": ["job_id"],
                },
            ),
            s.RiskLevel.LOW,
            self.receive_again,
            title="영상 다시 받기",
            changes=True,
        )
