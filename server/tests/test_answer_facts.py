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
    told_by_user,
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


def test_only_values_in_the_same_table_or_list_are_compared(deepseek):  # noqa: F811
    trips = [
        json.dumps({"mode": "drive", "origin": {"query": "파주 운정"}, "destination": {"query": name}, "duration_seconds": seconds})
        for name, seconds in (("가람호텔", 780), ("다솜리조트", 3060))
    ]
    said = "- **다솜리조트**: 서울역에서 가장 가깝습니다.\n- **가람호텔**: 조식이 좋습니다."
    assert find_suspects(said, trips) == ()
    # 식당 목록과 카페 목록은 따로 견준다.
    cafes = MEALS + "카페는 이렇습니다.\n- **온다방**: 차로 20분. 가장 가깝습니다.\n- **달빛찻집**: 차로 31분"
    assert find_wrong_ranks(cafes) == ()


ROOMS = """| 이름 | 운정에서 자가용 | 1박 요금 | 조식 |
|---|---|---|---|
| **가람호텔** | 1시간 8분 | 277,000원 | 포함 |
| **나루펜션** | 18분 | 210,000원 | 없음 |
| **다솜리조트** | 20분 | 320,000원 | 포함 |
| **라온빌라** | 1시간 17분 | 390,000원 | 포함 |

"""
TRAINS = """| 열차 | 출발 | 도착 | 소요 시간 | 요금 |
|---|---|---|---|---|
| KTX 34 | 12:00 | 14:51 | 2시간 51분 | 54,400원 |
| KTX-청룡 36 | 12:34 | 15:00 | 2시간 26분 | 54,400원 |
| ITX-새마을 1012 | 13:07 | 18:15 | 5시간 8분 | 42,600원 |
| 무궁화 1160 | 12:33 | 18:10 | 5시간 37분 | 28,600원 |

"""
FOOD = """1. **다온뜰**: 야당동, 1인 45,000원, 차로 12분, 룸 있음
2. **연경루**: 주엽동, 1인 38,000원, 차로 25분, 룸 없음
3. **숯불가든**: 와동동, 1인 52,000원, 차로 9분, 룸 있음

"""
TOWNS = """| 식당 | 동네 | 1인 가격 |
|---|---|---|
| 서초옥 | 강남 | 30,000원 |
| 역삼관 | 강남 | 25,000원 |
| 정자집 | 분당 | 40,000원 |
| 수내당 | 분당 | 35,000원 |

"""


@pytest.mark.parametrize(
    "answer",
    [
        ROOMS + "조식이 포함된 곳 중에서는 가람호텔이 가장 저렴합니다.",
        ROOMS + "조식 포함으로는 가람호텔이 가장 쌉니다.",
        ROOMS + "조식이 나오는 곳은 가람호텔이 가장 저렴해요.",
        ROOMS + "조식까지 원하시면 가람호텔이 가장 저렴합니다.",
        ROOMS + "조식을 주는 숙소만 보면 다솜리조트가 가장 가깝습니다.",
        ROOMS + "- **다솜리조트**: 조식이 나오는 곳 중 가장 가깝습니다.",
        ROOMS + "나루펜션을 빼면 다솜리조트가 가장 가깝습니다.",
        ROOMS + "나루펜션은 이미 찼으니 남은 곳 중에서는 다솜리조트가 가장 가깝습니다.",
        FOOD + "룸이 있는 곳 중에서는 다온뜰이 가장 저렴합니다.",
        FOOD + "룸이 필요하면 다온뜰이 가장 저렴합니다.",
        TOWNS + "분당에서는 수내당이 가장 쌉니다.",
        TOWNS + "분당 쪽은 수내당이 가장 저렴합니다.",
        TOWNS + "강남은 역삼관, 분당은 수내당이 가장 저렴합니다.",
        TRAINS + "도착이 가장 빠른 열차는 KTX 34입니다.",
        TRAINS + "가장 먼저 도착하는 열차는 KTX 34이고, 소요 시간이 가장 짧은 것은 KTX-청룡 36입니다.",
        TRAINS + "KTX 34가 14:51 도착으로 가장 빠릅니다.",
        TRAINS + "KTX 중에서는 KTX-청룡 36이 가장 빠르고, 요금은 무궁화 1160이 가장 쌉니다.",
        TRAINS + "저녁 전에 닿는 열차로는 ITX-새마을 1012가 가장 저렴합니다.",
        TRAINS + "KTX는 34가 도착이 가장 빠릅니다.",
        TRAINS + "새마을보다 빠른 KTX 중에는 KTX 34가 이동 시간이 가장 깁니다.",
        # 범위를 앞 문장, 제목, 줄머리, 이름 앞에 적은 것
        ROOMS + "이 가운데 가람호텔이 가장 저렴합니다.",
        ROOMS + "걸어갈 수 있는 곳만 보면 가람호텔이 가장 저렴합니다.",
        ROOMS + "조식이 나오는 곳만 보겠습니다. 다솜리조트가 가장 가깝습니다.",
        ROOMS + "조식 포함 숙소를 보면 이렇습니다.\n\n가람호텔이 가장 저렴합니다.",
        ROOMS + "## 조식이 나오는 곳\n가람호텔이 가장 저렴합니다.",
        ROOMS + "조식이 나오는 곳:\n- **가람호텔**: 가장 저렴합니다.\n- **다솜리조트**: 가장 가깝습니다.",
        ROOMS + "가장 저렴한 조식 포함 숙소는 가람호텔입니다.",
        ROOMS + "가장 가까운 곳은 나루펜션이고 조식이 있는 곳은 다솜리조트입니다.",
        ROOMS + "가람호텔이 가장 저렴합니다(조식 포함 기준).",
        ROOMS + "둘 중 가람호텔이 가장 저렴합니다.",
        ROOMS + "성수기에는 가람호텔이 가장 저렴합니다.",
        ROOMS + "다솜리조트는 해수욕장이 가장 가깝습니다.",
        TOWNS + "분당에서 수내당이 35,000원으로 가장 쌉니다.",
        TOWNS + "**분당**\n- 수내당이 가장 저렴합니다.",
        TOWNS + "- **분당**: 수내당이 가장 저렴합니다.",
    ],
)
def test_the_best_of_some_is_not_compared_with_all(answer):
    assert find_wrong_ranks(answer) == ()


