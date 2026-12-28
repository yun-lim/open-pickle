"""결제창의 링크를 연 뒤 결제창이 은행으로 스스로 보내는 경우. 커밋하지 않는다."""
import asyncio

import pytest

from .test_browser_login import (  # noqa: F401
    act_there, browser_user_text, chromium, go_to_pay, phone, press, shop, sites, user,
)


@chromium
@pytest.mark.parametrize("first", ["link", "press"])
@pytest.mark.parametrize("by", ["redirect", "script"])
async def test_bank(user, sites, first, by):  # noqa: F811
    where, seen = sites
    bank = f"{where['idp']}/bank"
    hop = f"=> {bank}" if by == "redirect" else f"<script>location.href = '{bank}'</script>"
    seen.pages["/pg/next"] = hop
    seen.pages["/bank"] = f"<h1>은행</h1><script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 300)</script>"
    window = "<h1>결제창</h1><a href='/pg/next'>카드 고르기</a><button onclick=\"location.href = '/pg/next'\">승인</button>"
    await go_to_pay(user, sites, window, "바로 결제")
    if first == "link":
        await act_there(user, ("click", "카드 고르기", {}))
    else:
        await press(user, ("click", "승인", {}))
    await asyncio.sleep(1)
    page = await user.call("browser_look")
    print("\nBANK", first, by, page["url"].split("/", 3)[-1], "가게에 실림", "shop.example /paid" in seen.logged_in)
