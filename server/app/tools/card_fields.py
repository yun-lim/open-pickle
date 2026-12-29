"""볼트의 카드 번호와 유효기간을 페이지의 칸이 받는 꼴로 적는다.

같은 값도 사이트마다 칸이 다르다: 번호를 네 자리씩 네 칸에 나누거나, 달을 08·8월·August 로 고르거나, 해를 두 자리만 받는다.
"""
from __future__ import annotations

import re
from typing import Any

from .browser_worker import read_value

CARD_FIELDS = ("number", "exp_month", "exp_year", "expiry")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# 칸이 받는 글자 수, 이름, 선택지와, 같은 폼에서 바로 앞에 있는 칸들과 이 칸부터 이어지는 칸들이 받는 글자 수와 든 글
FIELD_JS = """
el => {
  const names = [el.placeholder, el.getAttribute('aria-label'), ...[...(el.labels ?? [])].map(label => label.innerText)];
  const inputs = (INPUTS)(el), at = inputs.indexOf(el), all = inputs.map(one => [one.maxLength, one.value]);
  return {
    max: el.maxLength ?? -1, name: names.filter(Boolean).join(' '), options: [...(el.options ?? [])].map(o => [o.label, o.value]),
    before: at < 0 ? [] : all.slice(Math.max(0, at - 4), at), boxes: at < 0 ? [[-1, el.value ?? '']] : all.slice(at),
  };
}
"""
INPUTS_JS = """
el => [...(el.form ?? document).querySelectorAll('input')].filter(one =>
  ['text', 'tel', 'number', 'password'].includes(one.type) && one.getBoundingClientRect().width > 0)
"""
FIELD_JS = FIELD_JS.replace("INPUTS", INPUTS_JS.strip())
NEXT_BOXES_JS = f"el => {{ const inputs = ({INPUTS_JS.strip()})(el); return inputs.slice(inputs.indexOf(el)); }}"


class DoesNotFit(ValueError):
    """칸이 카드의 값을 다 받지 않는다."""


async def write_card(handle: Any, field: str, value: str, timeout: int) -> None:
    """값을 적거나 고른다. 맞는 선택지가 없거나 칸에 다 들어가지 않으면 오류를 낸다. 오류에는 값이 들어 있을 수 있다."""
    found = await read_value(handle, FIELD_JS)
    if found["options"]:
        await handle.select_option(index=_option(found["options"], field, value), timeout=timeout)
    elif field == "number":
        await _write_number(handle, re.sub(r"[\s-]", "", value), found, timeout)
    else:
        text = _written(field, value, found["max"], found["name"])
        if 0 <= found["max"] < len(text):
            raise DoesNotFit
        await handle.fill(text, timeout=timeout)


async def _write_number(handle: Any, number: str, found: dict[str, Any], timeout: int) -> None:
    """번호 칸이 나뉘어 있으면 이어지는 칸까지 나누어 적는다. 모델은 첫 칸만 고르기도, 칸마다 한 단계씩 적기도 한다."""
    before, sizes = found["before"], [size for size, _ in found["boxes"]]
    left = number[_written_before(before, number) :]
    count = _boxes(sizes, len(left))
    if len(left) == len(number) and before:
        size, text = before[-1]
        # 바로 앞 칸이 번호의 첫 칸이거나 번호가 이미 다 들어 있으면, 여기서부터 적은 번호는 틀린 번호다.
        if (not text and _boxes([size, *sizes], len(number))) or re.sub(r"\D", "", text) == number:
            raise DoesNotFit
    if not count and (len(left) < len(number) or 0 <= found["max"] < len(number)):
        raise DoesNotFit
    if count:
        boxes = await (await handle.evaluate_handle(NEXT_BOXES_JS)).get_properties()
        rest = left
        for box, size in zip(list(boxes.values())[:count], sizes, strict=False):
            await box.as_element().fill(rest[:size], timeout=timeout)
            rest = rest[size:]
    else:
        await handle.fill(number, timeout=timeout)
    # 글자 수를 적어 두지 않고 스크립트로 자르는 칸도 있다. 사이트가 * 로 가려 보이는 칸은 확인할 수 없다.
    texts = [text for _, text in (await read_value(handle, FIELD_JS))["boxes"]]
    if re.search(r"[*•●]", "".join(texts[: count or 1])) is None and not re.sub(r"\D", "", "".join(texts)).startswith(left):
        raise DoesNotFit


def _written_before(before: list[list[Any]], number: str) -> int:
    """바로 앞의 나뉜 칸들에 이미 들어간 번호의 자릿수."""
    for start in range(len(before)):
        text = "".join(text for _, text in before[start:])
        if all(4 <= size <= 6 and len(text) == size for size, text in before[start:]) and number.startswith(text):
            return len(text)
    return 0


def _boxes(sizes: list[int], length: int) -> int:
    """번호가 나뉘어 들어갈 칸의 수. 나뉜 칸이 아니면 0 이다. 세 자리보다 짧은 칸은 유효기간의 칸이다."""
    total = 0
    for count, size in enumerate(sizes, 1):
        total += size
        if not 3 <= size <= 6 or total > length:
            return 0
        if total == length:
            return count
        if size == 3:
            return 0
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
