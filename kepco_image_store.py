"""Server-side storage for the shared KEPCO contents image."""
from io import BytesIO
from pathlib import Path
import os
import tempfile
from PIL import Image, ImageOps

ROOT = Path(os.environ.get("KEPCO_IMAGE_DIR", str(Path.home() / ".elekby-kepco-images")))
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000


def load_image():
    try:
        return (ROOT / "contents.png").read_bytes()
    except FileNotFoundError:
        return None


def save_image(data):
    target = ROOT / "contents.png"
    if not data or len(data) > MAX_BYTES:
        raise ValueError("8MB 이하의 이미지를 선택해 주세요.")
    try:
        with Image.open(BytesIO(data)) as im:
            if im.format not in {"PNG", "JPEG", "WEBP"} or im.width * im.height > MAX_PIXELS:
                raise ValueError("PNG·JPEG·WebP 형식 및 이미지 크기를 확인해 주세요.")
            image = ImageOps.exif_transpose(im).convert("RGBA")
            image.thumbnail((2480, 3508))
            canvas = Image.new("RGB", image.size, "white")
            canvas.paste(image, mask=image.getchannel("A"))
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("이미지를 읽을 수 없습니다. PNG·JPEG·WebP 파일인지 확인해 주세요.") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            temp = Path(f.name)
            canvas.save(f, format="PNG")
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
