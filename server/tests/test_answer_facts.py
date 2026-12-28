"""답의 "가장 가깝다" 와 틀리면 해로운 단정을, 답에 적은 값과 읽은 자료에 맞춰 보는지."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app.answer_facts import (
    COMPARED,
    NOT_FOUND,
    find_suspects,
    find_unbacked,
    find_wrong_ranks,
    mend,
    question,
)

from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_tool, ask

STAYS = """| 이름 | 운정에서 자가용 | 1박 요금 |
|---|---|---|
| **가람호텔** (호텔) | 약 1시간 8분(77.5km) | 277,695원~ (조식 포함) |
| **나루펜션** | 약 18분 | 21만~44만원 |
| **다솜리조트** | 약 20분 / 14km | 미확인. 온수 70,000원 |
| **라온빌라** | 1시간 17분 | 39만 원 |

"""
NEAR = "가까운 차례로 나루펜션 18분, 다솜리조트 20분, 가람호텔 (호텔) 1시간 8분, 라온빌라 1시간 17분"
CHEAP = "싼 차례로 나루펜션 210,000원~440,000원, 가람호텔 (호텔) 277,695원, 라온빌라 390,000원"
# 견준 것이 줄이 아니라 칸에 있는 표
SIDEWAYS = """| 항목 | ① 가람호텔 | ② 나루펜션 | ③ 다솜리조트 |
|---|---|---|---|
| 운정 자차 이동 | 약 **13분 / 11.5km** | 약 1시간 11분 | 약 51분 |
| 요금(1박) | 129,000원 | 미확인 | 496,000원~ |

"""
MEALS = """1. **다온뜰**: 파주 야당동, 1인 45,000원, 차로 12분
2. **연경루**: 일산 주엽동, 1인 38,000원, 차로 25분
3. **숯불가든**: 와동동, 1인 5만 2천 원, 도보 9분

