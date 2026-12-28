"""그림 만들기: 사용자의 AWS 에 올린 그림 모델에 맡기고, 다 되면 부탁한 대화에 붙인다.

그림 서버는 쓰지 않으면 꺼져 있고 맡긴 요청이 켠다. 켜고 끄는 일은 AWS 가 하므로(deploy/aws) 이 서버가 멈춰도
GPU 가 켜진 채 남지 않는다. 여기서는 하루 장수와 켜 두는 시간을 넘는 부탁을 받지 않는다.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from . import schemas as s
from .agent import CREATE_IMAGE, WRITE_ON_IMAGE
from .aws import Aws, AwsError, AwsUnreachable
from .config import Settings
from .events import utcnow
from .files import FileRecord, FileRejected, image_part, read_upload
from .jobs import BackgroundJobs, Job, job_origin
from .lettering import PARAMETERS, PLAIN, Draw, Lettering, lettering_in, put_text, without_text
from .router import ToolSpec
from .store import Store, new_id
from .tools.memory import DISPLAY_ZONE
from .tools.registry import Tool, ToolError

logger = logging.getLogger("open_pickle")

# deploy/aws/setup.sh 가 만드는 SageMaker 엔드포인트
ENDPOINT = "open-pickle-image"
# 새로 그리기와 고치기를 함께 받는 주소
ROUTE = "route=/v1/chat/completions"
# 모두 약 100만 화소다. 모델은 16의 배수만 받는다.
SIZES = {
    "1:1": (1024, 1024),
    "4:3": (1152, 864),
    "3:4": (864, 1152),
    "3:2": (1248, 832),
    "2:3": (832, 1248),
    "16:9": (1344, 768),
    "9:16": (768, 1344),
}
PROMPT_MAX_CHARS = 6_000
# 서버가 글자를 얹을 자리를 비워 두게 한다.
ROOM_FOR_TEXT = {"top": "upper third", "center": "middle", "bottom": "lower third"}
NO_WRITING = (
    "\nThe {place} of the picture is plain, uncluttered background. "
    "There is no writing anywhere in the picture."
)
TITLE_MAX_CHARS = 60
# FLUX.2 [klein] 이 한 번에 참고하는 사진 수
MAX_PHOTOS = 4
# 서버가 이 안에 켜지지 않으면 AWS 가 요청을 버린다. 그래야 늦게 켜져 아무도 기다리지 않는 그림을 그리지 않는다.
START_SECONDS = 30 * 60
DRAW_SECONDS = 5 * 60
LONGEST = timedelta(seconds=START_SECONDS + DRAW_SECONDS + 60)
POLL_SECONDS = 5.0
# 감사 로그에 남기는, 그림 하나를 맡긴 때와 끝난 때, 끝을 보지 않고 그만 기다린 때
SENT = "image.sent"
DONE = "image.done"
LEFT = "image.left"

MEDIA_ASKED = re.compile(
    "그림|그려|그리기|이미지|사진|일러스트|로고|포스터|배너|썸네일|영상|비디오|애니메이션"
    "|image|picture|photo|logo|video",
    re.IGNORECASE,
)
NOT_LINKED = (
    "그림과 영상 만들기는 아직 연결되지 않았다. 부탁받으면 아직 연결되지 않아 만들 수 없다고 말하고, "
    "글자로 그리거나 다른 파일로 대신하지 않는다."
)
NO_VIDEO = "영상 만들기는 아직 연결되지 않았다. 부탁받으면 그렇게 말하고 그림으로 대신하지 않는다."
ONLY_IN_CHAT = "그림은 사용자가 대화에서 부탁할 때만 만들 수 있고 지금은 만들 수 없다."


class ImageFailed(Exception):
    """그림을 받지 못했다. 메시지는 사용자에게 그대로 보여 준다."""


@dataclass(frozen=True)
class Drawn:
    file: FileRecord
    # 글자를 얹었으면 그 전의 그림. 사용자에게는 보이지 않고, 글자나 그림을 고칠 때 쓴다.
    plain: FileRecord | None = None
    # 답에 덧붙일 말
    note: str = ""


def media_rule(said: str, linked: bool, here: bool) -> str:
    """그림과 영상을 부탁받았을 때 할 말. linked 는 서버에 연결했는지, here 는 지금 쓸 수 있는지이다.

    모든 요청이 길어지지 않게 그런 말(said)을 했을 때만 돌려준다.
    """
    if not MEDIA_ASKED.search(said):
        return ""
    if not linked:
        return NOT_LINKED
    return NO_VIDEO if here else f"{ONLY_IN_CHAT} {NO_VIDEO}"


def image_report(title: str, why: str, failed: bool) -> str:
    report = f"{title}을 만들지 못했습니다." if failed else f"{title}을 만들었습니다."
    return f"{report}\n\n{why}" if why else report


def image_record(drawn: Drawn) -> str:
    """대화에 남길 툴 기록. 다음 답에서 이 그림을 다시 보거나 고칠 수 있게 file_id 를 적는다."""
    record = f"{CREATE_IMAGE}: 다 그려 대화에 붙였습니다: {drawn.file.id}: {drawn.file.name}"
    if drawn.plain is None:
        return record
    return (
        f"{record}. 글자를 넣기 전 그림은 {drawn.plain.id} 이다. 글자를 고칠 때는 {WRITE_ON_IMAGE} 에, 그림을 고칠 "
        f"때는 {CREATE_IMAGE} 에 이것을 넣는다"
    )


def _text(arguments: dict[str, Any], name: str, limit: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} 을 적어 주세요")
    if len(value) > limit:
        raise ToolError(f"{name} 은 {limit:,}자 이하여야 합니다")
    return value.strip()


def _describe(arguments: dict[str, Any]) -> str:
    """승인 카드의 제목. 외부 글을 읽은 대화에서만 묻는다."""
    photos = arguments.get("file_ids")
    sent = f" · 사진 {len(photos)}장을 AWS 로 보냄" if isinstance(photos, list) and photos else ""
    return f"그림 그리기 · {arguments.get('title')}{sent}"


def _picture_in(body: bytes) -> bytes:
    try:
        parts = json.loads(body)["choices"][0]["message"]["content"]
        url = next(part["image_url"]["url"] for part in parts if part.get("type") == "image_url")
        return base64.b64decode(url.partition(",")[2], validate=True)
    except (ValueError, LookupError, TypeError, AttributeError, StopIteration):
        raise ImageFailed("그림 서버의 답에 그림이 없습니다") from None


class ImageMaker:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        jobs: BackgroundJobs,
        run: Callable[[Job, Callable[[], Awaitable[Drawn]]], Awaitable[None]],
        redact: Callable[[str], str],
        draw_text: Draw,
    ) -> None:
        self._settings = settings
        self._store = store
        self._jobs = jobs
        self._run = run
        self._redact = redact
        self._draw_text = draw_text
        self.aws = Aws(settings.aws_access_key_id, settings.aws_secret_access_key)
        self._warm_up = timedelta(minutes=settings.image_warm_up_minutes)
        self._keep_warm = timedelta(minutes=settings.image_keep_warm_minutes)
        # 상한을 확인하고 적는 사이에 다른 부탁이 끼어들지 않게 한다.
        self._counting = asyncio.Lock()

    async def start(self, arguments: dict[str, Any]) -> str:
        if job_origin.get() is None:
            raise ToolError(ONLY_IN_CHAT)
        title = " ".join(_text(arguments, "title", TITLE_MAX_CHARS).split())
        prompt = _text(arguments, "prompt", PROMPT_MAX_CHARS)
        if self._redact(title + prompt) != title + prompt:
            raise ToolError("볼트에 있는 값은 그림에 넣을 수 없습니다")
        if lettering := lettering_in(arguments, self._redact):
            prompt += NO_WRITING.format(place=ROOM_FOR_TEXT[lettering.position])
        body = self._request(prompt, arguments.get("ratio"), await self._photos(arguments))
        self._jobs.check_room()
        drawing_id = new_id("image")
        key = f"in/{drawing_id}.json"
        try:
            async with self._counting:
                is_on = await self._is_on()
                count = await self._check_limits(is_on)
                try:
                    await self.aws.put(self._settings.image_bucket, key, body)
                    await self._store.add_audit("system", SENT, drawing_id, {})
                    job = await self._jobs.begin(
                        f"'{title}' 그림",
                        lambda job: self._work(job, drawing_id, key, title, lettering),
                        doing="그리는 중" if is_on else "그림 서버를 켜는 중",
                        if_canceled="그림 서버를 켠 비용은 취소해도 든다고 짧게 함께 알리세요.",
                    )
                except BaseException:
                    await self._discard(key)
                    raise
        except AwsError as exc:
            raise ToolError(str(exc)) from None
        wait = (
            "그림 서버가 켜져 있어 1~2분쯤 걸립니다"
            if is_on
            else f"그림 만드는 서버를 켜는 중입니다(약 {self._settings.image_warm_up_minutes}분)"
        )
        return (
            f"{wait} (job_id: {job.id}, 오늘 {count + 1}/{self._settings.image_daily_count}장). 다 되면 그림이 이 "
            "대화에 올라오고 알림이 갑니다. 얼마나 걸리는지만 짧게 답하고, 벌써 만들었다고 하지 마세요."
        )

    async def _photos(self, arguments: dict[str, Any]) -> list[bytes]:
        file_ids = arguments.get("file_ids") or []
        if not isinstance(file_ids, list) or len(file_ids) > MAX_PHOTOS:
            raise ToolError(f"file_ids 에는 사진을 {MAX_PHOTOS}장까지 넣을 수 있습니다")
        photos = []
        for file_id in file_ids:
            file = await self._store.get_file(str(file_id))
            if file is None or file.message_id is None:
                raise ToolError(f"그런 파일이 없습니다: {file_id}. file_search 로 file_id 를 찾으세요")
            if file.kind != "image":
                raise ToolError(f"사진만 고칠 수 있습니다: {file.name}")
            photos += without_text(file).images
        return photos

    def _request(self, prompt: str, ratio: object, photos: Iterable[bytes]) -> bytes:
        """비율을 적지 않으면 새 그림은 정사각형, 고친 그림은 첫 사진의 비율이 된다."""
        options: dict[str, int] = {}
        if self._settings.image_steps:
            options["num_inference_steps"] = self._settings.image_steps
        if ratio:
            if ratio not in SIZES:
                raise ToolError(f"ratio 는 {', '.join(SIZES)} 가운데 하나여야 합니다")
            options["width"], options["height"] = SIZES[ratio]
        parts = [{"type": "text", "text": prompt}, *map(image_part, photos)]
        body = {
            "model": self._settings.image_model,
            "messages": [{"role": "user", "content": parts}],
            "extra_body": options,
        }
        return json.dumps(body).encode()

    async def _is_on(self) -> bool:
        endpoint = await self.aws.endpoint(ENDPOINT)
        status = endpoint.get("EndpointStatus")
        if status not in ("InService", "Updating", "SystemUpdating"):
            raise ToolError(f"그림 서버를 지금은 쓸 수 없습니다 (AWS 의 상태: {status})")
        variants = endpoint.get("ProductionVariants") or [{}]
        return bool(variants[0].get("CurrentInstanceCount"))

    async def _check_limits(self, is_on: bool) -> int:
        """한 장 더 그려도 되면 오늘 맡긴 장수를 돌려준다."""
        now = utcnow()
        day = now.astimezone(DISPLAY_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
        logged: dict[str, dict[str, datetime]] = {SENT: {}, DONE: {}, LEFT: {}}
        since = day - LONGEST - self._keep_warm
        for action, drawing_id, at in await self._store.list_audit_since(since, *logged):
            logged[action][drawing_id] = at
        count = sum(at >= day for at in logged[SENT].values())
        if count >= self._settings.image_daily_count:
            raise ToolError(f"오늘 만들 수 있는 그림 {count}장을 모두 맡겼습니다. 자정이 지나면 다시 됩니다")

        def end(drawing_id: str, sent: datetime) -> datetime:
            if done := logged[DONE].get(drawing_id):
                return done
            # AWS 의 줄에 선 요청은 거둘 수 없어, 취소해도 GPU 는 켜지고 그 차례까지 간다.
            if left := logged[LEFT].get(drawing_id):
                return max(left, sent + self._warm_up + timedelta(seconds=DRAW_SECONDS))
            # 아직 그리고 있거나 서버가 멈춰 결과를 받지 못한 것이다.
            return min(sent + LONGEST, max(now, sent + self._warm_up))

        runs = [(sent, end(drawing_id, sent)) for drawing_id, sent in logged[SENT].items()]
        runs.append((now, now if is_on else now + self._warm_up))
        limit = self._settings.image_daily_minutes
        if self._time_on(runs, day) > timedelta(minutes=limit):
            raise ToolError(
                f"그림 서버는 하루에 {limit}분까지 켜 둡니다. 오늘 남은 시간이 모자라 더 그릴 수 없습니다. "
                "자정이 지나면 다시 됩니다"
            )
        return count

    def _time_on(self, runs: Iterable[tuple[datetime, datetime]], day: datetime) -> timedelta:
        """day 부터 서버가 켜져 있는 시간. 그린 뒤에도 잠시 켜 두고, 겹치는 시간은 한 번만 센다."""
        total, until = timedelta(), day
        for began, ended in sorted(runs):
            off = ended + self._keep_warm
            total += max(off - max(began, until), timedelta())
            until = max(until, off)
        return total

    async def _work(
        self, job: Job, drawing_id: str, key: str, title: str, lettering: Lettering | None
    ) -> None:
        """그리기를 시작하지 못하고 끝나도 AWS 에 올린 사진을 지운다."""

        async def make() -> Drawn:
            picture = await self._draw(drawing_id, key, title)
            return await self._letter(picture, title, lettering) if lettering else Drawn(picture)

        try:
            await self._run(job, make)
        finally:
            await self._discard(key)

    async def _letter(self, picture: FileRecord, title: str, lettering: Lettering) -> Drawn:
        """글자를 얹지 못해도 돈을 들여 그린 그림은 남긴다."""
        try:
            file = await put_text(
                self._draw_text, picture, lettering, file_id=new_id("file"), title=title
            )
        except Exception:
            logger.exception("could not put text on an image: %s", picture.id)
            note = "글자를 넣지 못해 그림만 올립니다. 글자를 다시 넣어 달라고 하면 이 그림에 넣겠습니다."
            return Drawn(picture, note=note)
        return Drawn(file, plain=replace(picture, name=f"{title}{PLAIN}.png"))

    async def _discard(self, *keys: str) -> None:
        for key in keys:
            with suppress(AwsError):
                await self.aws.delete(self._settings.image_bucket, key)

    async def _draw(self, drawing_id: str, key: str, title: str) -> FileRecord:
        """그림이 나올 때까지 기다린다. 어떻게 끝나든 받은 그림을 AWS 에서 지운다."""
        bucket = self._settings.image_bucket
        results: list[str] = []
        end = DONE
        try:
            output, failure = await self.aws.invoke_later(
                ENDPOINT,
                f"s3://{bucket}/{key}",
                ROUTE,
                wait=START_SECONDS,
                run=DRAW_SECONDS,
            )
            results = [uri.removeprefix(f"s3://{bucket}/") for uri in (output, failure)]
            data = _picture_in(await self._result(*results))
            file_id = drawing_id.replace("image", "file")
            file = await read_upload(file_id, f"{title}.png", data)
            if file.kind != "image":
                raise ImageFailed("그림 서버의 답에 그림이 없습니다")
            return file
        except asyncio.CancelledError:
            end = LEFT
            raise
        except AwsError as exc:
            end = LEFT
            raise ImageFailed(str(exc)) from None
        except FileRejected:
            raise ImageFailed("그림 서버가 보낸 그림이 손상되어 열지 못했습니다") from None
        finally:
            try:
                await self._store.add_audit("system", end, drawing_id, {})
            except Exception:
                logger.exception("could not record the end of an image: %s", drawing_id)
            await self._discard(*results)

    async def _result(self, output: str, failure: str) -> bytes:
        bucket = self._settings.image_bucket
        clock = asyncio.get_running_loop().time
        began = clock()
        while clock() - began < LONGEST.total_seconds():
            with suppress(AwsUnreachable):
                if (body := await self.aws.get(bucket, output)) is not None:
                    return body
                if await self.aws.get(bucket, failure) is not None:
                    break
            await asyncio.sleep(POLL_SECONDS)
        if clock() - began >= START_SECONDS:
            raise ImageFailed(
                f"그림 서버가 {START_SECONDS // 60}분 안에 켜지지 않았습니다. AWS 에 남은 GPU 가 없을 때 그럴 수 "
                "있으니 나중에 다시 부탁해 주세요"
            )
        raise ImageFailed("그림 서버가 이 그림을 그리지 못했습니다. 설명이나 사진을 바꿔 다시 부탁해 주세요")

    def tool(self) -> Tool:
        return Tool(
            ToolSpec(
                CREATE_IMAGE,
                "그림을 새로 그리거나 사진을 고친다. 사용자가 그림, 이미지, 포스터, 배너, 로고를 만들어 달라거나 붙인 "
                "사진을 바꿔 달라고 할 때 쓴다. 한 번에 한 장이고 뒤에서 그려 끝나면 저절로 대화에 올라오므로, 기다리거나 "
                "다시 부르지 않는다. 설명과 file_ids 의 사진은 사용자의 AWS 로 나간다. 고치거나 이어서 바꿀 때는 그 "
                "사진이나 앞서 만든 그림의 file_id 를 넣는다. 배너, 초대장, 포스터에 넣을 글자는 text 에 적으면 서버가 한글 "
                "글꼴로 얹어 틀리지 않는다. 글자만 고칠 때는 write_on_image 를 쓴다. 간판이나 책 표지처럼 그림 속에 "
                "녹아든 글자를 부탁받을 때만 prompt 에 적고, 그런 글자는 틀릴 수 있고 한글은 거의 틀린다고 함께 "
                "알린다. 실제 사람을 속이거나 해치는 그림과 성적인 그림은 만들지 "
                "않는다.",
                {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "무슨 그림인지 짧게. 예: 가게 오픈 배너"},
                        "prompt": {
                            "type": "string",
                            "description": "그릴 것을 묘사하는 자세한 영어 글. 짧으면 밋밋한 그림이 나오므로 매체와 화풍, "
                            "배경, 조명, 구도, 대상마다의 색과 재질과 위치를 모두 적는다. text 에 적은 글자는 "
                            "여기에 적지 않는다. 사진을 고칠 때는 무엇을 어떻게 바꿀지와 그대로 "
                            "둘 것을 적고, 사진은 순서대로 the first image, the second image 라고 부른다",
                        },
                        "ratio": {
                            "type": "string",
                            "enum": list(SIZES),
                            "description": "가로:세로. 비우면 새 그림은 1:1, 고친 그림은 첫 사진의 비율",
                        },
                        "file_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": MAX_PHOTOS,
                            "description": "고치거나 참고할 사진. file_ 로 시작하는 id",
                        },
                        **PARAMETERS,
                    },
                    "required": ["title", "prompt"],
                },
            ),
            s.RiskLevel.LOW,
            self.start,
            title="그림 그리기 시작",
            changes=True,
            confirm_after_untrusted=True,
            asked_with=MEDIA_ASKED.pattern,
            pictures_argument="file_ids",
            optional=True,
            describe=_describe,
        )