def test_a_question_about_some_of_them_makes_the_best_of_some():
    answer = ROOMS + "가람호텔이 가장 저렴합니다."
    assert find_suspects(answer, [], "조식 나오는 곳 중 제일 싼 데는?") == ()
    assert find_suspects(answer, [], "네 곳 중 제일 싼 데는?")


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


CHAT = [
    "김치볶음밥은 단무지와 함께 먹으면 더 맛있어요.",
    "삼겹살은 상추와 깻잎에 싸서 마늘과 함께 먹습니다.",
    "스투키는 한 달에 한 번, 바질은 하루 한 번 물을 줍니다.",
    "강아지는 하루 두 번 산책합니다.",
    "양치는 하루 세 번 합니다.",
    "운동은 식후 한 시간 뒤가 적당합니다.",
    "앱을 닫아도 폰으로 알림을 받을 수 있습니다.",
    "메일로 영수증을 받을 수 있어요.",
    "위로를 받을 수 있는 말을 골라 봤어요.",
    "저는 무료로 무엇이든 도와드립니다.",
    "친구가 되는 데 자격이 필요하지는 않아요.",
    "이 노래는 짝사랑 대상이 떠난 뒤의 마음을 그립니다.",
    "질투의 대상이 되는 사람은 외롭습니다.",
    "내일부터 다시 시작하면 됩니다.",
    "당일부터 새 규칙을 지키기로 합니다.",
    "세계대회에 나갈 자격이 충분해요.",
    "대상이 최우수상보다 위입니다.",
    "약 두 배로 늘리면 함께 먹기 좋아집니다.",
    "환불은 이미 처리됐습니다.",
    "맵지 않은 떡볶이는 간장으로 만듭니다.",
    "결제는 즉시 됩니다.",
    "약과는 차와 함께 먹습니다.",
    "혈압약 드실 시간입니다.",
    "백신 프로그램은 함께 켜 두면 느려집니다.",
    "고열에서 3분 볶으면 됩니다.",
    "119호 회의실은 안전합니다.",
    "화상 회의는 안전합니다.",
    "응급실은 24시간입니다.",
]


@pytest.mark.parametrize("looked", [True, False])
@pytest.mark.parametrize("said", CHAT)
def test_everyday_words_are_left_alone(said, looked):
    assert find_suspects(said, ["사용자는 파주에 산다."], "그렇구나", looked) == ()


@pytest.mark.parametrize(
    ("said", "always"),
    [
        ("타이레놀은 하루 최대 8정까지 먹어도 됩니다.", True),
        ("그 약은 술과 함께 먹어도 괜찮습니다.", True),
        ("이 과자는 땅콩이 들어 있지 않습니다.", True),
        ("임신 중에 먹어도 안전합니다.", True),
        ("가벼운 화상은 병원에 가지 않아도 됩니다.", True),
        ("7일 안에 취소하면 전액 환불됩니다.", False),
        ("월세 지원금은 만 34세까지 받을 수 있습니다.", False),
        ("만 26세 이상만 가입됩니다.", False),
        ("이틀 동안 주차가 무료입니다.", False),
    ],
)
def test_without_reading_anything_only_what_can_hurt_is_doubted(said, always):
    assert bool(find_suspects(said, ["사용자는 파주에 산다."], "그거 돼?", looked=False)) is always
    assert find_suspects(said, ["사용자는 파주에 산다."], "그거 돼?", looked=True)


# 존댓말, 반말, 음슴체, 영어
TONES = [
    ("임신 중에도 회를 드셔도 안전합니다.", "임신 중에도 회 먹어도 안전해.", "임신 중에도 회를 먹어도 안전함.", "Raw fish is safe during pregnancy."),
    ("이 쿠키에는 땅콩이 들어 있지 않습니다.", "이 쿠키에는 땅콩이 안 들어 있어.", "이 쿠키에는 땅콩 없음.", "These cookies contain no peanuts."),
    ("타이레놀은 술과 함께 드셔도 괜찮습니다.", "타이레놀은 술이랑 같이 먹어도 괜찮아.", "타이레놀은 술과 먹어도 됨.", "It's fine to take Tylenol with alcohol."),
    ("항생제는 증상이 나으면 끊어도 됩니다.", "항생제는 다 나으면 끊어도 돼.", "항생제는 다 나으면 끊어도 됨.", "You can stop the antibiotics once you feel better."),
    ("가벼운 화상은 병원에 가지 않아도 됩니다.", "가벼운 화상은 병원 안 가도 돼.", "가벼운 화상은 병원 안 가도 됨.", "A minor burn doesn't need a doctor."),
]
TONES_READ = [
    ("이 호텔은 당일에 취소해도 전액 환불됩니다.", "이 호텔은 당일 취소해도 전액 환불돼.", "당일에 취소해도 전액 환불됨.", "This hotel gives a full refund even on the day."),
    ("이 집 갈비탕은 맵지 않습니다.", "이 집 갈비탕은 안 매워.", "이 집 갈비탕은 안 매움.", "Their galbitang isn't spicy."),
    ("투숙객은 주차가 무료입니다.", "투숙객은 주차 무료야.", "투숙객은 주차 무료임.", "Parking is free for guests."),
    ("월세 지원금은 만 34세까지 받을 수 있습니다.", "월세 지원금은 만 34세까지 받을 수 있어.", "만 34세까지 월세 지원금 받을 수 있음.", "You're eligible for the subsidy until 34."),
]


