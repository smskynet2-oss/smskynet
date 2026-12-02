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


def banner_image(data, size=None):
    """Trim plain white margins, then fit the original HWP banner dimensions."""
    from PIL import ImageChops

    with Image.open(BytesIO(data)) as src:
        image = src.convert("RGB")
    difference = ImageChops.difference(image, Image.new("RGB", image.size, "white"))
    mask = difference.convert("L").point(lambda value: 255 if value > 20 else 0)
    box = mask.getbbox()
    if box:
        image = image.crop(box)
    if size:
        image = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
    return image


def banner_thumbnail(data):
    image = banner_image(data)
    image.thumbnail((520, 140), Image.Resampling.LANCZOS)
    return image


def replace_hwp_banner(hwp, data):
    """Replace only the original regular CFB PNG stream, preserving other streams."""
    import struct
    import zlib

    out = bytearray(hwp)
    if out[:8] != bytes.fromhex("d0cf11e0a1b11ae1"):
        raise ValueError("한글 파일 형식을 확인할 수 없습니다.")
    def u32(offset):
        return struct.unpack_from("<I", out, offset)[0]
    def put(offset, value):
        struct.pack_into("<I", out, offset, value)
    sector_size = 1 << struct.unpack_from("<H", out, 30)[0]
    if sector_size not in (512, 4096) or len(out) % sector_size or u32(72):
        raise ValueError("이 한글 양식의 저장 구조는 배너 교체를 지원하지 않습니다.")
    per = sector_size // 4
    end, free, fat_mark = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
    offset = lambda sid: (sid + 1) * sector_size
    fat_ids = [u32(76 + 4*i) for i in range(u32(44))]
    fat = [v for sid in fat_ids for v in struct.unpack_from(f"<{per}I", out, offset(sid))]
    def chain(start):
        seen = set()
        while start != end:
            if start >= len(fat) or start in seen or offset(start) + sector_size > len(out):
                raise ValueError("한글 파일의 이미지 저장 위치를 읽을 수 없습니다.")
            seen.add(start)
            yield start
            start = fat[start]

    matches = []
    for sid in chain(u32(48)):
        for pos in range(offset(sid), offset(sid) + sector_size, 128):
            length = struct.unpack_from("<H", out, pos+64)[0]
            if length == 24 and out[pos+66] == 2 and out[pos:pos+length-2].decode("utf-16le") == "BIN0003.png":
                matches.append(pos)
    if len(matches) != 1:
        raise ValueError("한글 양식의 원본 배너를 찾지 못했습니다.")
    entry = matches[0]
    original_size = struct.unpack_from("<Q", out, entry+120)[0]
    cutoff = u32(56)
    if original_size < cutoff:
        raise ValueError("한글 양식의 배너 저장 형식이 예상과 다릅니다.")
    old_ids = list(chain(u32(entry+116)))
    original = b"".join(out[offset(s):offset(s)+sector_size] for s in old_ids)[:original_size]
    png_signature = b"\x89PNG\r\n\x1a\n"
    compressed = not original.startswith(png_signature)
    old_png = zlib.decompress(original, -15) if compressed else original
    if not old_png.startswith(png_signature):
        raise ValueError("한글 양식에서 배너 PNG를 확인할 수 없습니다.")
    with Image.open(BytesIO(old_png)) as im:
        size = im.size
    if not (size[0] > 2 * size[1] and size[0] * size[1] <= MAX_PIXELS):
        raise ValueError("원본 배너의 크기가 예상과 다릅니다.")
    banner = banner_image(data, size)
    def encode(level):
        buf = BytesIO()
        banner.save(buf, format="PNG", compress_level=level)
        png = buf.getvalue()
        if not compressed:
            return png
        encoder = zlib.compressobj(level, wbits=-15)
        return encoder.compress(png) + encoder.flush()
    replacement = encode(6)
    if len(replacement) < cutoff:
        replacement = encode(0)
    if len(replacement) < cutoff:
        raise ValueError("배너 이미지가 한글 양식의 저장 크기보다 작습니다.")

    count = (len(replacement)+sector_size-1)//sector_size
    used = old_ids[:count]
    initial_sectors = len(out)//sector_size-1
    more = max(0, count-len(used))
    extra_fat = 0
    while initial_sectors + more + extra_fat > (len(fat_ids) + extra_fat)*per:
        extra_fat += 1
    if len(fat_ids) + extra_fat > 109:
        raise ValueError("한글 문서에 삽입하기에 이미지가 너무 큽니다.")
    used.extend(range(initial_sectors, initial_sectors + more))
    new_fat = list(range(initial_sectors+more, initial_sectors+more+extra_fat))
    out.extend(b"\x00"*sector_size*(more+extra_fat))
    fat.extend([free]*(extra_fat*per))
    for sid in old_ids[len(used):]:
        fat[sid] = free
    for i, sid in enumerate(used):
        fat[sid] = used[i+1] if i+1 < len(used) else end
        chunk = replacement[i*sector_size:(i+1)*sector_size]
        out[offset(sid):offset(sid)+sector_size] = chunk.ljust(sector_size, b"\x00")
    for sid in new_fat:
        put(76+len(fat_ids)*4, sid)
        fat_ids.append(sid)
        fat[sid] = fat_mark
    put(44, len(fat_ids))
    put(entry+116, used[0])
    struct.pack_into("<Q", out, entry+120, len(replacement))
    for i, sid in enumerate(fat_ids):
        struct.pack_into(f"<{per}I", out, offset(sid), *fat[i*per:(i+1)*per])
    return bytes(out)
