"""Local Tesseract OCR for scanned Scribd page images."""

import os
import shutil
import subprocess
from io import BytesIO

from .images import crop_image_data, fetch_image_bytes


def find_tesseract():
    """Return the configured Tesseract executable or raise an actionable error."""
    configured = os.environ.get("SCRIBD_TESSERACT_CMD")
    executable = configured or shutil.which("tesseract")
    if executable:
        return executable
    raise RuntimeError(
        "OCR requested but Tesseract was not found. Install Tesseract with "
        "Vietnamese data (vie) and set SCRIBD_TESSERACT_CMD when needed."
    )


def _image_size(data):
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            return image.size
    except Exception as error:
        raise RuntimeError(f"OCR could not read the page image: {error}") from error


def _tsv_words(output):
    groups = {}
    for line in output.splitlines()[1:]:
        columns = line.split("\t")
        if len(columns) < 12 or not columns[11].strip():
            continue
        try:
            confidence = float(columns[10])
            left, top, width, height = (int(columns[index]) for index in (6, 7, 8, 9))
        except (ValueError, IndexError):
            continue
        if confidence < 15 or width <= 0 or height <= 0:
            continue
        key = tuple(columns[index] for index in (0, 1, 2, 3, 4))
        item = groups.setdefault(key, {"words": [], "left": left, "top": top, "right": left, "bottom": top})
        item["words"].append(columns[11].strip())
        item["left"] = min(item["left"], left)
        item["top"] = min(item["top"], top)
        item["right"] = max(item["right"], left + width)
        item["bottom"] = max(item["bottom"], top + height)
    return sorted(groups.values(), key=lambda item: (item["top"], item["left"]))


def _full_page_image(page):
    page_width = float(page.get("width") or 0)
    page_height = float(page.get("height") or 0)
    candidates = []
    for image in page.get("images") or []:
        if image.get("w", 0) >= page_width * 0.7 and image.get("h", 0) >= page_height * 0.7:
            candidates.append(image)
    return max(candidates, key=lambda image: image["w"] * image["h"], default=None)


def ocr_page(page, languages="vie+eng", psm=6):
    """Add positioned OCR runs to a page when it has a full-page image and no text."""
    if any((run.get("text") or "").strip() for run in page.get("runs") or []):
        return page
    image = _full_page_image(page)
    if image is None:
        return page
    data = fetch_image_bytes(image["src"])
    data, _ = crop_image_data(data, image.get("crop"))
    image_width, image_height = _image_size(data)
    executable = find_tesseract()
    result = subprocess.run(
        [executable, "stdin", "stdout", "--psm", str(psm), "-l", languages, "tsv"],
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=180,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"Tesseract failed on page {page.get('pageNum')}: {detail}")
    scale_x = float(image["w"]) / image_width
    scale_y = float(image["h"]) / image_height
    runs = []
    for item in _tsv_words(result.stdout.decode("utf-8", "replace")):
        runs.append({
            "text": " ".join(item["words"]),
            "x": float(image["x"]) + item["left"] * scale_x,
            "y": float(image["y"]) + item["top"] * scale_y,
            "w": (item["right"] - item["left"]) * scale_x,
            "size": max(1.0, (item["bottom"] - item["top"]) * scale_y),
            "font": "",
            "color": "rgb(0, 0, 0)",
            "bold": False,
            "italic": False,
        })
    if not runs:
        return {**page, "ocr": True, "ocr_language": languages, "runs": []}
    return {**page, "ocr": True, "ocr_language": languages, "runs": runs}
