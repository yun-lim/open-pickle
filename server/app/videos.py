"""영상 만들기: Bedrock 의 Luma Ray2 에 맡기고, 다 되면 부탁한 대화에 붙인다.

한 번에 몇 달러가 들어 부를 때마다 승인을 받고, 하루 개수와 한 달 금액을 넘는 부탁은 묻기 전에 거절한다. 돈은
맡길 때 나가므로, 서버가 다시 시작해도 맡긴 영상은 이어서 받는다.
"""
from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import Any

from PIL import Image

from . import schemas as s
from .agent import CREATE_VIDEO
from .aws import MAX_VIDEO_BYTES, Aws, AwsError, AwsUnreachable
from .config import Settings
from .events import utcnow
from .files import FileRejected, video_file
from .jobs import BackgroundJobs, Job, job_origin
from .media import ONLY_IN_CHAT, Made, MediaFailed, photo_of, text_in, title_in
from .router import ToolSpec
from .store import Store, new_id
from .tools.memory import DISPLAY_ZONE
from .tools.registry import Tool, ToolError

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
# 감사 로그에 남기는, 영상 하나를 맡기려 할 때와 AWS 가 받았을 때와 받지 않았을 때
SENT = "video.sent"
STARTED = "video.started"
REFUSED = "video.refused"
IF_CANCELED = "이미 맡긴 영상의 값은 취소해도 든다고 짧게 함께 알리세요."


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


def _describe(arguments: dict[str, Any]) -> str:
    """승인 카드의 제목. 얼마를 쓰는지 알고 승인하게 한다."""
    order = _order(arguments)
    price = f"{order.seconds}초 {order.quality} · 약 ${order.usd:.2f}"
    sent = " · 사진 1장을 AWS 로 보냄" if order.photo else ""
    return f"영상 만들기 · {order.title} · {price}{sent}"


def _order(arguments: dict[str, Any]) -> Order:
    return Order(
        title=title_in(arguments),
        prompt=text_in(arguments, "prompt", PROMPT_MAX_CHARS),
        seconds=_choice(arguments, "seconds", SECONDS, SECONDS[0]),
        quality=_choice(arguments, "quality", tuple(PRICES), "540p"),
        ratio=_choice(arguments, "ratio", RATIOS, None),
        photo=arguments.get("file_id") or None,
    )


