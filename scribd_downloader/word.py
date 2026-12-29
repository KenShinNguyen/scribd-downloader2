"""Build editable Word files from reconstructed pages."""

import os
import re
from io import BytesIO

from .config import DEFAULT_PAPER_HEIGHT_INCHES, DEFAULT_PAPER_WIDTH_INCHES
from .images import apply_picture_crop, crop_image_data, fetch_image_bytes
from .layout import BULLET_GLYPHS, layout_page, paragraph_text
from .output import publish_output, staged_output


PX_TO_EMU = 9525  # 1 CSS px = 1/96 inch = 9525 EMU
PARAGRAPH_OFFSET_INCLUDES_SPACE = 1


# Run properties that must come after w:spacing / w:w (OOXML CT_RPr order).
_RPR_AFTER_SPACING = (
    "w:kern", "w:position", "w:sz", "w:szCs", "w:highlight", "w:u", "w:effect",
    "w:bdr", "w:shd", "w:fitText", "w:vertAlign", "w:rtl", "w:cs", "w:em",
    "w:lang", "w:eastAsianLayout", "w:specVanish", "w:oMath",
)


def _set_run_property(run, tag, value, successors):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run_properties = run._r.get_or_add_rPr()
    element = run_properties.find(qn(tag))
    if element is None:
        element = OxmlElement(tag)
        run_properties.insert_element_before(element, *successors)
    element.set(qn("w:val"), str(value))


def set_character_spacing(run, spacing_px):
    """Word character spacing (Font > Advanced > Spacing), in 1/20 pt."""
    _set_run_property(
        run, "w:spacing", int(round(spacing_px * 0.75 * 20)), ("w:w",) + _RPR_AFTER_SPACING
    )


def set_character_scale(run, percent):
    """Word character scale (Font > Advanced > Scale), in percent."""
    _set_run_property(run, "w:w", int(percent), _RPR_AFTER_SPACING)


DOT_LEADER = re.compile(r"[ \t]*(?:\.[ ]?){4,}[ \t]*|[ \t]*…{2,}[ \t]*")


def float_picture_behind_text(picture, x_px, y_px, z_order, vertical_from="page"):
    """
    Turn an inline python-docx picture into a floating picture placed behind
    the text (Word "Behind Text" layout). x is measured from the page's left
    edge; y from the top of the page, or from the anchor paragraph when
    vertical_from="paragraph" so the picture moves with its text.
    """
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    inline = picture._inline
    extent = inline.extent
    doc_pr = inline.docPr
    anchor = parse_xml(
        f'<wp:anchor {nsdecls("wp", "a", "pic", "r")} distT="0" distB="0" distL="0" '
        f'distR="0" simplePos="0" relativeHeight="{z_order}" behindDoc="1" locked="0" '
        'layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        '<wp:positionH relativeFrom="page">'
        f"<wp:posOffset>{int(x_px * PX_TO_EMU)}</wp:posOffset></wp:positionH>"
        f'<wp:positionV relativeFrom="{vertical_from}">'
        f"<wp:posOffset>{int(y_px * PX_TO_EMU)}</wp:posOffset></wp:positionV>"
        f'<wp:extent cx="{extent.cx}" cy="{extent.cy}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        "<wp:wrapNone/>"
        f'<wp:docPr id="{doc_pr.id}" name="{doc_pr.name}"/>'
        "<wp:cNvGraphicFramePr/>"
        "</wp:anchor>"
    )
    anchor.append(inline.graphic)
    inline.getparent().replace(inline, anchor)
    return anchor


def footer_key(block):
    """Footer text with numbers ignored, so "Page 3" and "Page 4" match."""
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", paragraph_text(block))).strip().lower()


def find_repeating_footers(pages, page_blocks, zone=0.85):
    """
    Find page-footer lines: short text at the bottom of the page that repeats
    on many pages (running titles, copyright lines, page numbers).

    Returns:
        A set of footer_key() values.
    """
    if len(pages) < 3:
        return set()

    counts = {}
    for page, blocks in zip(pages, page_blocks):
        height = float(page.get("height") or 0)
        if height <= 0:
            continue
        seen = set()
        for block in reversed([b for b in blocks if not b.get("behind")]):
            if (
                block["type"] != "paragraph"
                or block["y"] < zone * height
                or block.get("line_count", 1) > 2
            ):
                break
            seen.add(footer_key(block))
        for key in seen:
            counts[key] = counts.get(key, 0) + 1

    minimum = max(2, int(0.2 * len(pages)))
    return {key for key, count in counts.items() if key and count >= minimum}