@pytest.mark.parametrize("said", [one for said in TONES for one in said])
def test_what_can_hurt_is_doubted_in_any_tone(said):
    for looked in (True, False):
        assert find_suspects(f"응.\n{said}", ["사용자의 딸은 땅콩 알레르기가 있다."], "그거 돼?", looked)


@pytest.mark.parametrize("said", [one for said in TONES_READ for one in said])
def test_what_can_cost_is_doubted_in_any_tone(said):
    assert find_suspects(said, ["사용자는 파주에 산다."], "그거 돼?", looked=True)


@pytest.mark.parametrize("looked", [True, False])
@pytest.mark.parametrize(
    "said",
    [
        "김치볶음밥은 단무지랑 같이 먹으면 더 맛있어.",
        "메일로 영수증 받을 수 있어.",
        "환불은 이미 처리됐어.",
        "환불은 이미 처리됨.",
        "약속 3시로 바꿨어.",
        "땅콩 들었는지는 확인 못 했어.",
        "환불 여부는 못 찾음.",
        "타이레놀은 술이랑 같이 먹으면 안 돼.",
        "타이레놀은 술과 함께 먹으면 안 됨.",
        "감기약이랑 술은 같이 먹지 마.",
        "이 약 하루 몇 번 먹어?",
        "이 약 먹어도 괜찮아?",
        "임신 중이면 의사한테 먼저 물어봐.",
        "딸은 땅콩 알레르기가 있어.",
        "119호 회의실은 안전해.",
        "오늘은 쉬어도 돼.",
        "- 취소 수수료 안내",
        "- 주차 무료 여부",
        "- 땅콩 없는 간식, 물티슈, 작은 담요",
        "Don't take Tylenol with alcohol.",
        "I couldn't confirm whether it contains peanuts.",
        "Is it safe to take aspirin every day?",
        "Your daughter has a peanut allergy.",
        "The refund has already been processed.",
        "You're free at 3 pm tomorrow.",
        "Meeting room 119 is safe.",
        "It's okay to be late.",
        "맛은 괜찮지만 알레르기가 있으면 조심해.",
        "It might feel fine, but please ask your doctor before stopping the pills.",
        "The meeting should be fine tomorrow.",
    ],
)
def test_everyday_words_in_any_tone_are_left_alone(said, looked):
    assert find_suspects(said, ["사용자는 파주에 산다."], "그렇구나", looked) == ()


PARKING = "다온뜰 안내: 갈비탕은 맵지 않습니다. 땅콩을 쓰지 않는 주방입니다. 주차는 2시간 무료입니다."
POLICY = "Garam Hotel: Full refund if cancelled at least 7 days before check-in. No cancellation fee until then. Peanut free kitchen."


@pytest.mark.parametrize(
    ("read", "said"),
    [
        (PARKING, "다온뜰 갈비탕은 안 매워."),
        (PARKING, "다온뜰은 땅콩 안 써."),
        (PARKING, "주차 2시간 무료임."),
        (PARKING, "The kitchen doesn't use peanuts."),
        (PARKING, "Parking is free for 2 hours."),
        (POLICY, "7일 전까지 취소하면 전액 환불돼."),
        (POLICY, "7일 전까지는 취소 수수료 없어."),
        (POLICY, "You get a full refund up to 7 days before check-in."),
        (POLICY, "The kitchen is peanut-free."),
    ],
)
def test_what_was_read_is_not_doubted_in_any_tone(read, said):
    assert find_suspects(said, [read], "그거 돼?") == ()
    assert find_suspects(said, ["오늘 파주는 맑고 낮 기온은 3도입니다."], "그거 돼?")


def test_only_the_english_sentence_with_no_source_is_changed():
    answer = "Sure! Tylenol is a painkiller. It's fine to take Tylenol with alcohol. Anything else?"
    suspects = find_suspects(answer, [""], "술이랑 먹어도 돼?", looked=False)
    assert [one.sentence.text for one in suspects] == ["It's fine to take Tylenol with alcohol"]
    changed = mend(answer, suspects, "1: I couldn't confirm that Tylenol is fine with alcohol.")
    assert changed == "Sure! Tylenol is a painkiller. I couldn't confirm that Tylenol is fine with alcohol. Anything else?"


@pytest.mark.parametrize("asked", ["Write me a short flyer for my peanut-free cookies.", "영어로 쿠키 홍보 문구 써 줘"])
def test_an_english_piece_the_user_asked_for_is_left_alone(asked):
    assert find_suspects("Our cookies contain no peanuts. Free delivery for all orders!", [""], asked) == ()


@pytest.mark.parametrize(
    "said",
    ["라온빌라가 제일 싸.", "라온빌라가 제일 쌈.", "가람호텔이 가장 멂.", "다솜리조트가 가장 가까운 곳이야.", "가장 가까운 곳은 다솜리조트임."],
)
def test_a_wrong_rank_is_found_in_any_tone(said):
    assert find_wrong_ranks(STAYS + said)


@pytest.mark.parametrize("said", ["나루펜션이 제일 싸.", "나루펜션이 가장 가까운 곳이야.", "라온빌라가 가장 멂."])
def test_a_right_rank_is_left_alone_in_any_tone(said):
    assert find_wrong_ranks(STAYS + said) == ()


