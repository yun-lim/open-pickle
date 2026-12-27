"""Scratch: 방향과 위치 정보가 든 큰 사진, 투명 PNG, PDF, 너무 큰 글, 받지 않는 문서."""
import sys, zipfile
from pathlib import Path
from PIL import Image, ImageDraw
out = Path(sys.argv[1]); out.mkdir(exist_ok=True)
# 바로 세우면 위쪽이 빨강인 세로 사진을 옆으로 눕혀 저장하고 "돌려서 보라"는 표시를 넣는다.
up = Image.new("RGB", (3000, 4000), (40, 90, 200)); d = ImageDraw.Draw(up); d.rectangle((0, 0, 3000, 1200), fill=(230, 40, 40)); d.ellipse((1200, 2200, 1800, 2800), fill=(250, 220, 60))
ex = Image.Exif(); ex[0x0112] = 6; gps = ex.get_ifd(0x8825); gps[1] = "N"; gps[2] = (37.0, 43.0, 1.0); gps[3] = "E"; gps[4] = (126.0, 45.0, 2.0)
up.rotate(90, expand=True).save(out / "rotated.jpg", quality=90, exif=ex)
logo = Image.new("RGBA", (600, 900), (0, 0, 0, 0)); d = ImageDraw.Draw(logo); d.rectangle((0, 0, 600, 300), fill=(230, 40, 40, 255)); d.rectangle((0, 600, 600, 900), fill=(40, 160, 60, 255)); logo.save(out / "clear.png")
Image.new("RGB", (595, 842), "white").save(out / "contract.pdf")
(out / "big.txt").write_bytes(b"a" * (21 * 1024 * 1024))
with zipfile.ZipFile(out / "report.docx", "w") as z: z.writestr("word/document.xml", "<w/>")
