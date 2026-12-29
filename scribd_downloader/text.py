"""Render reconstructed pages as UTF-8 text."""

from .layout import layout_page, paragraph_text
from .output import write_utf8


def render_text(pages):
    """Render extracted pages as plain text with page markers."""
    parts = []
    for page in pages:
        paragraphs = [
            paragraph_text(block)
            for block in layout_page(page)
            if block["type"] == "paragraph"
        ]
        parts.append(f"===== Page {page.get('pageNum')} =====")
        parts.append("\n\n".join(paragraphs))
    return "\n\n".join(parts).rstrip() + "\n"


def write_text_file(pages, filename):
    """Write extracted pages as UTF-8 plain text."""
    return write_utf8(render_text(pages), filename)
