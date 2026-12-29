"""Fetch images and crop sprites for Word output."""

import base64
import urllib.request
from io import BytesIO
from urllib.parse import unquote


def fetch_image_bytes(src, timeout_seconds=30):
    """Download an image used on a Scribd page (or decode a data: URL)."""
    if src.startswith("data:"):
        header, _, payload = src.partition(",")
        if ";base64" in header:
            return base64.b64decode(payload)
        return unquote(payload).encode("latin-1")

    request = urllib.request.Request(
        src,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) scribd-downloader",
            "Referer": "https://www.scribd.com/",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        return response.read()


def apply_picture_crop(picture, crop):
    """
    Crop an inline python-docx picture to the part Scribd actually shows.

    crop holds fractions (0-1) to cut from each side; Word stores them in
    a:srcRect as 1/1000 of a percent.
    """
    if not crop:
        return

    values = {
        side: int(round(max(0.0, min(1.0, float(crop.get(side) or 0))) * 100000))
        for side in ("left", "top", "right", "bottom")
    }
    if not any(values.values()):
        return

    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    blip_fill = picture._inline.graphic.graphicData.pic.blipFill
    src_rect = blip_fill.find(qn("a:srcRect"))
    if src_rect is None:
        src_rect = OxmlElement("a:srcRect")
        blip = blip_fill.find(qn("a:blip"))
        blip.addnext(src_rect)
    for side, attribute in (("left", "l"), ("top", "t"), ("right", "r"), ("bottom", "b")):
        if values[side]:
            src_rect.set(attribute, str(values[side]))


def crop_image_data(data, crop):
    """
    Cut an image down to the part Scribd shows (sprites are clipped with CSS).

    Word cannot reliably crop pictures itself: a JPEG cropped on both top and
    bottom to a sliver (e.g. a 1px rule from a sprite) is silently not drawn.
    So the pixels are cropped here with Pillow when it is installed.

    Returns:
        (image bytes, crop still to apply in Word or None)
    """
    if not crop or not any(float(crop.get(side) or 0) > 0 for side in ("left", "top", "right", "bottom")):
        return data, None
    try:
        from PIL import Image
    except ImportError:
        return data, crop

    try:
        image = Image.open(BytesIO(data))
        width, height = image.size
        left = int(round(float(crop.get("left") or 0) * width))
        top = int(round(float(crop.get("top") or 0) * height))
        right = width - int(round(float(crop.get("right") or 0) * width))
        bottom = height - int(round(float(crop.get("bottom") or 0) * height))
        right = max(right, min(width, left + 1))
        bottom = max(bottom, min(height, top + 1))
        cropped = image.crop((left, top, right, bottom))
        output = BytesIO()
        if image.format == "JPEG" and cropped.mode in ("RGB", "L", "CMYK"):
            cropped.save(output, format="JPEG", quality=95)
        else:
            cropped.save(output, format="PNG")
        return output.getvalue(), None
    except Exception:  # unreadable image: let Word try with a srcRect crop
        return data, crop
