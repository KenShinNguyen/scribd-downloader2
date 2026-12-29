"""Text-first Markdown with source page markers and no external image requests."""

import html
import re

from .layout import paragraph_text
from .output import write_utf8
from .structure import structured_pages


def _escape(text):
    # Keep source markup, links and pipe characters literal.
    text = html.escape(text, quote=False)
    text = re.sub(r"([\\`*_{}\[\]|~])", r"\\\1", text)
    return re.sub(r"^([#+=-])", r"\\\1", text)


def _table(block):
    rows = block["rows"]
    # Markdown requires a header. Use empty headings when none was detected
    # so the first data row is never silently promoted to column names.
    heading = rows[0] if block["header"] else [""] * len(rows[0])
    data = rows[1:] if block["header"] else rows

    def row(values):
        return "| " + " | ".join(_escape(value) for value in values) + " |"

    separator = "| " + " | ".join(["---"] * len(heading)) + " |"
    return "\n".join([row(heading), separator, *(row(values) for values in data)])


def _inline(block):
    pieces = []
    for segment in block["segments"]:
        text = segment["text"].replace("\t", "    ")
        bold, italic = segment["style"][3:5]
        marker = "*" * (2 * bold + italic)
        if marker and text.strip():
            start = len(text) - len(text.lstrip())
            end = len(text.rstrip())
            pieces.append(text[:start] + marker + _escape(text[start:end]) + marker + text[end:])
        else:
            pieces.append(_escape(text))
    return "".join(pieces)


def render_markdown(pages, *, toc=False):
    # Use the outline markers recognized by the Books Markdown checker
    # in KenShinNguyen/opendataloader-pdf. IDs remain unique for repeated titles.
    outline = []
    parts = []
    parent = False
    for number, blocks in structured_pages(pages):
        parts.append(f"<!-- Page {number} -->")
        for block in blocks:
            if block["type"] == "table":
                parts.append(_table(block))
            elif block["type"] == "image":
                if not block.get("behind"):
                    parts.append(f"*[Image on page {number}]*")
            else:
                if block["bullet"]:
                    parts.append("- " + _inline(block))
                elif block["heading"]:
                    title = _escape(paragraph_text(block))
                    if toc:
                        key = f"odl-section-{len(outline) + 1}"
                        indent = "    " if parent and block["heading"] == 2 else ""
                        outline.append(f"{indent}- [{title}](#{key})")
                        parent = parent or block["heading"] == 1
                        parts.append(f'<a id="{key}"></a>')
                    parts.append("#" * block["heading"] + " " + title)
                else:
                    parts.append(_inline(block))
    if outline:
        parts[:0] = ["<!-- odl:toc -->", "**Contents**", "\n".join(outline), "<!-- /odl:toc -->"]
    return "\n\n".join(parts).rstrip() + "\n"


def write_markdown_file(pages, filename, *, toc=False):
    return write_utf8(render_markdown(pages, toc=toc), filename)