def write_docx_file(pages, filename, image_fetcher=fetch_image_bytes):
    """
    Write extracted pages as an editable Word document.

    Each Scribd page becomes one Word section with the same paper size and
    margins taken from where the text sits on that page. Text keeps Scribd's
    fonts, sizes, colours, bold/italic, letter spacing, indents and
    tab-aligned columns; character widths are scaled to the original so lines
    wrap in the same places; vertical gaps and line heights are copied from
    the original so pages do not overflow. Page footers go into the real Word
    footer. Figures become pictures; images that share space with text
    (boxes, shading, icons) float at their exact position.
    """
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import (
        WD_ALIGN_PARAGRAPH,
        WD_LINE_SPACING,
        WD_TAB_ALIGNMENT,
        WD_TAB_LEADER,
    )
    from docx.shared import Pt, RGBColor

    min_margin_px = 0.15 * 96
    document = Document()
    image_cache = {}
    failed = {"images": 0}
    z_order = 0

    def load_image(src):
        if src not in image_cache:
            try:
                image_cache[src] = image_fetcher(src)
            except Exception:  # network errors, bad URLs, ...
                image_cache[src] = None
        return image_cache[src]

    def clamp(value, low, high):
        return max(low, min(high, value))

    def px(value):
        return Pt(value * 0.75)

    def new_paragraph(container, reuse):
        """Use the empty paragraph a new header/footer starts with, once."""
        if reuse and container.paragraphs and not container.paragraphs[0].text:
            paragraph = container.paragraphs[0]
            if not paragraph.runs:
                return paragraph
        return container.add_paragraph()

    def add_image_paragraph(container, block, gap, area, reuse=False):
        """Inline picture in its own paragraph. Returns its height or None."""
        data = load_image(block["src"])
        if not data:
            failed["images"] += 1
            return None
        scale = min(1.0, area["content_width"] / block["w"])
        width, height = block["w"] * scale, block["h"] * scale
        paragraph = new_paragraph(container, reuse)
        paragraph_format = paragraph.paragraph_format
        paragraph_format.space_before = px(min(gap, area["page_height"]))
        paragraph_format.space_after = Pt(0)
        paragraph_format.line_spacing = 1.0
        indent = clamp(block["x"] - area["left"], 0.0, area["content_width"] * 0.8)
        if indent + width <= area["content_width"]:
            paragraph_format.left_indent = px(indent)
        data, crop = crop_image_data(data, block.get("crop"))
        try:
            picture = paragraph.add_run().add_picture(
                BytesIO(data), width=px(width), height=px(height)
            )
            apply_picture_crop(picture, crop)
        except Exception:  # unsupported image format
            failed["images"] += 1
            paragraph._element.getparent().remove(paragraph._element)
            return None
        return height

    def add_text_paragraph(container, block, gap, area, reuse=False):
        """One text paragraph. Returns (paragraph, height in px)."""
        size = block["size"]
        line_count = block.get("line_count", 1)
        line_height = size * 1.2
        if line_count > 1:
            pitch = (block["y_end"] - size - block["y"]) / (line_count - 1)
            if size <= pitch <= 3 * size:
                line_height = pitch
        line_height = max(line_height, size * 1.05)

        paragraph = new_paragraph(container, reuse)
        paragraph_format = paragraph.paragraph_format
        paragraph_format.space_before = px(min(gap, area["page_height"]))
        paragraph_format.space_after = Pt(0)
        paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        paragraph_format.line_spacing = px(line_height)

        left, content_width, right_edge = area["left"], area["content_width"], area["right_edge"]
        indent = clamp(block["x"] - left, 0.0, content_width * 0.8)
        if block["centered"]:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            wrap_indent = clamp(block.get("x_wrap", block["x"]) - left, 0.0, content_width * 0.8)
            if wrap_indent > 0.5:
                paragraph_format.left_indent = px(wrap_indent)
            if abs(indent - wrap_indent) > 0.5:
                # Negative = hanging indent (bullets), positive = first-line indent.
                paragraph_format.first_line_indent = px(indent - wrap_indent)
            if line_count > 1:
                # Wrap where the original wrapped (e.g. text inside a box),
                # with the same slack as the page's right margin.
                right_indent = left + content_width - (block["x_end"] + area["slack"])
                if right_indent > size:
                    paragraph_format.right_indent = px(right_indent)

        tab_stops = block.get("tab_stops") or []
        for index, tab_x in enumerate(tab_stops):
            if index == len(tab_stops) - 1 and block["x_end"] >= right_edge - 2 * size:
                # Right-aligned column, e.g. dates or "City, State".
                position = min(right_edge - left, content_width)
                paragraph_format.tab_stops.add_tab_stop(px(position), WD_TAB_ALIGNMENT.RIGHT)
            else:
                position = clamp(tab_x - left, 0.0, content_width)
                paragraph_format.tab_stops.add_tab_stop(px(position))

        # Table-of-contents lines: "Title ........ 23" -> a tab with a dot
        # leader, like a real Word TOC, so the dots never wrap.
        segments = [dict(segment) for segment in block["segments"]]
        full_text = "".join(segment["text"] for segment in segments)
        leader = DOT_LEADER.search(full_text)
        # Condense characters (never stretch) when Word's substitute font is
        # wider than Scribd's embedded font, so lines wrap where they did.
        width_ratio = block.get("width_ratio")
        character_scale = None
        if width_ratio and not tab_stops and not leader:
            scale = 100.0 * width_ratio
            if scale <= 97.0:
                character_scale = round(clamp(scale, 50.0, 100.0))
        if leader and full_text[leader.end():].strip() and full_text[: leader.start()].strip():
            for segment in segments:
                if DOT_LEADER.search(segment["text"]):
                    segment["text"] = DOT_LEADER.sub("\t", segment["text"], count=1)
                    segment["text"] = re.sub(r"\t\s*\t", "\t", segment["text"])
                    break
            position = min(right_edge - left, content_width)
            paragraph_format.tab_stops.add_tab_stop(
                px(position), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS
            )

        for segment in segments:
            font_name, font_size, color, bold, italic, spacing = segment["style"]
            is_bullet = segment["text"].strip() in BULLET_GLYPHS
            if is_bullet:
                # Scribd often draws bullets in a tiny symbol font.
                font_size = max(font_size, size * 0.8)
            run = paragraph.add_run(segment["text"])
            if font_name:
                run.font.name = font_name
            if font_size:
                run.font.size = Pt(max(1.0, min(400.0, font_size * 0.75)))
            if color:
                run.font.color.rgb = RGBColor.from_string(color)
            run.font.bold = bold or None
            run.font.italic = italic or None
            if spacing:
                set_character_spacing(run, spacing)
            if character_scale and not is_bullet and not spacing:
                set_character_scale(run, character_scale)

        return paragraph, line_count * line_height

    def write_blocks(container, blocks, top, area, reuse=False):
        """
        Write flowing blocks top to bottom.

        Returns a list of (paragraph, block y, space before) for anchoring
        floating images to the text next to them.
        """
        cursor = top  # where Word's next line starts, in page px
        written = []
        for block in blocks:
            gap = max(0.0, block["y"] - cursor)
            reuse_first = reuse and not written
            if block["type"] == "image":
                height = add_image_paragraph(container, block, gap, area, reuse_first)
                if height is None:
                    continue
                paragraph = container.paragraphs[0] if reuse_first else container.paragraphs[-1]
            else:
                paragraph, height = add_text_paragraph(container, block, gap, area, reuse_first)
            written.append((paragraph, block["y"], gap, block))
            cursor = max(cursor, block["y"]) + height
        return written

    page_blocks = [layout_page(page) for page in pages]
    footer_texts = find_repeating_footers(pages, page_blocks)

    for page_index, page in enumerate(pages):
        width_px = float(page.get("width") or 0) or DEFAULT_PAPER_WIDTH_INCHES * 96
        height_px = float(page.get("height") or 0) or DEFAULT_PAPER_HEIGHT_INCHES * 96
        blocks = page_blocks[page_index]
        flow = [block for block in blocks if not block.get("behind")]

        # Page footers (running titles, copyright lines, page numbers that
        # repeat at the bottom of many pages) go into the real Word footer,
        # so they can never be pushed onto an extra page.
        footer_blocks = []
        for block in reversed(flow):
            if block["type"] == "paragraph" and footer_key(block) in footer_texts:
                footer_blocks.insert(0, block)
            else:
                break
        body = flow[: len(flow) - len(footer_blocks)]

        left_edge = min((block["x"] for block in flow), default=48.0)
        right_edge = max(
            (
                block["x_end"] if block["type"] == "paragraph" else block["x"] + block["w"]
                for block in flow
            ),
            default=width_px - 48.0,
        )
        top_edge = min((block["y"] for block in body), default=48.0)

        # Margins follow the original text area. The right margin gets a
        # little slack because substitute fonts are rarely an exact match.
        slack = 0.02 * width_px
        left_margin = clamp(left_edge, min_margin_px, width_px * 0.4)
        right_margin = clamp(width_px - right_edge - slack, min_margin_px, width_px * 0.4)
        top_margin = clamp(top_edge, min_margin_px, height_px * 0.4)
        bottom_margin = min_margin_px
        if footer_blocks:
            bottom_margin = clamp(height_px - footer_blocks[0]["y"], min_margin_px, height_px * 0.4)
        content_width = max(96.0, width_px - left_margin - right_margin)
        area = {
            "left": left_margin,
            "content_width": content_width,
            "right_edge": right_edge,
            "page_height": height_px,
            "slack": slack,
        }

        section = (
            document.sections[0]
            if page_index == 0
            else document.add_section(WD_SECTION.NEW_PAGE)
        )
        section.page_width = px(width_px)
        section.page_height = px(height_px)
        section.left_margin = px(left_margin)
        section.right_margin = px(right_margin)
        section.top_margin = px(top_margin)
        section.bottom_margin = px(bottom_margin)
        section.header_distance = px(min_margin_px)

        footer = section.footer
        footer.is_linked_to_previous = False
        if footer_blocks:
            footer_top = footer_blocks[0]["y"]
            footer_bottom = max(
                block.get("y_end", block["y"] + block.get("h", 0)) for block in footer_blocks
            )
            section.footer_distance = px(clamp(height_px - footer_bottom - 4, 0.0, bottom_margin))
            write_blocks(footer, footer_blocks, footer_top, area, reuse=True)
        else:
            section.footer_distance = px(min_margin_px / 2)

        written = write_blocks(document, body, top_margin, area)
        if not written:
            written = [(document.add_paragraph(), top_margin, 0.0, None)]

        # Background and side images (boxes, rules, icons, diagrams) float at
        # their original spot. Each is anchored to the paragraph just above
        # it and positioned relative to that paragraph, so if Word sets the
        # text a little higher or lower, the picture moves with its text.
        for block in blocks:
            if not block.get("behind"):
                continue
            data = load_image(block["src"])
            if not data:
                failed["images"] += 1
                continue
            above = [entry for entry in written if entry[1] <= block["y"] + 2]
            paragraph, paragraph_y, space_before, anchor = above[-1] if above else written[0]
            # Word measures paragraph-relative offsets from the top of the
            # paragraph including its space before.
            offset = block["y"] - paragraph_y + space_before * PARAGRAPH_OFFSET_INCLUDES_SPACE
            if anchor is not None and anchor["type"] == "paragraph" and block["h"] <= 6:
                # A rule just under a line of text: substitute fonts are often
                # a little taller, so keep the rule clear of the descenders.
                below_text = block["y"] - anchor["y_end"]
                if 0 <= below_text <= 0.6 * anchor["size"]:
                    offset += 0.15 * anchor["size"]
            data, crop = crop_image_data(data, block.get("crop"))
            try:
                picture = paragraph.add_run().add_picture(
                    BytesIO(data), width=px(block["w"]), height=px(block["h"])
                )
                apply_picture_crop(picture, crop)
                z_order += 1
                float_picture_behind_text(
                    picture, block["x"], offset, z_order, vertical_from="paragraph"
                )
            except Exception:  # unsupported image format
                failed["images"] += 1

    with staged_output(filename) as staged:
        document.save(staged)
        filename = publish_output(staged, filename)

    if failed["images"]:
        print(f"  Warning: {failed['images']} image(s) could not be added to the DOCX.")

    return os.path.abspath(filename)