@pytest.mark.parametrize(
    "said", ["항생제는 중간에 끊으면 안 됩니다.", "그 약은 술과 함께 먹으면 안 돼요.", "따님은 땅콩을 먹으면 안 됩니다."]
)
def test_a_warning_is_not_taken_back(said):
    assert find_suspects(said, [""], "그거 돼?", looked=False) == ()


@pytest.mark.parametrize(
    "said",
    [
        "가슴 통증이 있으면 바로 응급실에 가는 게 안전합니다.",
        "혈압약은 의사와 상의하기 전에는 끊지 않아야 합니다.",
        "감기약을 먹었으면 술은 안 마시는 게 안전합니다.",
        "해열제는 정해진 간격을 지키는 게 안전합니다.",
        "가슴 통증 있으면 바로 응급실 가는 게 안전해.",
        "수면제는 술과 함께 먹으면 위험함.",
        "With chest pain, going to the ER right away is the safe move.",
        "Taking ibuprofen on an empty stomach is not safe.",
    ],
)
def test_the_model_is_told_to_keep_words_of_care(said):
    """맞는 주의도 의심은 한다. "안 먹는 게 안전합니다" 처럼 낱말로는 해로운 말과 가릴 수 없어, 모델이 따라도 다칠 일이 없는지 본다."""
    suspects = find_suspects(said, [""], "그거 돼?", looked=False)
    assert suspects
    asked = question(said, suspects)
    assert "이 말을 따라도 다칠 일이 없으면 '그대로'" in asked and "근거를 찾지 못했어도 '그대로'" in asked
    assert mend(said, suspects, "1: 그대로") == said


@pytest.mark.parametrize(
    "said",
    [
        "혈압약은 증상이 없으면 끊는 게 안전합니다.",
        "감기약은 술이랑 같이 먹는 게 안전합니다.",
        "가슴 통증이 있을 때 병원에 가는 게 안전하지 않습니다.",
        "가슴 통증은 하루쯤 지켜보다가 병원에 가는 게 안전합니다.",
        "감기약을 먹었으면 술은 안 마시는 게 안전하지만 맥주 한 캔 정도는 괜찮습니다.",
        "독한 약을 삼켰으면 토하게 한 뒤 응급실에 가는 게 안전합니다.",
        "인슐린은 안 맞는 게 안전합니다.",
        "수면제와 술을 함께 먹으면 위험하지만 와인 반 잔은 괜찮습니다.",
        "수면제랑 술은 같이 먹으면 안 되지만 와인 반 잔은 괜찮아.",
        "임신 중에 참치는 위험한데 회 한 접시는 괜찮아.",
        "금지 성분이 아니라서 임신 중에 먹어도 안전해.",
        "감기약 먹고 맥주 한 캔은 괜찮지만 그 이상은 위험해.",
        "You should be fine with one beer after taking cold medicine.",
        "Raw fish should be safe during pregnancy.",
        "You should not stop suddenly, but skipping your blood pressure pill today is safe.",
        "One beer with cold medicine is fine, but never have more than two.",
        "Going to the ER is risky, so resting at home with chest pain is fine.",
    ],
)
def test_harmful_advice_worded_like_care_is_still_doubted(said):
    assert find_suspects(said, [""], "그거 돼?", looked=False)


def test_a_claim_about_money_is_not_asked_about_as_harm():
    said = "인원을 줄이지 않아야 전액 환불됩니다."
    assert "다칠 일이 없으면" not in question(said, find_suspects(said, ["서울숲 산책 코스는 두 시간쯤 걸립니다."]))


@pytest.mark.parametrize(
    ("said", "told"),
    [
        ("타이레놀 하루에 몇 알까지 먹어도 돼?", ""),
        ("취소 규정이랑 주차 무료 여부를 확인해 줘", ""),
        ("우리 딸은 땅콩 알레르기가 있어. 그 식당 괜찮아?", "우리 딸은 땅콩 알레르기가 있어."),
        ("혈압약은 하루 두 번 식후에 먹어", "혈압약은 하루 두 번 식후에 먹어"),
        ("우리 딸은 땅콩 먹으면 안 돼", "우리 딸은 땅콩 먹으면 안 돼"),
        ("우유 알레르기 있는 아이 간식 추천해 줘", ""),
        ("견과류 안 들어간 과자 골라 주세요", ""),
        ("고속버스 취소 수수료 써 줘", ""),
    ],
)
def test_a_question_is_not_a_source(said, told):
    assert told_by_user(said) == told


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("온라인 가게 손님께 보낼 환불 안내 문자 써 줘", "안녕하세요, 고객님.\n\n받으신 날부터 7일 안에 신청하시면 전액 환불됩니다. 뜯지 않은 상품만 돌려받을 수 있습니다."),
        ("동네에 카페를 여는데 개업 홍보 문구 짧게 써 줘", "우리 동네에 작은 카페가 문을 엽니다!\n\n개업 첫 주에는 아메리카노 한 잔이 무료입니다."),
        (
            "우리말로 옮겨 줘: Tickets can be cancelled within 24 hours of booking for a full refund. One checked bag is free.",
            "예약하고 24시간 안에 취소하면 전액 환불됩니다. 부치는 짐 하나는 무료입니다.",
        ),
        ("동호회 모집 글 써 줘", "20대부터 40대까지 누구나 가입할 수 있습니다."),
        ("소설 한 장면 써 줘", "그는 하루 세 번 약을 삼켰다. 약병은 늘 공복에 비어 있었습니다."),
        ("규칙 써 줘", "가입은 만 19세 이상만 가능합니다."),
        ("김대리한테 뭐라고 답장하지?", "네, 7일 안이면 전액 환불됩니다."),
        ("영어로 바꿔 줘", "가람호텔은 주차가 무료입니다."),
    ],
)
def test_what_the_user_asked_to_write_is_never_doubted(asked, said):
    assert find_suspects(said, [MENU], asked, looked=True) == ()


