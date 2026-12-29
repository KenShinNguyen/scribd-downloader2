"""Shared reading order, heading and table inference for reflowable formats."""

import re
from statistics import median_low

from .layout import layout_page, paragraph_text, starts_with_list_marker


BULLET = re.compile(r"^[•●▪■‣⁃◦·*–—-]\s+")
LEADER = re.compile(r"\.{4,}|…{2,}")


def _row(block):
    if block["type"] != "paragraph" or not block["tab_stops"]:
        return None
    text = paragraph_text(block)
    cells = [part.strip() for part in text.split("\t")]
    positions = [block["x"], *block["tab_stops"]]
    if (len(cells) != len(positions) or not all(cells)
            or LEADER.search(text) or starts_with_list_marker(text)):
        return None
    return positions, cells


def _table_at(blocks, start):
    """Only group adjacent, populated rows with stable column positions."""
    first = blocks[start]
    initial = _row(first)
    if not initial:
        return None
    columns, cells = initial
    rows = [cells]
    previous = first
    for index in range(start + 1, len(blocks)):
        block = blocks[index]
        row = _row(block)
        if not row or len(row[0]) != len(columns):
            break
        size = max(first["size"], block["size"])
        if not 0 < block["y"] - previous["y"] <= 2.5 * size:
            break
        if any(abs(a - b) > 0.6 * size for a, b in zip(columns, row[0])):
            break
        rows.append(row[1])
        previous = block

    # Avoid turning pairs of right-aligned dates or isolated field/value
    # labels into tables. A bold first row is stronger evidence.
    header = all(s["style"][3] for s in first["segments"] if s["text"].strip())
    if len(rows) < (2 if header else 3):
        return None
    return {"type": "table", "rows": rows, "header": header}


def _heading_level(block, body_size):
    text = paragraph_text(block)
    if (block["tab_stops"] or block["line_count"] != 1 or len(text) > 120
            or starts_with_list_marker(text)):
        return 0
    ratio = block["size"] / body_size
    if ratio >= 1.5:
        return 1
    if ratio >= 1.2 and (block["centered"] or block["segments"][0]["style"][3]):
        return 2
    return 0


def structured_pages(pages):
    """Yield a page number and ordered blocks without merging across pages."""
    for page in pages:
        blocks = layout_page(page)
        sizes = [b["size"] for b in blocks if b["type"] == "paragraph"]
        body_size = median_low(sizes) if sizes else 16
        result = []
        index = 0
        while index < len(blocks):
            block = blocks[index]
            table = _table_at(blocks, index)
            if table:
                result.append(table)
                index += len(table["rows"])
                continue
            if block["type"] == "paragraph":
                text = paragraph_text(block)
                marker = BULLET.match(text)
                block = {
                    **block,
                    "heading": _heading_level(block, body_size),
                    "bullet": bool(marker),
                }
                if marker:
                    # The marker may span different fonts. Remove only the
                    # matched prefix and keep styling on the remaining text.
                    skip = marker.end()
                    segments = []
                    for segment in block["segments"]:
                        value = segment["text"][skip:]
                        skip = max(0, skip - len(segment["text"]))
                        if value:
                            segments.append({**segment, "text": value})
                    block["segments"] = segments
            result.append(block)
            index += 1
        yield page["pageNum"], result
