"""모델이 PDF, 엑셀 같은 파일을 만들어 답에 붙인다 (#59)."""
from __future__ import annotations

import csv
import io
import json
import os

import pypdfium2
import pytest
from openpyxl import load_workbook

from app.documents import make_file
from app.files import FileRejected
from app.tools.browser_worker import WebPageReader

from .conftest import TOKEN
from .test_agent import deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_files import ask, replay
from .test_runtime import receive_until
from .test_vault import KEY, PASSWORD, add, inject

needs_chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

TABLE = '항목,금액,전화\n월세,"1,200,000",01012345678\n커피,4500,=1+1\n'


def create(name, content):
    return tool_reply("create_file", json.dumps({"name": name, "content": content}))


def answers(client, conversation_id):
    url = f"/api/v1/conversations/{conversation_id}/messages"
    return [m for m in client.get(url).json()["items"] if m["role"] == "assistant"]


async def no_pdf(html):
    raise AssertionError("PDF 를 만들지 않아야 한다")


def test_a_spreadsheet_comes_attached_to_the_answer(deepseek):  # noqa: F811
    client, sent = deepseek([create("../1월 가계부.xlsx", TABLE), text_reply("표로 정리했습니다")])
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = ask(client, "엑셀로 줘")
        completed = receive_until(ws, "chat.completed")[-1]["data"]
    (answer,) = answers(client, accepted["conversation_id"])
    (file,) = answer["attachments"]
    assert completed["attachments"] == [file]
    assert file["name"] == "1월 가계부.xlsx" and file["mime"].endswith("spreadsheetml.sheet")
    assert file["id"] in sent[1]["messages"][-1]["content"]

    data = client.get(f"/api/v1/files/{file['id']}").content
    assert len(data) == file["size"]
    sheet = load_workbook(io.BytesIO(data)).active
    assert [[cell.value for cell in row] for row in sheet] == [
        ["항목", "금액", "전화"],
        ["월세", 1_200_000, "01012345678"],
        ["커피", 4500, "=1+1"],
    ]
    # 수식처럼 보이는 글은 실행되지 않는 글자로 남는다.
    assert sheet["C3"].data_type == "s" and sheet["B2"].number_format == "#,##0"
    assert sheet["A1"].font.bold and sheet.freeze_panes == "A2"


def test_the_model_can_revise_a_file_it_made(deepseek):  # noqa: F811
    client, sent = deepseek([create("할 일.md", "# 할 일\n\n- 장보기\n"), text_reply("만들었습니다")])
    conversation = ask(client, "할 일 파일로 줘")["conversation_id"]
    (file,) = answers(client, conversation)[0]["attachments"]

    call = tool_reply("read_file", json.dumps({"file_id": file["id"]}))
    client.app.state.runtime.router = replay(client, [call, text_reply("네")], sent)
    ask(client, "청소도 넣어 줘", conversation_id=conversation)
    # 앞서 만든 파일의 id 가 이력에 남아 있어 다시 읽을 수 있다.
    assert file["id"] in json.dumps(sent[-2]["messages"], ensure_ascii=False)
    assert "# 할 일\n\n- 장보기" in sent[-1]["messages"][-1]["content"]


def test_wrong_requests_tell_the_model_why(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            create("a.csv", "항목,금액\n월세,1,200,000\n"),
            create("a.docx", "글"),
            text_reply("만들지 못했습니다"),
        ]
    )
    accepted = ask(client, "표로 줘")
    assert "2번째 줄은 4칸" in sent[1]["messages"][-1]["content"]
    assert ".pdf, .xlsx, .csv, .md, .txt" in sent[2]["messages"][-1]["content"]
    assert answers(client, accepted["conversation_id"])[0]["attachments"] == []


def test_one_answer_carries_five_files_at_most(deepseek):  # noqa: F811
    client, sent = deepseek([create("a.txt", "글"), text_reply("끝")])
    calls = [
        {
            "index": n,
            "id": f"call_{n}",
            "function": {
                "name": "create_file",
                "arguments": json.dumps({"name": f"{n}.txt", "content": "글"}),
            },
        }
        for n in range(6)
    ]
    many = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    client.app.state.runtime.router = replay(client, [many, text_reply("끝")], sent)
    accepted = ask(client, "여섯 개 줘")
    names = [f["name"] for f in answers(client, accepted["conversation_id"])[0]["attachments"]]
    assert sorted(names) == [f"{n}.txt" for n in range(5)]
    assert "5개까지" in sent[-1]["messages"][-1]["content"]