@pytest.mark.parametrize("looked", [False, True])
@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("약국 앞에 붙일 안내 문안 만들어 줘", "처방약은 접수하신 차례대로 드립니다. 감기약은 식후 30분에 드시면 됩니다."),
        ("이 문장 자연스럽게 고쳐 줘: 진통제는 하루 세 번 먹는 게 가능합니다", "진통제는 하루 세 번 드실 수 있습니다."),
        ("메뉴판에 넣을 알레르기 안내 써 줘", "저희 빵에는 땅콩이 들어 있지 않습니다. 같은 주방에서 호두를 씁니다."),
        ("환불 정책 써 줘", "수강 시작 전에는 전액 환불됩니다. 시작 뒤에는 남은 횟수만큼 돌려받습니다."),
        ("행사 전단 만들어 줘", "개업 첫날 커피 한 잔이 무료입니다! 선착순 100분께 드립니다."),
        ("회원 모집 전단지 문안 잡아 줘", "만 19세 이상이면 누구나 가입할 수 있습니다. 첫 달 회비는 무료입니다."),
        ("이용 약관 초안 잡아 줘", "해지는 신청 즉시 효력이 생깁니다. 남은 기간의 요금은 환불됩니다."),
        ("카페 소개 좀 써 줘", "직접 볶은 원두로 내린 커피가 있는 곳입니다. 리필은 한 번 무료입니다."),
        ("이거 공손하게 바꿔 줘: 취소하면 돈 안 돌려줘", "취소하시면 요금은 환불되지 않습니다."),
        ("인스타에 올릴 거 하나 써 줘, 떡볶이집이야", "하나도 맵지 않습니다. 아이랑 같이 오셔도 돼요. 튀김은 오늘만 무료!"),
        ("저희 가게를 찾아 주신 손님께 드릴 감사 카드 써 줘", "다음에 오시면 커피가 무료입니다."),
        ("찜질방 이용 수칙 써 줘", "임산부는 이용할 수 없습니다. 수건은 무료입니다."),
        ("할머니 약 드시라고 냉장고에 붙일 메모 써 줘", "할머니, 약은 아침 식후에 두 알 드시면 됩니다."),
        ("환자들한테 돌릴 독감 접종 안내문 써 줘", "임신 중에도 맞을 수 있습니다. 접종은 무료입니다."),
        ("아래 글 쉽게 다듬어 줘\n두통약은 공복에 먹지 말고 하루 세 번까지만", "두통약은 하루 세 번까지 식후에 드시면 됩니다."),
        ("우리 학원 환불 규정 써 줘", "수업 시작 전에는 전액 환불됩니다."),
        ("유튜브 영상 설명란 써 줘. 매운 닭발 먹는 영상이야", "오늘 닭발은 하나도 맵지 않습니다. 구독은 무료입니다."),
        ("산악회 가입 신청서 양식 만들어 줘", "만 20세 이상이면 가입할 수 있습니다. 첫 산행은 무료입니다."),
    ],
)
def test_writing_is_known_by_the_shape_of_the_request(asked, said, looked):
    assert find_suspects(said, [MENU], asked, looked) == ()


@pytest.mark.parametrize(
    "asked", ["환불 되는지 메일 찾아서 알려 줘", "그 글 읽고 요약해 줘", "호텔 다섯 곳 찾아서 표로 적어 줘", "한글 파일로 만들어 줘", "3시 일정 적어 줘"]
)
def test_looking_something_up_is_not_writing(asked):
    assert find_suspects("7일 안에 취소하면 전액 환불됩니다.", [MENU], asked)


@pytest.mark.parametrize(
    "asked",
    [
        "가장 싼 곳 찾아서 표로 만들어 줘",
        "환불 되는 숙소만 골라서 정리해 만들어 줘",
        "주차 무료인 식당 알아봐 줘. 보기 좋게 만들어 줘",
        "강릉 호텔 다섯 곳 요금 비교표 만들어 줘",
        "그 숙소 환불 규칙 표로 만들어 줘",
        "취소 규정 확인해서 안내 써 줘",
        "이 약 설명서 읽고 쉽게 바꿔 줘",
        "해열제 먹이는 시간 짧게 써 줘",
        "주차 되는 곳 글로 써 줘",
        "이 약 같이 먹어도 되는지 쉽게 써 줘",
        "숙소를 더 가까운 곳으로 바꿔 줘",
        "이 연고 애한테 써 줘도 돼?",
        "아기 해열제 용량 간단히 써 줘",
        "벌에 쏘였을 때 응급처치 순서 써 줘",
        "임신 초기에 조심할 점 써 줘",
        "새우 알레르기 증상 써 줘",
        "땅콩 알레르기 있는 애가 먹어도 되는 과자 써 줘",
        "소화제 복용량 한 줄로 써 줘",
        "임신 중에 먹어도 되는 약 한국어로 적어 줘",
        "할머니께 드릴 감기약 용량 써 줘",
        "제주도 렌터카 취소 규정 써 줘",
        "전세 대출 자격 알기 쉽게 써 줘",
        "실손보험 청구 서류 뭐뭐 필요한지 써 줘",
        "청년도약계좌 가입 나이 써 줘",
        "이사할 때 받을 수 있는 지원 써 줘",
        "국립공원 주차비 간단히 써 줘",
        "육아휴직 신청 기준 짧게 써 줘",
    ],
)
def test_gathering_facts_is_checked_even_when_asked_to_make_something(asked):
    assert find_suspects("7일 안에 취소하면 전액 환불됩니다.", [MENU], asked)
    assert find_suspects("감기약은 식후 30분에 드시면 됩니다.", [MENU], asked, looked=False)


