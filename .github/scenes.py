"""임시: 그림에 쓸 장면(walk 가로, tall 세로)을 만든다."""
import pathlib, sys
from PIL import Image, ImageDraw, ImageFont
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
font = ImageFont.truetype(sys.argv[2], 54)
for name, size in (("walk", (1024, 576)), ("tall", (576, 1024))):
    w, h = size
    for n in range(24):
        im = Image.new("RGB", size); d = ImageDraw.Draw(im)
        for y in range(h):
            t = y / h
            d.line([(0, y), (w, y)], fill=(int(150 + 60 * (1 - t)), int(170 + 30 * (1 - t)), int(190 + 20 * t)) if t < .6 else (120, 112, 104))
        x = w // 3 - n * 14
        d.rectangle([x, h // 4, x + w // 2, h * 3 // 4], fill=(196, 160, 120)); d.rectangle([x + 20, h // 4 + 20, x + w // 2 - 20, h // 4 + 110], fill=(60, 44, 36))
        d.text((x + 40, h // 4 + 32), "바른빵집" if name == "walk" else "세탁기", font=font, fill=(250, 240, 220))
        d.rectangle([x + 60, h // 2, x + 150, h * 3 // 4], fill=(90, 66, 50)); d.ellipse([w - 170 + n * 3, 40, w - 80 + n * 3, 130], fill=(255, 236, 180))
        im.save(out / f"{name}-{n}.jpg", quality=85)