def test_vault_values_do_not_go_into_files(deepseek):  # noqa: F811
    client, sent = deepseek([create("a.txt", f"암호 {PASSWORD}"), text_reply("네")], vault_key=KEY)
    inject(client, add(client)["id"], "password")
    accepted = ask(client, "암호 적어 줘")
    assert "볼트에 있는 값" in sent[1]["messages"][-1]["content"]
    assert answers(client, accepted["conversation_id"])[0]["attachments"] == []


async def test_excel_opens_korean_csv(monkeypatch):
    file = await make_file("file_1", "a.csv", '이름,메모\n민디,"가, 나"\n\n', no_pdf)
    assert file.data == '\ufeff이름,메모\r\n민디,"가, 나"\r\n'.encode()
    assert (file.mime, file.kind) == ("text/csv", "text")


@pytest.mark.parametrize(
    "cell",
    [
        "=1+1",
        "+1+1",
        "@SUM(1)",
        "-1+1",
        "-cmd|' /C calc'!A0",
        '=HYPERLINK("http://evil.test","click")',
        " =1+1",
        "\t=1+1",
        "\u3000=1+1",
        "\x07=1+1",
        "\ufeff=1+1",
        "\uff1d1+1",
        "\t글",
        "+82-10-1234-5678",
        "-5,000+A1",
        "-1원+A1",
    ],
)
async def test_csv_cells_never_run_as_formulas(cell):
    out = io.StringIO()
    csv.writer(out).writerows([["항목", "메모"], ["월세", cell]])
    file = await make_file("file_1", "a.csv", out.getvalue(), no_pdf)
    rows = list(csv.reader(io.StringIO(file.data.decode("utf-8-sig"), newline="")))
    assert rows == [["항목", "메모"], ["월세", "'" + cell.replace("\x07", "")]]


@pytest.mark.parametrize("cell", ["-5,000", "-5,000원", "+3.5%", "-", "-2℃", "a@b.com", "1-2", "'=1"])
async def test_harmless_csv_cells_stay_the_same(cell):
    file = await make_file("file_1", "a.csv", f'항목\n"{cell}"\n', no_pdf)
    assert list(csv.reader(io.StringIO(file.data.decode("utf-8-sig")))) == [["항목"], [cell]]


async def test_odd_tables():
    with pytest.raises(FileRejected, match="csv 를 읽을 수 없습니다"):
        await make_file("file_1", "a.xlsx", '항목\n"열린 따옴표', no_pdf)
    file = await make_file("file_1", "a.xlsx", "항목\n벨\x07소리", no_pdf)
    assert load_workbook(io.BytesIO(file.data)).active["A2"].value == "벨소리"


async def test_korean_bold_and_checkboxes_are_typeset():
    pages = []

    async def keep(html):
        pages.append(html)
        return b"%PDF-"

    content = "**금 36만원(3개월분)**을 냈다. `**그대로**`\n\n- [ ] 두부\n- [x] 우유\n- 2 ** 3 ** 4\n"
    await make_file("file_1", "a.pdf", content, keep)
    body = pages[0].partition("</style>")[2]
    assert "<strong>금 36만원(3개월분)</strong>을" in body
    assert "<code>**그대로**</code>" in body and "2 ** 3 ** 4" in body
    assert body.count('class="box"') == 1 and body.count('class="box done"') == 1
    assert "[ ]" not in body


@needs_chromium
async def test_pdf_keeps_korean_text_and_loads_nothing():
    reader = WebPageReader()
    content = (
        "# 환불 요청서\n\n받는 분: **고객센터**\n\n| 항목 | 금액 |\n| --- | --- |\n| 숙소 | 120,000원 |\n\n"
        '<script>document.title="x"</script>\n\n![그림](http://127.0.0.1:9/a.png)\n\n'
        + "\n\n".join(f"{n}번째 문단입니다." for n in range(120))
    )
    try:
        file = await make_file("file_1", "환불 요청서.pdf", content, reader.print_pdf)
    finally:
        await reader.close()
    pdf = pypdfium2.PdfDocument(file.data)
    pages = [page.get_textpage().get_text_range() for page in pdf]
    text = "".join("".join(pages).split())
    assert len(pages) > 1 and f"2/{len(pages)}" in "".join(pages[1].split())
    assert "환불요청서" in text and "**" not in text and "|" not in text
    assert '<script>document.title="x"</script>' in text and "119번째문단입니다." in text
    # 고칠 때는 조판하기 전 글을 읽는다.
    assert (file.mime, file.kind) == ("application/pdf", "pdf")
    assert "| 숙소 | 120,000원 |" in "".join(file.pages)
