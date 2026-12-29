"""Reconstruct lines, paragraphs and images from page geometry."""

import re
import unicodedata
from urllib.parse import urlparse


def css_color_to_hex(color):
    """Convert 'rgb(1, 2, 3)' / 'rgba(...)' / '#abc' to 'RRGGBB' (or None)."""
    color = (color or "").strip().lower()
    match = re.match(r"rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)", color)
    if match:
        return "".join(f"{min(255, int(part)):02X}" for part in match.groups())

    match = re.match(r"#([0-9a-f]{3}|[0-9a-f]{6})$", color)
    if match:
        value = match.group(1)
        if len(value) == 3:
            value = "".join(char * 2 for char in value)
        return value.upper()

    return None


NO_SPACE_BEFORE = set(".,;:!?)]}%’”'")
NO_SPACE_AFTER = set("([{‘“$")
LIST_MARKER = re.compile(
    r"^\s*(?:[•●▪■‣⁃◦·\-–—*]"
    r"|\(?(?:\d{1,3}|[a-zA-Z]|[ivxlcdm]{1,6})[.)])\s"
)


def starts_with_list_marker(text):
    """True for lines like '• item', '- item', '1. item', 'a) item', '(iv) item'."""
    return bool(LIST_MARKER.match(text or ""))


def _run_style(run):
    """(font, size px, colour hex, bold, italic, letter spacing px)."""
    size = float(run.get("size") or 0)
    spacing = float(run.get("spacing") or 0)
    # Scribd adds tiny letter-spacing tweaks for kerning, and spacing on
    # one-glyph spans when it positions characters one by one. Only keep
    # real letter-spaced text (e.g. spaced-out headings).
    if abs(spacing) < 0.04 * size or len((run.get("text") or "").strip()) < 4:
        spacing = 0.0
    return (
        run.get("font") or "",
        round(size, 1),
        css_color_to_hex(run.get("color")),
        bool(run.get("bold")),
        bool(run.get("italic")),
        round(spacing, 1),
    )


