"""비서가 자기 모델과 앱 화면을 짐작하지 않고 설정과 앱 코드에 있는 대로 답하는지."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.documents import FORMATS
from app.tools.about import ABOUT_NOW, APP_GUIDE, NOT_ABLE, asks_about_app

from .conftest import TOKEN
from .test_agent import KEY, chat, deepseek, text_reply  # noqa: F401
from .test_runtime import wait_for_task

ANDROID = Path(__file__).resolve().parents[2] / "android/app/src/main"


def about(client):
    return client.portal.call(client.app.state.runtime.tools.get("about_me").handler, {})


def test_the_model_and_version_come_from_the_settings(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("네")], deepseek_model="deepseek-v9-test", version="7.8.9")
    text = about(client)
    assert "정확한 이름: deepseek-v9-test." in text and "서버 버전: 7.8.9" in text
    assert "지식 기준일(컷오프): 서버에도 적혀 있지 않아 모른다" in text


def test_abilities_are_the_tools_that_are_registered(make_client):
    client = make_client()
    tools = client.app.state.runtime.tools
    can = next(line for line in about(client).splitlines() if line.startswith("[할 수 있는 일]"))
    assert all(tool.title in can for tool in tools.tools)
    assert "메일 보내기" not in can
    assert "- Google 일정, 메일, 할 일, 드라이브는 이 서버에 설정되어 있지 않아 할 수 없다" in about(client)
    # 없는 기능이라고 적은 것을 할 수 있게 되면 여기서 걸린다.
    for word in re.findall(r"전화|문자|카카오톡|다른 앱|그림|소리", NOT_ABLE):
        assert not any(word in tool.title for tool in tools.tools), word


def test_the_file_formats_are_the_ones_it_can_make(make_client):
    text = about(make_client())
    (line,) = [line for line in text.splitlines() if line.startswith("- 파일 만들기:")]
    assert all(suffix in line for suffix in FORMATS)
    assert "한글(hwp, hwpx) 파일은 만들지 못한다" in line
    assert "원래의 글꼴, 색, 그림, 링크, 머리말, 쪽 배치는 옮겨지지 않는다" in line


def test_no_key_token_or_address_is_told(deepseek):  # noqa: F811
    secrets = {
        "public_base_url": "https://my-phone-server.example.ts.net",
        "deepseek_base_url": "https://models.example.com/v1",
        "search_api_key": "search-key-for-this-test",
    }
    client, _ = deepseek([text_reply("네")], **secrets)
    text = about(client)
    settings = client.app.state.runtime.settings
    for secret in (*secrets.values(), KEY, TOKEN, settings.database_url, settings.redis_url):
        assert secret not in text
    assert "://" not in text


def test_the_guide_uses_words_that_are_on_the_screen():
    if not ANDROID.exists():
        pytest.skip("앱 코드가 없다")
    app = "\n".join(p.read_text() for p in [*ANDROID.rglob("*.kt"), ANDROID / "res/values/strings.xml"])
    quoted = re.findall(r"'([^']+)'", APP_GUIDE)
    assert len(quoted) > 10
    assert [words for words in quoted if words not in app] == []
    # 초록 점은 연결이 정상일 때만 그린다.
    assert "connected = connection.tone == ConnectionTone.Connected" in app
    assert 'contentDescription = "실시간 연결됨"' in app


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("너의 정확한 모델명은?", True),
        ("날리지 컷오프는?", True),
        ("오픈 피클 옆에 초록색 상태표시는 실제 서버 상태표시 맞아?", True),
        ("넌 무슨 모델이야", True),
        ("너 언제까지 학습했어?", True),
        ("앱에서 초록 점은 무슨 뜻이야?", True),
        ("넌 뭘 할 수 있어?", True),
        ("너 버전 몇이야?", True),
        ("내일 파주 날씨 알려 줘", False),
        ("냉장고 모델명 뭐가 좋아?", False),
        ("너 이 메일 영어로 번역할 수 있어?", False),
        ("초록색 셔츠 추천해 줘", False),
        ("회의 시점을 오후로 바꿔 줘", False),
    ],
)
def test_the_answer_starts_from_what_the_server_knows(deepseek, text, expected):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    wait_for_task(client, chat(client, text)["task_id"], "completed")
    read = [m for m in sent[0]["messages"] if str(m["content"]).startswith(ABOUT_NOW)]
    assert len(read) == expected == asks_about_app(text)
    if expected:
        assert client.app.state.runtime.settings.deepseek_model in read[0]["content"]
        assert sent[0]["messages"][-1]["role"] == "user"


def test_the_guide_is_not_in_every_request(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("맑습니다")])
    wait_for_task(client, chat(client, "내일 날씨 어때?")["task_id"], "completed")
    assert "초록 점" not in str(sent[0]["messages"])
    offered = {t["function"]["name"]: t["function"] for t in sent[0]["tools"]}
    assert "모델 이름" in offered["about_me"]["description"]