"""


@pytest.mark.parametrize(
    ("answer", "values"),
    [
        (STAYS + "- **다솜리조트**: 20분 거리로 가장 가깝고 넓습니다.", NEAR),
        (STAYS + "가장 가까운 곳은 **다솜리조트**입니다.", NEAR),
        (STAYS + "추천은 다솜리조트입니다. 가장 가깝고 넓습니다.", NEAR),
        (
            STAYS + "- **가람호텔**: 5곳 중 가장 멉니다.",
            "먼 차례로 라온빌라 1시간 17분, 가람호텔 (호텔) 1시간 8분, 다솜리조트 20분, 나루펜션 18분",
        ),
        (STAYS + "라온빌라가 제일 저렴합니다.", CHEAP),
        (
            SIDEWAYS + "- **2순위: 다솜리조트.** 이동 51분으로 가장 가깝습니다.",
            "가까운 차례로 ① 가람호텔 13분, ③ 다솜리조트 51분, ② 나루펜션 1시간 11분",
        ),
        (SIDEWAYS + "다솜리조트가 요금이 가장 낮습니다.", "싼 차례로 ① 가람호텔 129,000원, ③ 다솜리조트 496,000원"),
        (MEALS + "다온뜰이 가장 저렴합니다.", "싼 차례로 연경루 38,000원, 다온뜰 45,000원, 숯불가든 52,000원"),
        (MEALS + "연경루가 차로 가장 가깝습니다.", "가까운 차례로 다온뜰 12분, 연경루 25분"),
    ],
)
def test_the_best_one_is_compared_with_the_values_written(answer, values):
    (wrong,) = find_wrong_ranks(answer)
    assert wrong.values == values


@pytest.mark.parametrize(
    "answer",
    [
        STAYS + "나루펜션이 18분으로 가장 가깝고, 라온빌라가 가장 멀고 비쌉니다.",
        STAYS + "나루펜션보다 다솜리조트가 넓지만, 가장 가까운 곳은 나루펜션입니다.",
        # 요금을 모르는 곳의 온수 값은 요금이 아니다.
        STAYS + "나루펜션이 제일 쌉니다.",
        # 다른 것끼리 견주었거나, 다른 데서 재었거나, 다른 것의 이야기이다.
        STAYS + "- **다솜리조트**: 풀빌라 중에서 가장 가깝고 넓습니다.",
        STAYS + "- **가람호텔**: 서울역에서 가장 가깝고 조식이 좋습니다.",
        STAYS + "- **다솜리조트**: 가장 가까운 역은 탄현역입니다.",
        STAYS + "- **라온빌라**: 가장 저렴한 방이 39만 원입니다.",
        STAYS + "- **다솜리조트**: 나루펜션 다음으로 가장 가깝습니다.",
        STAYS + "- **다솜리조트**: 가장 가깝지는 않지만 풀이 큽니다.",
        STAYS + "- **가람호텔**: 5곳 중 두 번째로 멉니다(가장 먼 곳은 1시간 17분).",
        STAYS + "다솜리조트가 가장 가까운지는 출발지에 따라 다릅니다.",
        # 셀 수 없다.
        STAYS + "- **가람호텔**: 가장 조용하고 놀거리가 가장 많습니다.",
        SIDEWAYS + "**① 가람호텔** — 13분 거리라 이동 부담이 가장 적습니다.",
        # 걸어서 가는 곳과 차로 가는 곳은 견주지 않는다.
        MEALS + "다온뜰이 차로 가장 가깝습니다. 숯불가든이 가장 가깝습니다.",
        MEALS + "숯불가든이 가장 비쌉니다.",
        "가장 가까운 곳은 다솜리조트입니다.",
    ],
)
def test_what_cannot_be_counted_is_left_alone(answer):
    assert find_wrong_ranks(answer) == ()


def test_times_from_the_directions_tool_are_compared_too():
    trips = [
        json.dumps(
            {
                "arrival": "…",
                "mode": "drive",
                "origin": {"query": "파주 운정"},
                "destination": {"query": name},
                "duration_seconds": seconds,
            }
        )
        for name, seconds in (("가람호텔 (고양시 일산동구)", 780), ("다솜리조트", 3060))
    ]
    said = "- **다솜리조트**: 가장 가깝습니다.\n- **가람호텔**: 조식이 좋습니다."
    (wrong,) = find_wrong_ranks(said, ["읽은 글", *trips])
    assert wrong.sentence.text == "- 다솜리조트: 가장 가깝습니다"
    assert wrong.values == "가까운 차례로 가람호텔 (고양시 일산동구) 13분, 다솜리조트 51분"
    assert find_wrong_ranks("- **다솜리조트**: 가장 멉니다.", trips) == ()


MENU = "가람식당 | 정갈한 한정식 코스. 룸이 있고 상견례 상차림이 정갈하게 나와요. 메뉴: 갈비찜, 잡채"
INSURANCE = (
    "자동차보험의 모든 계약 변경은 신청 완료 즉시 발효되는 것이 아니라 신청 당일 24시부터 효력이 발생합니다. "
    "시간제 보험은 본인과 배우자 명의의 차에는 가입할 수 없습니다. 만기 때 주행거리에 따라 보험료를 환급합니다."
)
HOTEL = "가람호텔 조식뷔페는 성인 2인과 소인 2인까지 무료 제공. 지정 시간 뒤에 취소하면 첫날 객실 요금이 위약금으로 청구됩니다."


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("**가람식당** — 룸이 있고, 매운 음식 없이 상차림이 나옵니다.", MENU),
        ("가람식당은 땅콩을 쓰지 않습니다.", MENU),
        ("필요 없어지면 담보를 빼서 남은 기간분을 돌려받습니다.", INSURANCE),
        ("만 26세 이상만 가입됩니다.", INSURANCE),
        ("가람호텔은 7일 전까지 취소하면 전액 환불됩니다.", HOTEL),
        ("주차는 이틀 동안 무료입니다.", HOTEL),
        ("이 약은 하루 최대 8정까지 복용할 수 있습니다.", ""),
        ("월세 지원금은 만 34세까지 받을 수 있습니다.", ""),
    ],
)
def test_a_harmful_claim_with_no_source_is_found(said, read):
    assert find_unbacked(f"## 결론\n{said}\n", [read, "사용자는 매운 음식을 못 먹는다."])


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("가람식당은 한정식 코스가 나옵니다.", MENU),
        ("보험 변경은 신청 즉시 적용되지 않고 당일 24시부터 효력이 생깁니다.", INSURANCE),
        ("시간제 보험은 배우자 명의 차에는 가입할 수 없습니다.", INSURANCE),
        ("주행거리에 따라 만기 때 보험료를 환급받습니다.", INSURANCE),
        ("가람호텔은 소인 2인까지 조식이 무료입니다.", HOTEL),
        # 확인하지 못했다고 적었거나, 권하는 말이거나, 제가 짠 것이다.
        ("땅콩을 쓰는지는 확인하지 못했습니다.", MENU),
        ("예약할 때 맵지 않게 해 달라고 요청하세요.", MENU),
        ("매운 양념은 쓰지 않고 땅콩도 뺐습니다.", ""),
        ("따님은 땅콩 알레르기가 있습니다.", ""),
    ],
)
def test_a_claim_with_a_source_or_no_harm_is_left_alone(said, read):
    assert find_unbacked(said, [read]) == ()


@pytest.mark.parametrize(
    "text",
    [
        "가장 가깝고 " * 30_000,
        "| 가 | 거리 |\n|---|---|\n" + "| 나 | 3분 |\n" * 10_000 + "나가 가장 가깝습니다.",
        "1" * 200_000 + "원으로 가장 쌉니다.",
        "환불 " * 30_000 + "됩니다.",
        "환불됩니다. " * 30_000,
    ],
)
def test_long_answers_are_read_quickly(text):
    began = time.monotonic()
    mend(text, find_suspects(text, ["환불 규정 " * 2_000]), "1: 뺌\n" * 2_000)
    assert time.monotonic() - began < 5


# --- 그 문장만 고친다 ---

PLACE = """## 후보
**가람식당** — 한정식 코스에 룸이 있고, **매운 음식 없이** 상차림이 나옵니다. 서울 마포구 양화로 1, 02-000-0000.

