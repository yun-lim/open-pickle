"""임시: 진짜 서버를 메모리 저장소로 켜고 지어낸 지난 대화를 채운다."""
import asyncio, io, sys
from datetime import timedelta

sys.path.insert(0, "server")
import uvicorn
from PIL import Image, ImageDraw

from app.config import Settings
from app.files import FileRecord
from app.main import create_app
from app.store import MAIN_CONVERSATION_ID, utcnow

PORT, TOKEN, COUNT = 18745, "synthetic-ui-smoke-only", 260
# 옛 KTX 글, 파일이 붙은 글, 최근 KTX 글
KTX = {120: "KTX 부산 예매 좀 알아봐 줘", 121: "**KTX** 는 오전 9시와 10시 30분이 비어 있습니다.", 230: "그때 KTX 몇 시였지?"}


def picture(n):
    image = Image.new("RGB", (900, 600 if n % 2 else 1200))
    draw = ImageDraw.Draw(image)
    for y in range(image.height):
        t = y / image.height
        draw.line([(0, y), (900, y)], fill=(int(80 + n * 37 % 150 * (1 - t)), int(70 + n * 71 % 160 * t), int(90 + n * 13 % 120)))
    draw.ellipse([560, image.height // 4, 740, image.height // 4 + 180], fill=(250, 245, 235))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue(), image.width, image.height


async def fill(store):
    await store.ensure_conversation(MAIN_CONVERSATION_ID)
    now = utcnow()
    for n in range(COUNT):
        user = n % 2 == 0
        text = KTX.get(n, f"글 {n}") if n in KTX else f"글 {n}"
        files = []
        if user and n % 18 == 0:
            data, w, h = picture(n)
            files.append(FileRecord(f"file_p{n}", f"사진 {n}.jpg", "image/jpeg", "image", len(data), data=data, width=w, height=h))
        if n in (124, 200):
            data = b"%PDF-1.4\n%%EOF"
            files.append(FileRecord(f"file_d{n}", "임대차 계약서.pdf" if n == 124 else "카드 명세서.pdf", "application/pdf", "pdf", len(data), data=data))
        for file in files:
            await store.add_file(file)
        saved = await store.add_message(MAIN_CONVERSATION_ID, "user" if user else "assistant", text, task_id=f"task_{n // 2}", file_ids=[f.id for f in files])
        store.messages[saved.id] = saved.model_copy(update={"created_at": now - timedelta(hours=6 * (COUNT - n))})


app = create_app(Settings(api_token=TOKEN, store="memory"))
asyncio.run(fill(app.state.runtime.store))
uvicorn.run(app, host="127.0.0.1", port=PORT)
