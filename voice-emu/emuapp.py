"""Scratch: 실제 서버에 화면 시험용 browser_act 만 바꿔 넣는다. 승인 카드 모양은 서버의 Step 과 같다."""
from contextlib import asynccontextmanager
from app.main import app
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool
_l = app.router.lifespan_context
async def act(arguments): return "입력하고 눌렀습니다"
@asynccontextmanager
async def lifespan(a):
    async with _l(a) as state:
        a.state.runtime.tools.register(Tool(ToolSpec("browser_act", "화면 시험", {"type": "object", "properties": {}}), RiskLevel.MEDIUM, act, title="웹페이지 입력·클릭"))
        yield state
app.router.lifespan_context = lifespan
