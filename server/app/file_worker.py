"""받은 사진과 영상의 장면, PDF 를 모델이 읽을 글과 그림으로 바꾸는 별도 프로세스.

망가졌거나 악의적인 파일이 서버를 멈추지 못하게 files.py 가 메모리·시간 상한을 두고 따로 띄운다.
서버 코드를 불러오지 않는다. 표준 입력으로 파일을 받아 표준 출력에 JSON 을 쓴다.
사용자에게 보여 줄 실패는 {"error": "..."} 로 돌려준다.
"""
from __future__ import annotations

import base64
import io
import json
import resource
import runpy
import sys
from pathlib import Path
from typing import Any

MEMORY_LIMIT_BYTES = 1_500_000_000
CPU_LIMIT_SECONDS = 25

MAX_IMAGE_PIXELS = 60_000_000
IMAGE_MAX_SIDE = 2048
SCENE_MAX_SIDE = 1024
JPEG_QUALITY = 85

PDF_MIME = "application/pdf"
MAX_PDF_PAGES = 200
# 글이 이보다 적은 쪽은 스캔한 그림으로 본다.
SCANNED_PAGE_MAX_CHARS = 20
MAX_SCANNED_PAGES = 5
SCANNED_PAGE_SIDE = 1600


class Unreadable(Exception):
    """사용자에게 그대로 보여 줄 이유. mime 은 여기서만 읽지 못할 뿐 사용자는 열 수 있는 문서일 때 적는다."""

    def __init__(self, reason: str, mime: str = "") -> None:
        super().__init__(reason)
        self.mime = mime


def _jpeg(image: Any) -> str:
    from PIL import Image

    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        paper = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(paper, image)
    out = io.BytesIO()
    # 새로 저장하므로 촬영 위치 같은 EXIF 가 남지 않는다.
    image.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY)
    return base64.b64encode(out.getvalue()).decode()


def read_image(data: bytes, max_side: int = IMAGE_MAX_SIDE) -> dict[str, Any]:
    from PIL import ExifTags, Image, ImageOps

    Image.MAX_IMAGE_PIXELS = None
    image = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise Unreadable("사진이 너무 큽니다. 크기를 줄여 다시 올려 주세요")
    # 앱이 보일 크기. 옆으로 누운 사진은 바로 세우면 가로와 세로가 바뀐다. 회전 값이 숫자가 아닌 사진도 있다.
    width, height = image.size
    if image.getexif().get(ExifTags.Base.Orientation) in (5, 6, 7, 8):
        width, height = height, width
    image.draft("RGB", (max_side, max_side))
    image = ImageOps.exif_transpose(image)
    image.thumbnail((max_side, max_side))
    return {"pages": [], "images": [_jpeg(image)], "width": width, "height": height}


def read_scenes(data: bytes) -> dict[str, Any]:
    """길이(4바이트)를 앞에 적어 이어 붙인 사진들. 크기는 첫 장면의 것이다."""
    scenes = []
    while data:
        end = 4 + int.from_bytes(data[:4])
        scenes.append(read_image(data[4:end], SCENE_MAX_SIDE))
        data = data[end:]
    return scenes[0] | {"images": [scene["images"][0] for scene in scenes]}


def read_pdf(data: bytes) -> dict[str, Any]:
    import pypdfium2

    try:
        document = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise Unreadable("암호가 걸린 PDF 입니다. 암호를 푼 뒤 다시 올려 주세요", PDF_MIME) from None
        raise
    if len(document) > MAX_PDF_PAGES:
        raise Unreadable(f"PDF 는 {MAX_PDF_PAGES}쪽까지 읽습니다. 나눠서 올려 주세요", PDF_MIME)
    pages: list[str] = []
    images: list[str] = []
    for number in range(len(document)):
        page = document[number]
        text = page.get_textpage().get_text_bounded().replace("\r\n", "\n").strip()
        if len("".join(text.split())) < SCANNED_PAGE_MAX_CHARS and len(images) < MAX_SCANNED_PAGES:
            scale = SCANNED_PAGE_SIDE / max(*page.get_size(), 1)
            images.append(_jpeg(page.render(scale=min(scale, 4)).to_pil()))
            text = f"{text}\n(그림으로 된 쪽: 사진 {len(images)})".strip()
        pages.append(text)
    return {"pages": pages, "images": images}


def read_office(data: bytes) -> dict[str, Any]:
    # 서버의 다른 모듈을 불러올 수 없게 띄우므로(-I) 옆의 파일 하나만 이름으로 읽는다.
    reader = runpy.run_path(str(Path(__file__).with_name("office_reader.py")), run_name="office_reader")
    return reader["read"](data)


def main() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_SECONDS, CPU_LIMIT_SECONDS))
    data = sys.stdin.buffer.read()
    try:
        readers = {"image": read_image, "scenes": read_scenes, "pdf": read_pdf, "office": read_office}
        result = readers[sys.argv[1]](data)
    except Unreadable as exc:
        result = {"error": str(exc), "mime": exc.mime}
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
