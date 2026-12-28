"""볼트의 카드 번호와 유효기간을 페이지의 칸이 받는 꼴로 적는다.

같은 값도 사이트마다 칸이 다르다: 번호를 네 자리씩 네 칸에 나누거나, 달을 08·8월·August 로 고르거나, 해를 두 자리만 받는다.
"""
from __future__ import annotations

import re
from typing import Any

CARD_FIELDS = ("number", "exp_month", "exp_year", "expiry")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# 칸이 받는 글자 수, 이름, 선택지와, 같은 폼에서 그 뒤에 이어지는 칸들이 받는 글자 수
FIELD_JS = """
el => {
  const names = [el.placeholder, el.getAttribute('aria-label'), ...[...(el.labels ?? [])].map(label => label.innerText)];
  return {
    max: el.maxLength ?? -1, name: names.filter(Boolean).join(' '), options: [...(el.options ?? [])].map(o => [o.label, o.value]),
    boxes: (BOXES)(el).map(box => box.maxLength),
  };
}
"""
BOXES_JS = """
el => {
  const inputs = [...(el.form ?? document).querySelectorAll('input')].filter(one =>
    ['text', 'tel', 'number', 'password'].includes(one.type) && one.getBoundingClientRect().width > 0);
  return inputs.includes(el) ? inputs.slice(inputs.indexOf(el)) : [];
}
"""
FIELD_JS = FIELD_JS.replace("BOXES", BOXES_JS.strip())


async def write_card(handle: Any, field: str, value: str, timeout: int) -> None:
    """값을 적거나 고른다. 맞는 선택지가 없으면 오류를 낸다. 오류에는 값이 들어 있을 수 있다."""
    found = await handle.evaluate(FIELD_JS)
    if found["options"]:
        await handle.select_option(index=_option(found["options"], field, value), timeout=timeout)
    elif field == "number" and (count := _boxes(found["boxes"], len(digits := re.sub(r"[\s-]", "", value)))):
        boxes = await (await handle.evaluate_handle(BOXES_JS)).get_properties()
        for box, size in zip(list(boxes.values())[:count], found["boxes"], strict=False):
            await box.as_element().fill(digits[:size], timeout=timeout)
            digits = digits[size:]
    else:
        await handle.fill(_written(field, value, found["max"], found["name"]), timeout=timeout)


def _boxes(sizes: list[int], length: int) -> int:
    """번호가 나뉘어 들어갈 칸의 수. 나뉜 칸이 아니면 0 이다."""
    total = 0
    for count, size in enumerate(sizes, 1):
        if not 2 <= size <= 6:
            return 0
        total += size
        if total >= length:
            return count if total == length else 0
    return 0


def _option(options: list[list[str]], field: str, value: str) -> int:
    """그 달이나 해를 뜻하는 선택지. 값(value)은 0부터 세기도 하므로 보이는 이름을 먼저 본다."""


    def means(text: str) -> int | None:
        if field == "exp_month" and text.strip()[:3].lower() in MONTHS:
            return MONTHS.index(text.strip()[:3].lower()) + 1
        number = re.fullmatch(r"\D*(\d{1,4})\D*", text)
        return int(number[1]) % 100 if number else None

    wanted = means(value)
    for part in (0, 1):
        meanings = [means(option[part]) for option in options]
        if wanted is not None and wanted in meanings:
            return meanings.index(wanted)
        if any(meaning is not None for meaning in meanings):
            break
    raise ValueError("no option for the card")


def _written(field: str, value: str, longest: int, name: str) -> str:
    if field == "number" or not re.fullmatch(r"[\d/]+", value):
        return value
    long_year = "yyyy" in name.lower()
    if field == "exp_month":
        return value.zfill(2)
    if field == "exp_year":
        if longest == 2 or ("yy" in name.lower() and not long_year):
            return value[-2:]
        return f"20{value}" if len(value) == 2 and (long_year or longest == 4) else value
    month, year = value.split("/")
    if longest == 4:
        return month + year
    return f"{month}/20{year}" if long_year or longest == 7 else value