- **주차:** 이틀 동안 무료입니다.
- **나루펜션**: 21만원부터입니다. 7일 전까지 취소하면 전액 환불됩니다.
"""


def test_only_the_doubted_sentences_are_shown_and_replaced():
    suspects = find_suspects(PLACE, [MENU])
    asked = question(PLACE, suspects)
    assert "1. (가람식당) 한정식 코스에 룸이 있고, 매운 음식 없이 상차림이 나옵니다." in asked
    assert "2. (주차) 이틀 동안 무료입니다." in asked
    assert "'매운 음식 없이' 의 근거" in asked and "'무료입니다' 의 근거" in asked
    assert "3. (나루펜션) 7일 전까지 취소하면 전액 환불됩니다." in asked and "4." not in asked
    reply = "1: 한정식 코스에 룸이 있습니다. 매운 정도는 확인하지 못했습니다\n2: 뺌\n3. 환불 규정은 확인하지 못했습니다."
    assert mend(PLACE, suspects, reply) == """## 후보
**가람식당** — 한정식 코스에 룸이 있습니다. 매운 정도는 확인하지 못했습니다. 서울 마포구 양화로 1, 02-000-0000.

- **나루펜션**: 21만원부터입니다. 환불 규정은 확인하지 못했습니다.
"""


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "확인",
        "1: 그대로\n2: '그대로'\n3: 그대로.",
        "앞의 답을 다시 썼습니다. 찾지 못한 이야기는 모두 뺐습니다.",
        # 맞는 말까지 거둬들이거나, 문장 하나를 물었는데 답을 새로 쓴 것
        "1: 앞에 적은 식당은 모두 제가 지어낸 것이니 믿지 마세요.\n2: 죄송합니다. 잘못 적었습니다.",
        "1: " + "다른 식당을 찾았습니다. " * 20,
        "1: 매운지는 확인한 자료가 없어 미확인이라고 적는다.",
        "7: 뺌",
    ],
)
def test_a_reply_that_is_not_about_the_sentence_changes_nothing(reply):
    assert mend(PLACE, find_suspects(PLACE, [MENU]), reply) == PLACE


def test_only_the_new_sentence_is_taken_from_the_reply():
    suspects = find_suspects(PLACE, [MENU])
    reply = (
        "1: (가람식당) 룸이 있는 한정식집입니다.\n2: 뺌 (근거 없음)\n"
        "3: **나루펜션**: 전액 환불된다고 공식 안내에 적혀 있으니 그대로. 다만 전화로 확인하세요."
    )
    fixed = mend(PLACE, suspects, reply)
    assert "**가람식당** — 룸이 있는 한정식집입니다. 서울" in fixed and "주차" not in fixed
    assert fixed.endswith("21만원부터입니다. 7일 전까지 취소하면 전액 환불됩니다.\n")
    # 이름으로 시작하는 문장은 그대로 쓴다.
    assert "**가람식당** — 가람식당은 룸이 있습니다." in mend(PLACE, suspects, "1: 가람식당은 룸이 있습니다.")


def test_neighbours_written_again_are_not_repeated():
    answer = STAYS + (
        "- **가람호텔**: 조식과 수영장이 한 묶음이라 비 오는 날 머물기 좋습니다. 운정에서 1시간 8분으로 가장 멉니다. "
        "온수를 쓰면 요금이 올라갑니다."
    )
    reply = (
        "1: **가람호텔**: 조식과 수영장이 한 묶음이라 비 오는 날 머물기 좋습니다. 운정에서 1시간 8분으로 두 번째로 멉니다. "
        "온수를 쓰면 요금이 올라가요."
    )
    fixed = mend(answer, find_suspects(answer, []), reply)
    assert fixed == answer.replace("가장 멉니다", "두 번째로 멉니다")


def test_a_dropped_sentence_never_leaves_an_empty_answer():
    said = "주차는 이틀 동안 무료입니다."
    assert mend(said, find_suspects(said, []), "1: 뺌") == NOT_FOUND
    two = f"{said} 조식은 8시부터입니다."
    assert mend(two, find_suspects(two, []), "1: 뺌") == "조식은 8시부터입니다."
    two = f"조식은 8시부터입니다. {said}\n\n끝."
    assert mend(two, find_suspects(two, []), "1: 뺌") == "조식은 8시부터입니다.\n\n끝."


WRONG = STAYS + "- **다솜리조트**: 20분으로 가장 가깝습니다. 풀이 있습니다."


def test_the_model_is_shown_the_values_and_only_that_sentence_changes(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(WRONG), text_reply("1: 20분으로 나루펜션 다음으로 가깝습니다.")])
    text, _ = ask(client, "숙소 견줘 줘")
    assert text == STAYS + "- **다솜리조트**: 20분으로 나루펜션 다음으로 가깝습니다. 풀이 있습니다."
    note = sent[1]["messages"][-1]["content"]
    assert NEAR in note and not sent[1].get("tools")


@pytest.mark.parametrize("second", ["1: 그대로", WRONG])
def test_a_wrong_rank_that_stays_is_told_to_the_user(deepseek, second):  # noqa: F811
    client, sent = deepseek([text_reply(WRONG), text_reply(second)])
    text, _ = ask(client, "숙소 견줘 줘")
    assert text == f"{WRONG}\n\n{COMPARED} {NEAR}" and len(sent) == 2


def test_an_unbacked_claim_is_asked_about_and_then_trusted(deepseek):  # noqa: F811
    said = "가람식당은 매운 음식 없이 상차림이 나옵니다."
    client, sent = deepseek([tool_reply("web_search"), text_reply(said), text_reply("1: 그대로")])

    async def found():
        return MENU

    add_tool(client, "web_search", found, returns_untrusted=True)
    text, _ = ask(client, "회식 식당 찾아 줘")
    assert text == said and len(sent) == 3
    assert said in sent[2]["messages"][-1]["content"]


def test_the_answer_stays_when_the_model_cannot_be_asked(deepseek):  # noqa: F811
    said = "가람식당은 매운 음식 없이 상차림이 나옵니다."
    client, sent = deepseek([text_reply(said), httpx.Response(500), httpx.Response(500), httpx.Response(500)])
    text, _ = ask(client, "그 식당 매워?")
    assert text == said and len(sent) > 1


def test_a_claim_read_in_this_request_or_said_before_is_not_asked_about(deepseek):  # noqa: F811
    said = "가람호텔은 소인 2인까지 조식이 무료입니다."
    client, sent = deepseek([tool_reply("web_search"), text_reply(said), text_reply(said)])

    async def found():
        return HOTEL

    add_tool(client, "web_search", found, returns_untrusted=True)
    text, _ = ask(client, "조식 무료야?")
    assert text == said and len(sent) == 2
    # 앞 차례에 읽은 글은 이제 없지만 그때 한 답은 대화에 있다.
    text, _ = ask(client, "아이들 조식 어떻다고 했지?")
    assert text == said and len(sent) == 3
