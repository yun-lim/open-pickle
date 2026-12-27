"""my_record 툴: 이 비서가 실제로 한 일과 지금 상태를 감사 로그와 저장소에서 읽는다.

모델은 자기가 무엇을 했고 무엇이 부족한지 물으면 지난 대화 몇 줄로 짐작해 없는 일을 지어낸다.
내용 없이 횟수와 개수만 돌려준다.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from ..connectors import Connector
from ..router import ToolSpec
from ..schemas import RiskLevel
from ..store import Store
from .memory import _day
from .registry import Tool, ToolRegistry

NAME = "my_record"
MAX_TITLES = 8
TITLE_CHARS = 40
# "너 피클보다 뭘 잘해?" 처럼 비서 자신을 묻는 말
_ITSELF = re.compile(
    r"(?<![가-힣])(?:너(?:는|도|의)?|넌|네가|니가)(?![가-힣])|오픈 ?피클|피클(?:보다|이랑|하고|과)(?![가-힣])"
)
_RECORD = re.compile(r"잘하|잘해|잘 ?하는|부족|약점|단점|강점|장점|못하|못해|할 ?수 ?있|뭐 ?할|한 ?일|했어|비교|차이|나아|낫|뛰어")


async def read_record(
    store: Store, tools: ToolRegistry, connectors: Mapping[str, Connector]
) -> str:
    # 모델이 지어낸 툴 이름으로 실패한 기록은 뺀다.
    usage = [
        u
        for u in await store.tool_usage()
        if u.name != NAME and (u.ok or tools.get(u.name) is not None)
    ]
    used = [
        f"- {tools.title(u.name)}: {u.ok}번 성공"
        + (f", {u.failed}번 실패" if u.failed else "")
        + f" (마지막 {_day(u.last_at)})"
        for u in usage
    ]
    # 실행하다 끊긴 일은 됐을 수도 있다. 안 했다고 하면 같은 메일을 두 번 보내게 된다.
    unknown = Counter(
        a.tool_name for a in await store.list_approvals() if a.execution == "unknown"
    )
    used += [
        f"- {tools.title(name)}: 결과 미확인 {count}번 (이미 실행됐을 수 있다)"
        for name, count in unknown.items()
    ]
    names = {u.name for u in usage if u.ok} | unknown.keys()
    unused = [t.title or t.spec.name for t in tools.tools if t.spec.name not in {*names, NAME}]
    schedules = await store.list_schedules()
    linked = [await connector.status() for connector in connectors.values()]
    return "\n".join(
        [
            "[지금까지 성공하거나 실패한 실행]",
            *(used or ["- 없음"]),
            f"[기능은 있지만 한 번도 성공한 적이 없는 것] {', '.join(unused) or '없음'}",
            "[지금 상태]",
            f"- 저장한 기억 {len(await store.list_memories())}개",
            f"- 켜진 스케줄 {sum(x.enabled for x in schedules)}개, 꺼진 스케줄 "
            f"{sum(not x.enabled for x in schedules)}개. 스케줄은 사용자가 부르지 않아도 정한 시각이나 "
            "조건에 맞춰 먼저 알린다",
            f"- 볼트 항목 {len(await store.list_vault_records())}개",
            *(
                f"- {c.title} 계정: {'연결됨' if c.connected else '연결 안 됨'}"
                for c in linked
                if c.configured
            ),
            "여기 없는 일은 한 적이 없고, 여기 없는 기능은 할 수 없다. 사용자가 고쳐 주거나 불평했다는 "
            "기록은 여기에 없으므로 지난 대화에서 확인하지 않았으면 있었다고 하지 않는다.",
        ]
    )


def asks_about_itself(text: str) -> bool:
    return bool(_ITSELF.search(text) and _RECORD.search(text))


async def current_state(store: Store, connectors: Mapping[str, Connector]) -> str:
    """모든 답에 붙는 지금 상태. 대화가 하나로 이어지면 모델이 지난 답에 적힌 옛 상태를 그대로 옮기기 때문이다."""
    on = [" ".join(x.title.split())[:TITLE_CHARS] for x in await store.list_schedules() if x.enabled]
    more = f" 밖에 {len(on) - MAX_TITLES}개" if len(on) > MAX_TITLES else ""
    linked = [await connector.status() for connector in connectors.values()]
    accounts = [c.title for c in linked if c.connected]
    return "\n".join(
        [
            "[지금 상태 — 서버가 방금 읽은 값이다. 지난 답에 적힌 상태와 다르면 이쪽이 맞다]",
            f"- 켜진 스케줄 {len(on)}개" + (f": {', '.join(on[:MAX_TITLES])}{more}" if on else ""),
            f"- 저장한 기억 {len(await store.list_memories())}개",
            f"- 연결된 계정: {', '.join(accounts) or '없음'}",
            "[/지금 상태]",
        ]
    )


def build_record_tool(
    store: Store, tools: ToolRegistry, connectors: Mapping[str, Connector]
) -> Tool:
    async def my_record(_arguments: dict[str, Any]) -> str:
        return await read_record(store, tools, connectors)

    return Tool(
        ToolSpec(
            NAME,
            "내(오픈 피클)가 지금까지 실제로 무엇을 몇 번 했는지, 어떤 기능을 아직 안 써 봤는지, 저장된 기억과 "
            "스케줄이 몇 개인지 기록에서 읽는다. 내가 한 일, 잘하는 일, 부족한 점, 다른 비서와의 차이를 물으면 "
            "답하기 전에 부른다.",
            {"type": "object", "properties": {}},
        ),
        RiskLevel.LOW,
        my_record,
        title="내 기록 확인",
    )