def build_lines(runs):
    """
    Group positioned text runs into visual lines, left to right.

    Returns a list of lines: {"x", "x_end", "y", "size", "segments"} where
    segments are consecutive same-style pieces of text.
    """
    cleaned = []
    for run in runs or []:
        text = (run.get("text") or "").replace(" ", " ")
        if not text:
            continue
        stripped = text.strip()
        if len(stripped) == 1 and "" <= stripped <= "":
            # Embedded symbol fonts map bullets (and other dingbats) to the
            # Unicode Private Use Area, which no normal font can show.
            text = text.replace(stripped, "•")
        size = float(run.get("size") or 0) or 1.0
        cleaned.append({**run, "text": text, "size": size})

    cleaned.sort(key=lambda run: (run["y"], run["x"]))

    grouped = []
    for run in cleaned:
        if grouped:
            anchor = grouped[-1]["anchor"]
            # Compare with the previous visible run so small glyphs such as
            # bullets (smaller font, lower top) stay on their text's line.
            tolerance = max(1.5, 0.45 * max(run["size"], anchor["size"]))
            if abs(run["y"] - anchor["y"]) <= tolerance:
                grouped[-1]["runs"].append(run)
                if run["text"].strip():
                    grouped[-1]["anchor"] = run
                continue
        grouped.append({"y": run["y"], "anchor": run, "runs": [run]})

    lines = []
    for group in grouped:
        line_runs = sorted(group["runs"], key=lambda run: run["x"])
        segments = []
        previous = None
        previous_visible = None
        tab_stops = []

        for run in line_runs:
            text = run["text"]
            # A Vietnamese tone mark may be positioned in a separate span.
            # Compose it with the preceding base letter before spacing or styling.
            if segments and unicodedata.combining(text[0]):
                end = 0
                while end < len(text) and unicodedata.combining(text[end]):
                    end += 1
                segments[-1]["text"] += text[:end]
                text = text[end:]
                if not text:
                    continue
            if previous is not None and segments:
                gap = run["x"] - (previous["x"] + float(previous.get("w") or 0))
                size = min(run["size"], previous["size"])
                column_gap = 0.0
                column_size = size
                if previous_visible is not None:
                    column_gap = run["x"] - (
                        previous_visible["x"] + estimated_width(previous_visible)
                    )
                    # Use the larger font: a tiny bullet glyph must not turn
                    # its normal indent into a "column".
                    column_size = max(run["size"], previous_visible["size"])
                before = segments[-1]["text"]
                if column_gap > 2.5 * column_size and text.strip():
                    # Column / tab-stop gap, e.g. "Company      City, State".
                    for segment in reversed(segments):
                        segment["text"] = segment["text"].rstrip()
                        if segment["text"]:
                            break
                    text = "\t" + text.lstrip()
                    tab_stops.append(run["x"])
                elif before and (
                    gap > 0.2 * size
                    and not text.startswith(" ")
                    and not before.endswith(" ")
                    and text[0] not in NO_SPACE_BEFORE
                    and before[-1] not in NO_SPACE_AFTER
                ):
                    text = " " + text

            style = _run_style(run)
            if segments and segments[-1]["style"] == style:
                segments[-1]["text"] += text
            else:
                segments.append({"text": text, "style": style})
            previous = run
            if run["text"].strip():
                previous_visible = run

        for segment in segments:
            segment["text"] = unicodedata.normalize("NFC", segment["text"])
        if segments:
            segments[0]["text"] = segments[0]["text"].lstrip()
            segments[-1]["text"] = segments[-1]["text"].rstrip()
        segments = [segment for segment in segments if segment["text"]]
        if not segments or not "".join(s["text"] for s in segments).strip():
            continue

        visible = [run for run in line_runs if run["text"].strip()] or line_runs
        width_original, width_word = line_widths(visible, segments, bool(tab_stops))
        lines.append(
            {
                "x": min(run["x"] for run in visible),
                "x_end": max(run["x"] + estimated_width(run) for run in visible),
                "y": min(run["y"] for run in visible),
                "size": max(run["size"] for run in visible),
                "tabular": bool(tab_stops),
                "tab_stops": tab_stops,
                "segments": segments,
                "width_original": width_original,
                "width_word": width_word,
            }
        )

    return lines


def line_widths(visible_runs, segments, tabular):
    """
    (original width, width in Word's substitute font) of one line, in px.

    The original width is measured from the first to the last glyph in the
    browser. The Word width adds the substitute font's glyph widths and the
    width of every space between runs. Returns (0, 0) when unknown.
    """
    if tabular or not visible_runs:
        return 0.0, 0.0
    if not all(float(run.get("vw") or 0) > 0 and float(run.get("fw") or 0) > 0 for run in visible_runs):
        return 0.0, 0.0

    left = min(float(run.get("vx") or run["x"]) for run in visible_runs)
    right = max(float(run.get("vx") or run["x"]) + float(run["vw"]) for run in visible_runs)
    glyphs = sum(float(run["fw"]) for run in visible_runs)
    inner_spaces = sum(
        run["text"].replace(" ", " ").strip().count(" ") for run in visible_runs
    )
    line_text = "".join(segment["text"] for segment in segments)
    boundary_spaces = max(0, line_text.count(" ") - inner_spaces)
    space_width = sum(float(run.get("sw") or 0) for run in visible_runs) / len(visible_runs)
    return max(0.0, right - left), glyphs + boundary_spaces * space_width


def estimated_width(run):
    """
    Width of a text run in px.

    Browsers report inflated rects for Scribd's heavily scaled spans, so cap
    the measured width with a generous per-character estimate.
    """
    text = run.get("text") or ""
    estimate = len(text.rstrip()) * 0.6 * float(run.get("size") or 0)
    measured = float(run.get("w") or 0)
    if measured <= 0:
        return estimate
    return min(measured, estimate) if estimate > 0 else measured