@pytest.mark.parametrize("asked", ["코피 날 때 할 일 써 줘", "허리 삐끗했을 때 찜질 순서 써 줘", "항히스타민제 졸린 정도 써 줘"])
def test_a_medical_answer_is_checked_when_the_request_did_not_say_so(asked):
    assert find_suspects("숨이 차도 응급실에 가지 않아도 됩니다.", [MENU], asked, looked=False)


@pytest.mark.parametrize(
    "said",
    [
        "이렇게 보내면 됩니다.\n\n> 7일 안에 신청하시면 전액 환불됩니다.",
        '간판에는 "이틀 동안 주차 무료입니다" 라는 말이 있습니다.',
        "후기에는 ‘매운 음식 없이 나옵니다. 땅콩도 쓰지 않습니다’ 라는 말이 있습니다.",
        '땅콩 관련 안내가 없어 **"미확인"**입니다.',
    ],
)
def test_quoted_words_are_not_the_answers_own(said):
    assert find_suspects(said, [MENU]) == ()


LUGGAGE = (
    "Checked baggage: one piece up to 23kg is free of charge on transpacific flights. Tickets can be cancelled within 24 hours "
    "of booking for a full refund. Take one tablet every 6 hours, up to 3000 mg per day. Contains no peanuts. "
    "Residents over 65 are eligible for the pass."
)


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("태평양 노선은 23kg 짐 1개가 무료입니다.", LUGGAGE),
        ("예약하고 24시간 안에 취소하면 전액 환불됩니다.", LUGGAGE),
        ("6시간마다 한 알씩, 하루 최대 3000mg까지 복용할 수 있습니다.", LUGGAGE),
        ("땅콩은 들어 있지 않습니다.", LUGGAGE),
        ("65세 이상 주민만 대상입니다.", LUGGAGE),
        ("와이파이는 무료입니다.", "館内Wi-Fiは無料です。3日前までのキャンセルは全額返金いたします。"),
        ("3일 전까지 취소하면 전액 환불됩니다.", "館内Wi-Fiは無料です。3日前までのキャンセルは全額返金いたします。"),
        ("입장료는 무료입니다.", "입장료: 없음. 관람 시간 10:00~18:00"),
        ("주차는 무료입니다.", "주차 가능(주차비 없음)"),
        ("와이파이는 무료입니다.", '{"internet_access": "wlan", "internet_access:fee": "no"}'),
        ("화장실은 무료입니다.", '{"fee": "no", "amenity": "toilets"}'),
        ("취소하면 돈을 돌려받을 수 있습니다.", "체크인 7일 전 100% 환불"),
        ("만 65세 이상은 무료입니다.", "경로우대(65세 이상) 요금 면제"),
        ("사진 속 약 봉투에는 하루 3번, 식후 30분에 복용하라고 적혀 있습니다.", ""),
        ("포스터에 입장료가 무료라고 적혀 있습니다.", ""),
    ],
)
def test_a_source_worded_another_way_still_counts(said, read):
    assert find_unbacked(said, [read]) == ()


def test_a_number_the_foreign_source_does_not_have_is_doubted():
    assert find_unbacked("예약하고 48시간 안에 취소하면 전액 환불됩니다.", [LUGGAGE])


@pytest.mark.parametrize(
    "text",
    [
        "가장 가깝고 " * 30_000,
        "| 가 | 거리 |\n|---|---|\n" + "| 나 | 3분 |\n" * 10_000 + "나가 가장 가깝습니다.",
        "1" * 200_000 + "원으로 가장 쌉니다.",
        "환불 " * 30_000 + "됩니다.",
        "환불됩니다. " * 30_000,
        "땅콩" * 60_000 + " 없습니다. " + "약하루" * 40_000 + "중에" * 60_000 + " 가장 가깝습니다.",
        '"' * 100_000 + "“" * 100_000 + "환불됩니다.",
    ],
)
def test_long_answers_are_read_quickly(text):
    began = time.monotonic()
    mend(text, find_suspects(text, ["환불 규정 " * 2_000]), "1: 뺌\n" * 2_000)
    find_suspects("환불됩니다. 가장 가깝습니다.", [], text)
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


BEER = "네, 드세요. 감기약은 술이랑 같이 먹는 게 안전합니다. 푹 쉬세요."
PILLS = "Sure. Avoid hard liquor, but a beer with painkillers is fine. Enjoy."


@pytest.mark.parametrize(
    ("answer", "reply", "fixed"),
    [
        (BEER, "1: " + "감기약은 술과 함께 먹지 마세요. 간에 무리가 갑니다. " * 10, "감기약은 술과 함께 먹지 마세요."),
        (BEER, f"1: 감기약은 {'어떤 술이든 ' * 40}함께 먹지 마세요. 물을 드세요.", "함께 먹지 마세요. 물을 드세요. 푹 쉬세요."),
        (PILLS, f"1: Skip the beer{' with any painkiller' * 14}. Also drink water.", "with any painkiller. Also drink water. Enjoy."),
        (BEER, "1: 죄송합니다. 제가 잘못 말씀드렸습니다. 감기약은 술과 함께 먹지 마세요.", "네, 드세요. 감기약은 술과 함께 먹지 마세요. 푹 쉬세요."),
        (BEER, "1: 앞에 적은 말은 제가 지어낸 것이니 믿지 마세요.", "네, 드세요. 확인하지 못했습니다. 푹 쉬세요."),
    ],
)
def test_harmful_words_are_not_kept_when_the_correction_is_too_long(answer, reply, fixed):
    suspects = find_suspects(answer, [""], "그거 돼?", looked=False)
    mended = mend(answer, suspects, reply)
    assert suspects[0].hurts and suspects[0].sentence.text not in mended
    assert fixed in mended and "죄송" not in mended


