"""답을 쓰는 중에 연결한 앱에 여기까지의 글과 지금 하는 일을 보내고 그 뒤를 잇는다."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .jobs import FINISHED
from .turns import Answer, Turns, answer_message_id


class Relay:
    """연결 하나에 쓰는 중인 답의 조각과 툴 시작을 빠짐없이 한 번씩 보낸다.

    연결하기 전에 쓴 글은 여기까지를 한 번에 보내고(replace), 거기 이미 든 조각은 거른다. 느린 연결이라 버스가 버린
    조각이 있으면 다시 여기까지를 보낸다. 앱이 아니라 여기서 맞추므로 차례 번호를 모르는 옛 앱도 그대로 된다.
    """

    def __init__(self, turns: Turns) -> None:
        self._turns = turns
        self._sent: dict[str, int] = {}
        # 여기까지를 보낸 답
        self._caught_up: dict[str, Answer] = {}

    def catch_up(self) -> Iterator[tuple[str, dict[str, Any]]]:
        """막 연결한 앱에 보낼, 쓰는 중인 답들의 여기까지. 이벤트의 이름과 내용이다."""
        for answer in self._turns:
            yield from self._so_far(answer)

    def fit(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """버스가 나른 이벤트 대신 이 연결에 보낼 것. 이미 보낸 것이면 비어 있다."""
        data = event["data"]
        if event["type"] == "task.updated" and data["task"]["status"] in FINISHED:
            self._sent.pop(data["task"]["id"], None)
            self._caught_up.pop(data["task"]["id"], None)
        if event["type"] not in ("chat.delta", "tool.started") or "seq" not in data:
            return [event]
        task_id, seq = data["task_id"], data["seq"]
        last = self._sent.get(task_id, 0)
        answer = self._turns.get(task_id)
        replace = data.get("replace", False)
        # 글을 통째로 바꾸는 조각은 거기서부터 다시 센다. 끊긴 답을 이어서 하면 번호가 1부터 다시 온다. 다만 이 답의
        # 여기까지를 보낸 뒤면, 거기 이미 든 조각이 늦게 온 것이다.
        if seq <= last and (not replace or (answer is not None and self._caught_up.get(task_id) is answer)):
            return []
        if seq > last + 1 and not replace and answer is not None and (so_far := self._so_far(answer)):
            return [{**event, "type": kind, "data": data} for kind, data in so_far]
        self._sent[task_id] = seq
        return [event]

    def _so_far(self, answer: Answer) -> list[tuple[str, dict[str, Any]]]:
        """쓴 글과, 그 뒤에 도는 툴이 있으면 그것. 앱은 글을 받으면 하던 일을 감추므로 툴을 뒤에 보낸다.

        저장하기 시작한 답이면 없다. 곧 저장한 글이 가는데, 붙은 파일이 있는 그 글을 쓰다 만 글로 덮으면 안 된다.
        글이 아직 없어도 없다. 하는 일은 앱이 연결할 때 묻는 태스크의 steps 에 있다.
        """
        text = answer.written()
        if answer.saved or not text:
            return []
        self._sent[answer.task_id] = answer.pieces
        self._caught_up[answer.task_id] = answer
        written = {
            "conversation_id": answer.conversation_id,
            "task_id": answer.task_id,
            "message_id": answer_message_id(answer.task_id),
            "delta": text,
            "replace": True,
            "seq": answer.pieces,
        }
        doing = [("tool.started", answer.doing)] if answer.doing is not None else []
        return [("chat.delta", written), *doing]