def build_paragraphs(lines, page_width=0):
    """
    Merge consecutive lines into paragraphs using spacing, size and indent.

    Returns a list of {"x", "y", "size", "centered", "segments"}.
    """
    paragraphs = []
    right_edge = max((line["x_end"] for line in lines), default=0)

    def line_text(line):
        return "".join(segment["text"] for segment in line["segments"])

    for line in lines:
        current = paragraphs[-1] if paragraphs else None
        if current is not None:
            first = current["lines"][0]
            previous = current["lines"][-1]
            size = max(line["size"], previous["size"])
            gap = line["y"] - previous["y"]
            same_size = abs(line["size"] - previous["size"]) <= 0.15 * size
            close = 0 < gap <= 1.8 * size
            is_list_item = current["list"]
            if is_list_item:
                # Wrapped lines of a list item hang under its text.
                aligned = first["x"] - size <= line["x"] <= first["x"] + 5 * size
            else:
                aligned = abs(line["x"] - previous["x"]) <= 1.5 * size
                # First line of a paragraph is often indented; the next
                # line starts further left.
                if len(current["lines"]) == 1 and first["x"] - 5 * size < line["x"] < first["x"]:
                    aligned = True
            # A line that stops well before the right edge ends its paragraph.
            left = min(entry["x"] for entry in current["lines"])
            previous_short = (
                right_edge > left
                and previous["x_end"] - left < 0.75 * (right_edge - left)
            )
            new_item = starts_with_list_marker(line_text(line))
            # "Heading: text" items: a bold lead-in after a finished sentence.
            lead_in = (
                line["segments"][0]["style"][3]
                and not previous["segments"][-1]["style"][3]
                and line_text(previous).rstrip()[-1:] in {".", "!", "?", ":"}
            )
            new_item = new_item or lead_in or line.get("tabular") or previous.get("tabular")
            if same_size and close and aligned and not previous_short and not new_item:
                current["lines"].append(line)
                continue

        paragraphs.append(
            {"lines": [line], "list": starts_with_list_marker(line_text(line))}
        )

    result = []
    for paragraph in paragraphs:
        paragraph_lines = paragraph["lines"]
        segments = []
        for index, line in enumerate(paragraph_lines):
            line_segments = [dict(segment) for segment in line["segments"]]
            if index > 0 and segments:
                joiner = "" if segments[-1]["text"].endswith("-") else " "
                if line_segments[0]["style"] == segments[-1]["style"]:
                    segments[-1]["text"] += joiner + line_segments.pop(0)["text"]
                else:
                    segments[-1]["text"] += joiner
            segments.extend(line_segments)

        tab_stops = [x for line in paragraph_lines for x in line.get("tab_stops", [])]
        centered = False
        if page_width > 0 and not tab_stops:
            size = max(line["size"] for line in paragraph_lines)
            centered = all(
                abs((line["x"] + line["x_end"]) / 2 - page_width / 2)
                <= 0.04 * page_width
                and line["x"] > 0.12 * page_width
                for line in paragraph_lines
            )
            if len(paragraph_lines) == 1:
                # A full-width line is body text, not a centred heading.
                line = paragraph_lines[0]
                centered = centered and line["x_end"] - line["x"] < 0.7 * page_width
            else:
                # Wrapped centred text has ragged left edges; justified or
                # left-aligned text shares one left edge.
                lefts = [line["x"] for line in paragraph_lines]
                centers = [(line["x"] + line["x_end"]) / 2 for line in paragraph_lines]
                centered = (
                    centered
                    and max(lefts) - min(lefts) > 0.5 * size
                    and max(centers) - min(centers) <= 0.03 * page_width
                )
            first_text = "".join(s["text"] for s in paragraph_lines[0]["segments"])
            centered = centered and not starts_with_list_marker(first_text)

        result.append(
            {
                "x": paragraph_lines[0]["x"],
                # Left edge of wrapped lines (for hanging / first-line indents).
                "x_wrap": (
                    min(line["x"] for line in paragraph_lines[1:])
                    if len(paragraph_lines) > 1
                    else paragraph_lines[0]["x"]
                ),
                "x_end": max(line["x_end"] for line in paragraph_lines),
                "y": paragraph_lines[0]["y"],
                "y_end": paragraph_lines[-1]["y"] + paragraph_lines[-1]["size"],
                "size": max(line["size"] for line in paragraph_lines),
                "line_count": len(paragraph_lines),
                # Original text width / width in Word's substitute font; the
                # DOCX condenses characters by this ratio to wrap like the original.
                "width_ratio": (
                    sum(line.get("width_original", 0) for line in paragraph_lines)
                    / sum(line.get("width_word", 0) for line in paragraph_lines)
                    if sum(line.get("width_word", 0) for line in paragraph_lines) > 0
                    else None
                ),
                "centered": centered,
                "tab_stops": tab_stops,
                "segments": segments,
            }
        )

    return result


