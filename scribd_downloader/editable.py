"""Word output with flowing paragraphs and native tables for editing."""

from io import BytesIO

from .images import apply_picture_crop, crop_image_data, fetch_image_bytes
from .output import publish_output, staged_output
from .structure import structured_pages


def write_editable_docx(pages, filename, image_fetcher=fetch_image_bytes):
    from docx import Document
    from docx.shared import Pt

    document = Document()
    section = document.sections[0]
    available = section.page_width - section.left_margin - section.right_margin
    failed_images = 0
    images = {}
    for index, (_, blocks) in enumerate(structured_pages(pages)):
        if index:
            document.add_page_break()
        for block in blocks:
            if block["type"] == "table":
                rows = block["rows"]
                table = document.add_table(rows=len(rows), cols=len(rows[0]))
                table.style = "Table Grid"
                for i, (row, values) in enumerate(zip(table.rows, rows)):
                    for cell, value in zip(row.cells, values):
                        run = cell.paragraphs[0].add_run(value)
                        if i == 0 and block["header"]:
                            run.bold = True
            elif block["type"] == "image":
                src = block["src"]
                try:
                    if src not in images:
                        images[src] = image_fetcher(src)
                    data, crop = crop_image_data(images[src], block.get("crop"))
                    width = min(available, Pt(block["w"] * 0.75))
                    picture = document.add_picture(BytesIO(data), width=width)
                    apply_picture_crop(picture, crop)
                except Exception:
                    failed_images += 1
            else:
                style = "Normal"
                if block["heading"]:
                    style = f"Heading {block['heading']}"
                elif block["bullet"]:
                    style = "List Bullet"
                paragraph = document.add_paragraph(style=style)
                for segment in block["segments"]:
                    run = paragraph.add_run(segment["text"])
                    run.bold = segment["style"][3] or None
                    run.italic = segment["style"][4] or None

    with staged_output(filename) as staged:
        document.save(staged)
        path = publish_output(staged, filename)
    if failed_images:
        print(f"  Warning: {failed_images} image(s) could not be added to the DOCX.")
    return path