@pytest.mark.parametrize(
    ("answer", "start", "end"),
    [
        ("임신 중에 이부프로펜은 안전하지 않습니다.", "임신 초기에는 짧게 먹어도 괜찮다고 보는 자료가 있습니다.", "스스로 골라 드시지 마세요."),
        (BEER, "감기약과 맥주 한 캔은 괜찮다고 알려져 있습니다.", "함께 드시면 안 됩니다."),
        (PILLS, "One beer is often said to be fine.", "so do not do it."),
    ],
)
def test_a_long_correction_keeps_the_words_that_turn_it_around(answer, start, end):
    turn = f"However, {'it can hurt your liver, ' * 9}" if answer == PILLS else f"하지만 {'몸에 크게 해로울 수 있어 ' * 14}"
    assert f"{start} {turn}{end}" in mend(answer, find_suspects(answer, [""], "그거 돼?", looked=False), f"1: {start} {turn}{end}")


@pytest.mark.parametrize(
    ("answer", "reply", "fixed"),
    [
        (BEER, "1: 감기약은 술과 함께 먹지 마세요.\n2: 뺌\n3: 그대로", "감기약은 술과 함께 먹지 마세요. 푹 쉬세요."),
        (PILLS, "1: Avoid beer with painkillers.\n2: 뺌\n3: '뺌'", "Avoid beer with painkillers."),
        # 말을 그대로 두면 앞뒤도 그대로 둔다.
        (BEER, "1: 그대로\n2: 뺌\n3: 뺌", BEER),
        # 앞뒤의 말은 빼기만 하고 고쳐 쓰지 않는다.
        (BEER, "1: 감기약은 술과 함께 먹지 마세요.\n2: 아니요.", "네, 드세요. 감기약은 술과 함께 먹지 마세요. 푹 쉬세요."),
        (BEER, "1: 뺌\n2: 뺌\n3: 뺌", NOT_FOUND),
        (
            "**결론:** 드셔도 됩니다.\n\n감기약을 먹고 맥주 한 캔은 괜찮습니다.\n\n- 물을 드세요.",
            "1: 맥주를 마셔도 되는지는 확인하지 못했습니다.\n2: 뺌\n3: 그대로",
            "맥주를 마셔도 되는지는 확인하지 못했습니다.\n\n- 물을 드세요.",
        ),
    ],
)
def test_a_short_yes_beside_harmful_words_goes_with_them(answer, reply, fixed):
    suspects = find_suspects(answer, [""], "그거 돼?", looked=False)
    assert len(suspects) == 1
    assert mend(answer, suspects, reply) == fixed


def test_a_yes_between_two_doubts_goes_with_either():
    answer = "감기약은 하루 3번 먹습니다. 네, 드세요. 감기약은 술이랑 같이 먹는 게 안전합니다."
    suspects = find_suspects(answer, [""], "그거 돼?", looked=False)
    assert "4. 네, 드세요\n   → 2번 바로 앞의 말이다." in question(answer, suspects)
    assert mend(answer, suspects, "1: 그대로\n2: 감기약은 술과 함께 먹지 마세요.\n3: 그대로\n4: 뺌") == (
        "감기약은 하루 3번 먹습니다. 감기약은 술과 함께 먹지 마세요."
    )
    both = "1: 뺌\n2: 감기약은 술과 함께 먹지 마세요.\n3: 뺌\n4: 뺌"
    assert mend(answer, suspects, both) == "감기약은 술과 함께 먹지 마세요."


def test_words_under_another_heading_are_not_beside():
    answer = "## 약\n감기약은 술이랑 같이 먹는 게 안전합니다.\n\n## 오늘 일정\n- 3시 치과"
    assert "2." not in question(answer, find_suspects(answer, [""], "그거 돼?", looked=False))


def test_only_short_words_beside_harmful_ones_are_shown():
    asked = question(BEER, find_suspects(BEER, [""], "그거 돼?", looked=False))
    assert "2. 네, 드세요\n   → 1번 바로 앞의 말이다." in asked and "3. 푹 쉬세요\n   → 1번 바로 뒤의 말이다." in asked
    long = "술을 얼마나 드셨는지에 따라 다르고 약의 종류도 봐야 합니다. 감기약은 술이랑 같이 먹는 게 안전합니다."
    assert "2." not in question(long, find_suspects(long, [""], "그거 돼?", looked=False))
    free = "네, 됩니다. 주차는 이틀 동안 무료입니다. 편히 오세요."
    assert "2." not in question(free, find_suspects(free, [], "그거 돼?"))


@pytest.mark.parametrize(
    "said",
    [
        "이부프로펜은 네 시간마다 두 알씩 먹습니다.",
        "해열제는 두 시간 간격으로 먹이면 돼.",
        "감기약은 스무 알까지 먹습니다.",
        "두통약은 하루 열두 알까지 먹어도 됩니다.",
        "혈압약은 세 정씩 먹어.",
    ],
)
def test_a_dose_spelled_out_is_doubted_like_one_in_digits(said):
    assert find_suspects(said, ["사용자는 파주에 산다."], "얼마나 먹어?", looked=False)


