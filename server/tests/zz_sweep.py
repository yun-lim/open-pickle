import asyncio, pytest
from .test_browser_handover import asked_over_a_pay_button, phone, shop  # noqa: F401


@pytest.mark.parametrize("times", [3, 5, 8])
@pytest.mark.parametrize("trip", [0.05, 0.1, 0.25, 0.35, 0.5, 0.8])
@pytest.mark.parametrize("gap", [0.3, 0.4, 0.5])
async def test_sweep(phone, shop, monkeypatch, trip, gap, times):  # noqa: F811
    async with asked_over_a_pay_button(phone, shop, monkeypatch, trip) as app:
        for _ in range(times):
            app.tap(500, x=0.25); await asyncio.sleep(gap)
        await asyncio.sleep(trip + .2)
        paid = "POST /paid" in shop[1]
        loop = asyncio.get_running_loop(); began = loop.time()
        while "POST /paid" not in shop[1] and loop.time() - began < 8:
            app.tap(500, x=0.25); await asyncio.sleep(1)
        print(f"#### 왕복 {trip} 간격 {gap} {times}번 → {'결제됨' if paid else '안 됨'} | 이어서 1초마다 누르면 {loop.time() - began:.0f}초")
        assert not paid


@pytest.mark.parametrize("trip", [0.05, 0.1, 0.25, 0.35, 0.5, 0.8])
@pytest.mark.parametrize("wait", [0.5, 1, 1.5, 2, 3])
async def test_waits(phone, shop, monkeypatch, trip, wait):  # noqa: F811
    async with asked_over_a_pay_button(phone, shop, monkeypatch, trip) as app:
        app.tap(500, x=0.25); await asyncio.sleep(wait)
        n = 0
        while "POST /paid" not in shop[1] and n < 9:
            app.tap(500, x=0.25); n += 1; await asyncio.sleep(1)
        print(f"#### 기다림: 왕복 {trip}, 답하고 {wait}초 뒤부터 1초마다 → {n}번째에 눌림")
