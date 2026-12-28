"""답을 쓰는 중에 연결한 앱에 여기까지의 글을 보내고 그 뒤를 잇는다."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .jobs import FINISHED
from .turns import Answer, Turns, answer_message_id


class Relay:
    """연결 하나에 쓰는 중인 답의 조각을 빠짐없이 한 번씩 보낸다.

    연결하기 전에 쓴 글은 여기까지를 한 번에 보내고(replace), 거기 이미 든 조각은 거른다. 느린 연결이라 버스가 버린
    조각이 있으면 다시 여기까지를 보낸다. 앱이 아니라 여기서 맞추므로 차례 번호를 모르는 옛 앱도 그대로 된다.
    """

    def __init__(self, turns: Turns) -> None:
        self._turns = turns
        self._sent: dict[str, int] = {}

    def catch_up(self) -> Iterator[dict[str, Any]]:
        """막 연결한 앱에 보낼, 쓰는 중인 답들의 여기까지의 글."""
        for answer in self._turns:
            if (so_far := self._so_far(answer)) is not None:
                yield so_far

    def fit(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """이 연결에 보낼 이벤트. 이미 보낸 조각이면 None."""
        data = event["data"]
        if event["type"] == "task.updated" and data["task"]["status"] in FINISHED:
            self._sent.pop(data["task"]["id"], None)
        if event["type"] != "chat.delta" or "seq" not in data:
            return event
        task_id, seq = data["task_id"], data["seq"]
        last = self._sent.get(task_id, 0)
        # 글을 통째로 바꾸는 조각은 늘 보내고 거기서부터 다시 센다. 끊긴 답을 이어서 하면 번호가 1부터 다시 온다.
        if not data.get("replace"):
            if seq <= last:
                return None
            if seq > last + 1:
                answer = self._turns.get(task_id)
                if answer is not None and (so_far := self._so_far(answer)) is not None:
                    return {**event, "data": so_far}
        self._sent[task_id] = seq
        return event

    def _so_far(self, answer: Answer) -> dict[str, Any] | None:
        """저장하기 시작한 답이면 None. 곧 저장한 글이 가는데, 붙은 파일이 있는 그 글을 쓰다 만 글로 덮으면 안 된다."""
        text = answer.written()
        if answer.saved or not text:
            return None
        self._sent[answer.task_id] = answer.pieces
        return {
            "conversation_id": answer.conversation_id,
            "task_id": answer.task_id,
            "message_id": answer_message_id(answer.task_id),
            "delta": text,
            "replace": True,
            "seq": answer.pieces,
        }