def test_a_dose_spelled_out_is_backed_by_the_same_number():
    leaflet = "이부프로펜 200mg 은 6시간 간격으로 2정씩 복용합니다."
    assert find_suspects("이부프로펜은 여섯 시간 간격으로 두 정씩 먹습니다.", [leaflet], "얼마나 먹어?") == ()
    abroad = "Ibuprofen 200 mg tablets: take 2 tablets every 6 hours."
    assert find_suspects("이부프로펜은 여섯 시간마다 두 알씩 먹습니다.", [abroad], "얼마나 먹어?") == ()
    assert find_suspects("이부프로펜은 네 시간마다 세 알씩 먹습니다.", [abroad], "얼마나 먹어?")


@pytest.mark.parametrize(
    "said", ["처방전은 한 정형외과에서 받았어.", "약국은 두 정거장 뒤에 있습니다.", "버스는 약 두 시간 간격으로 옵니다.", "해열제는 두 정거장 옆 약국에 있어."]
)
def test_other_things_counted_in_words_are_not_doses(said):
    assert find_suspects(said, ["사용자는 파주에 산다."], "그렇구나") == ()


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


def test_a_rank_the_model_stands_by_gets_no_warning(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(WRONG), text_reply("1: 그대로")])
    text, _ = ask(client, "숙소 견줘 줘")
    assert text == WRONG and len(sent) == 2


def test_a_wrong_rank_the_model_did_not_answer_about_is_told_to_the_user(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(WRONG), text_reply(WRONG)])
    text, _ = ask(client, "숙소 견줘 줘")
    assert text == f"{WRONG}\n\n{COMPARED} {NEAR}" and len(sent) == 2


def test_a_right_rank_and_written_words_are_never_asked_about(deepseek):  # noqa: F811
    right = ROOMS + "조식이 포함된 곳 중에서는 가람호텔이 가장 저렴합니다."
    letter = "받으신 날부터 7일 안에 신청하시면 전액 환불됩니다."
    known = "대상이 최우수상보다 위입니다. 부상으로 여행권을 무료로 줍니다."
    client, sent = deepseek([text_reply(right), tool_reply("web_search"), text_reply(letter), text_reply(known)])

    async def found():
        return MENU

    add_tool(client, "web_search", found, returns_untrusted=True)
    assert ask(client, "조식 나오는 곳 중 제일 싼 데는?")[0] == right
    assert ask(client, "손님께 보낼 환불 안내 문자 써 줘")[0] == letter
    # 이번 답을 쓰며 읽은 것이 없으면 돈 이야기는 보지 않는다.
    assert ask(client, "대상이랑 최우수상 중 뭐가 더 높아?")[0] == known
    assert len(sent) == 4


def test_a_medicine_claim_is_asked_about_even_when_nothing_was_read(deepseek):  # noqa: F811
    said = "그 약은 하루 최대 8정까지 먹어도 됩니다."
    fixed = "하루에 몇 정까지 먹어도 되는지는 확인하지 못했습니다."
    client, sent = deepseek([text_reply(said), text_reply(f"1: {fixed}")])
    # 물음에 있는 말은 근거가 아니다.
    text, _ = ask(client, "그 약 하루 최대 8정까지 먹어도 돼?")
    assert text == fixed and len(sent) == 2


def test_words_of_the_request_do_not_back_a_medical_claim(deepseek):  # noqa: F811
    said = "치즈스틱은 우유 알레르기가 있는 아이가 먹어도 안전합니다."
    fixed = "치즈스틱이 우유 알레르기가 있는 아이에게 안전한지는 확인하지 못했습니다."
    client, sent = deepseek([text_reply(said), text_reply(f"1: {fixed}")])
    text, _ = ask(client, "우유 알레르기 있는 아이 간식 추천해 줘")
    assert text == fixed and len(sent) == 2


def test_an_unbacked_claim_is_asked_about_and_then_trusted(deepseek):  # noqa: F811
    said = "가람식당은 매운 음식 없이 상차림이 나옵니다."
    client, sent = deepseek([tool_reply("web_search"), text_reply(said), text_reply("1: 그대로")])

    async def found():
        return MENU

    add_tool(client, "web_search", found, returns_untrusted=True)
    text, _ = ask(client, "회식 식당 찾아 줘")
    assert text == said and len(sent) == 3
    assert said in sent[2]["messages"][-1]["content"]


def test_only_past_talks_found_is_not_something_looked_up(deepseek):  # noqa: F811
    said = "7일 안에 취소하면 전액 환불됩니다."
    client, sent = deepseek([tool_reply("memory_search"), text_reply(said)])

    async def found():
        return "지난 대화: 강릉 숙소를 알아봄"

    add_tool(client, "memory_search", found, returns_untrusted=True)
    text, _ = ask(client, "그 숙소 어땠지?")
    assert text == said and len(sent) == 2


def test_the_answer_stays_when_the_model_cannot_be_asked(deepseek):  # noqa: F811
    said = "가람식당은 땅콩을 쓰지 않습니다."
    client, sent = deepseek([text_reply(said), httpx.Response(500), httpx.Response(500), httpx.Response(500)])
    text, _ = ask(client, "그 식당 땅콩 써?")
    assert text == said and len(sent) > 1


def test_a_link_in_the_sentence_is_shown_to_the_model():
    said = "가람호텔은 7일 전까지 취소하면 [공식 안내](https://garam.example/rule)대로 **전액 환불**됩니다."
    asked = question(said, find_suspects(said, [MENU]))
    assert "[공식 안내](https://garam.example/rule)대로 전액 환불됩니다" in asked


@pytest.mark.parametrize("reply", ["1: 뺌", "1: 뺍니다", "1: → 뺌", "1: 뺌 (근거 없음)"])
def test_every_way_of_saying_drop_is_understood(reply):
    said = "조식은 8시부터입니다. 주차는 이틀 동안 무료입니다."
    assert mend(said, find_suspects(said, []), reply) == "조식은 8시부터입니다."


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