class VideoMaker:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        jobs: BackgroundJobs,
        run: Callable[[Job, str, Callable[[], Awaitable[Made]]], Awaitable[None]],
        redact: Callable[[str], str],
    ) -> None:
        self._settings = settings
        self._store = store
        self._jobs = jobs
        self._run = run
        self._redact = redact
        self.aws = Aws(settings.aws_access_key_id, settings.aws_secret_access_key)
        # 상한을 확인하고 적는 사이에 다른 부탁이 끼어들지 않게 한다.
        self._counting = asyncio.Lock()

    async def check(self, arguments: dict[str, Any]) -> None:
        """승인을 묻기 전에 할 수 있는 부탁인지 본다."""
        order = _order(arguments)
        if self._redact(order.title + order.prompt) != order.title + order.prompt:
            raise ToolError("볼트에 있는 값은 영상에 넣을 수 없습니다")
        if order.photo is not None:
            await self._first_frame(order.photo)
        self._jobs.check_room()
        await self._check_limits(order)

    async def start(self, arguments: dict[str, Any]) -> str:
        if job_origin.get() is None:
            raise ToolError(ONLY_IN_CHAT)
        await self.check(arguments)
        order = _order(arguments)
        request = await self._request(order)
        video_id = new_id("video")
        async with self._counting:
            count, spent = await self._check_limits(order)
            await self._store.add_audit("system", SENT, video_id, {"usd": order.usd})
        job = await self._jobs.begin(
            f"'{order.title}' 영상",
            lambda job: self._run(
                job, CREATE_VIDEO, partial(self._make, job.id, video_id, order.title, request)
            ),
            doing="영상을 만드는 중",
            if_canceled=IF_CANCELED,
        )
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
        for action, video_id, detail, at in await self._store.list_audit_since(
            day.replace(day=1), SENT, REFUSED
        ):
            if action == SENT:
                sent[video_id] = (detail["usd"], at)
            else:
                refused.add(video_id)
        paid = [value for video_id, value in sent.items() if video_id not in refused]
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

    async def _make(
        self, task_id: str, video_id: str, title: str, request: dict[str, Any]
    ) -> Made:
        try:
            arn = await self._send(video_id, request)
        except AwsUnreachable:
            raise MediaFailed(
                "AWS 가 답하지 않아 영상을 맡겼는지 알 수 없습니다. 맡겨졌으면 돈이 나갔을 수 있으니 이번 달에 쓴 돈으로 "
                "세었습니다. 잠시 뒤 다시 부탁해 주세요"
            ) from None
        except AwsError as exc:
            await self._store.add_audit("system", REFUSED, video_id, {})
            raise MediaFailed(str(exc)) from None
        started = {"task_id": task_id, "arn": arn, "title": title}
        await self._store.add_audit("system", STARTED, video_id, started)
        return await self._receive(video_id, arn, title)

    async def _send(self, video_id: str, request: dict[str, Any]) -> str:
        uri = f"s3://{self._settings.image_bucket}/video/{video_id}"
        for left in reversed(range(SEND_TRIES)):
            try:
                return await self.aws.start_video(video_id, MODEL, request, uri)
            except AwsUnreachable:
                if not left:
                    raise
                await asyncio.sleep(POLL_SECONDS)
        raise AssertionError

    async def _receive(self, video_id: str, arn: str, title: str) -> Made:
        """영상이 나올 때까지 기다려 받는다. S3 의 사본은 저장하다 멈춰도 다시 받을 수 있게 두고, 3일 뒤 지워진다."""
        clock = asyncio.get_running_loop().time
        until = clock() + LONGEST.total_seconds()
        bucket = self._settings.image_bucket
        try:
            while clock() < until:
                with suppress(AwsUnreachable):
                    status, folder = await self.aws.video_status(arn)
                    if status == "Failed":
                        raise MediaFailed(
                            "영상 모델이 이 영상을 만들지 못했습니다. 설명이나 사진이 모델의 규칙에 걸렸을 수 있으니 바꿔서 "
                            "다시 부탁해 주세요"
                        )
                    if status == "Completed":
                        key = folder.removeprefix(f"s3://{bucket}/").strip("/") + "/output.mp4"
                        data = await self.aws.get(
                            bucket, key, seconds=DOWNLOAD_SECONDS, max_bytes=MAX_VIDEO_BYTES
                        )
                        if data is not None:
                            file_id = video_id.replace("video", "file")
                            return Made(video_file(file_id, f"{title}.mp4", data))
                await asyncio.sleep(POLL_SECONDS)
        except (AwsError, FileRejected) as exc:
            raise MediaFailed(str(exc)) from None
        raise MediaFailed(
            f"{LONGEST.seconds // 60}분이 지나도 영상을 받지 못했습니다. AWS 의 S3 버킷에 3일 동안 남아 있을 수 있습니다"
        )

    async def resume(self, task: s.Task) -> bool:
        """서버가 다시 시작하기 전에 AWS 가 받은 영상이면 이어서 기다린다."""
        for _, video_id, detail, _ in await self._store.list_audit_since(utcnow() - KEPT, STARTED):
            if detail["task_id"] == task.id:
                receive = partial(self._receive, video_id, detail["arn"], detail["title"])
                self._jobs.resume(
                    task,
                    lambda job: self._run(job, CREATE_VIDEO, receive),
                    doing="영상을 만드는 중",
                    if_canceled=IF_CANCELED,
                )
                return True
        return False

    def tool(self) -> Tool:
        return Tool(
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
            describe=_describe,
        )