def attach_image_bullets(paragraphs, images):
    """
    Turn tiny marker images into "•" bullets on the paragraphs they mark.

    Scribd often draws list bullets as small images cut from a sprite: one
    dot, or a narrow vertical strip holding the dots of several items. A
    narrow image just left of a paragraph's first line becomes a bullet.

    Returns:
        The images that were not used as bullets.
    """
    sizes = sorted(paragraph["size"] for paragraph in paragraphs)
    if not sizes:
        return list(images)
    body_size = sizes[len(sizes) // 2]

    remaining = []
    for image in images:
        if not (0 < image["w"] <= 1.5 * body_size):
            remaining.append(image)
            continue

        marked = [
            paragraph
            for paragraph in paragraphs
            if 0 <= paragraph["x"] - (image["x"] + image["w"]) <= 4 * paragraph["size"]
            and image["y"] - 0.8 * paragraph["size"]
            <= paragraph["y"]
            <= image["y"] + image["h"]
            and not starts_with_list_marker(paragraph_text(paragraph))
        ]
        if not marked:
            remaining.append(image)
            continue

        for paragraph in marked:
            first_style = paragraph["segments"][0]["style"]
            bullet_style = (first_style[0], first_style[1], first_style[2], False, False, 0.0)
            paragraph["segments"].insert(0, {"text": "• ", "style": bullet_style})
            if paragraph.get("line_count", 1) == 1:
                paragraph["x_wrap"] = paragraph["x"]
            paragraph["x"] = image["x"]
            paragraph["list"] = True

    return remaining


def is_opaque_image(src):
    """JPEG images have no transparency, so they fully hide what is below."""
    src = (src or "").lower()
    if src.startswith("data:"):
        return src.startswith("data:image/jpeg") or src.startswith("data:image/jpg")
    return urlparse(src).path.endswith((".jpg", ".jpeg"))


def remove_covered_runs(runs, images, page_width=0, page_height=0):
    """
    Drop text that the browser does not show because an image covers it.

    Scribd stacks layers (text z=2, images z=3, text z=4, ...). Edited PDFs
    often keep the old text in a lower layer under an opaque white patch,
    with the new text in a higher layer, which would otherwise come out
    twice ("City, State (or Remote) City, State"). Full-page scans are
    left alone so their OCR text layer is kept.
    """
    page_area = float(page_width or 0) * float(page_height or 0)
    covers = [
        image
        for image in images or []
        if image.get("z") is not None
        and (page_area <= 0 or image["w"] * image["h"] < 0.4 * page_area)
    ]
    runs = list(runs or [])
    if not covers:
        return runs

    def overlapped_by_higher_text(run, size):
        """Newer text drawn in a higher layer over the same spot."""
        start, end = run["x"], run["x"] + estimated_width(run)
        for other in runs:
            if (
                other is not run
                and (other.get("z") or 0) > run["z"]
                and (other.get("text") or "").strip()
                and abs(other["y"] - run["y"]) <= 0.5 * size
                and min(end, other["x"] + estimated_width(other)) - max(start, other["x"])
                > 0.3 * (end - start)
            ):
                return True
        return False

    visible = []
    for run in runs:
        z = run.get("z")
        if z is not None and run.get("text", "").strip():
            size = float(run.get("size") or 0)
            center_x = run["x"] + estimated_width(run) / 2
            center_y = run["y"] + 0.4 * size
            covering = [
                image
                for image in covers
                if image["z"] > z
                and image["x"] <= center_x <= image["x"] + image["w"]
                and image["y"] <= center_y <= image["y"] + image["h"]
            ]
            # JPEGs are opaque, so covered text is invisible. PNG/GIF may be
            # transparent, so only drop text that newer text replaces.
            if any(is_opaque_image(image.get("src")) for image in covering) or (
                covering and overlapped_by_higher_text(run, size)
            ):
                continue
        visible.append(run)
    return visible


def convert_line_images_to_text(runs, images, page_width=0):
    """
    Turn thin line images that sit on a text line into "____" text.

    Fill-in blanks ("coursework in ______.") are often drawn as a 1px
    image between two words. Long rules with no text beside them (section
    dividers) stay images.
    """
    runs = list(runs or [])
    remaining = []
    text_runs = [run for run in runs if (run.get("text") or "").strip()]

    for image in images or []:
        is_line = 0 < image["h"] <= 3 and image["w"] >= 3 * image["h"]
        if not is_line or (page_width and image["w"] > 0.4 * page_width):
            remaining.append(image)
            continue

        line_runs = [
            run
            for run in text_runs
            if run["y"] <= image["y"] <= run["y"] + 1.4 * float(run.get("size") or 0)
        ]
        neighbours = [
            run
            for run in line_runs
            if abs(run["x"] + estimated_width(run) - image["x"]) <= 3 * run["size"]
            or abs(run["x"] - (image["x"] + image["w"])) <= 3 * run["size"]
        ]
        if not neighbours:
            remaining.append(image)
            continue

        model = min(neighbours, key=lambda run: abs(run["x"] - image["x"]))
        size = float(model.get("size") or 0) or 1.0
        count = max(2, int(round(image["w"] / (0.5 * size))))
        runs.append(
            {
                **model,
                "text": "_" * count,
                "x": image["x"],
                "w": image["w"],
                "bold": False,
                "italic": False,
            }
        )

    return runs, remaining


def layout_page(page):
    """Turn one extracted page into ordered blocks (paragraphs and images)."""
    width = float(page.get("width") or 0)
    height = float(page.get("height") or 0)
    images = page.get("images") or []
    runs = remove_covered_runs(page.get("runs"), images, width, height)
    runs, images = convert_line_images_to_text(runs, images, width)
    paragraphs = build_paragraphs(build_lines(runs), width)
    images = attach_image_bullets(paragraphs, images)
    blocks = [{"type": "paragraph", **paragraph} for paragraph in paragraphs]
    for image in images:
        # Images that share vertical space with text - boxes and shading the
        # text is drawn on, or icons and figures beside it - must float at
        # their exact position instead of pushing the text down.
        behind = any(
            min(image["y"] + image["h"], paragraph["y_end"]) - max(image["y"], paragraph["y"]) > 1
            for paragraph in paragraphs
        )
        # Images side by side (diagrams, galleries) cannot be stacked inline.
        behind = behind or any(
            other is not image
            and min(image["y"] + image["h"], other["y"] + other["h"]) - max(image["y"], other["y"]) > 1
            for other in images
        )
        # Thin rules and dividers: as inline pictures Word would give each a
        # full text line of height, adding drift on every page.
        behind = behind or image["h"] <= 6
        blocks.append({"type": "image", **image, "behind": behind})
    blocks.sort(key=lambda block: (round(block["y"], 1), block["x"]))
    return blocks


def paragraph_text(paragraph):
    return "".join(segment["text"] for segment in paragraph["segments"])


BULLET_GLYPHS = {"•", "●", "▪", "■", "◦", "·", "‣", "⁃"}
