"""Offline regression cases for Vietnamese text and structured exports."""

import argparse
import json
import unicodedata
from unittest.mock import Mock

import pytest
from docx import Document

from conftest import make_png, run
from scribd_downloader import cli, pipeline
from scribd_downloader.editable import write_editable_docx
from scribd_downloader.markdown import render_markdown
from scribd_downloader.text import render_text
from scribd_downloader.word import write_docx_file


def page(runs, n=1):
    return {"pageNum": n, "width": 800, "height": 1000, "runs": runs, "images": []}


def report():
    runs = [
        run("KẾ TOÁN", 330, 30, size=32, bold=True),
        run("•", 52, 90, size=10),
        run("Tổng hợp", 74, 90, italic=True),
    ]
    for i, (label, value) in enumerate([("Mục", "Số tiền"), ("A | B", "25"), ("Phí", "12")]):
        y = 180 + i * 24
        runs.extend([run(label, 50, y, bold=i == 0), run(value, 350 + i, y, bold=i == 0)])
    return page(runs)


def test_cli_alias_and_unknown_format():
    assert cli.parse_formats("MD,markdown,docx") == ("md", "docx")
    with pytest.raises(argparse.ArgumentTypeError):
        cli.parse_formats("all,unknown")


def test_markdown_structure_and_empty_page():
    result = render_markdown([report(), page([], 2)])
    assert result.startswith("<!-- Page 1 -->\n\n# KẾ TOÁN")
    assert "- *Tổng hợp*" in result
    assert "| Mục | Số tiền |\n| --- | --- |" in result
    assert r"| A \| B | 25 |" in result
    assert result.endswith("<!-- Page 2 -->\n")


def test_markdown_does_not_embed_html_or_external_images():
    fixture = page([run("<script> **literal** ![x](fake)", 30, 20)])
    fixture["images"] = [{"src": "https://example.test/secret", "x": 30, "y": 100, "w": 200, "h": 100}]
    result = render_markdown([fixture])
    assert r"&lt;script&gt; \*\*literal\*\* !\[x\]" in result
    assert "Image on page 1" in result
    assert "secret" not in result


def test_native_table_styles_and_layout_mode(tmp_path):
    data = [report()]
    doc = Document(write_editable_docx(data, tmp_path / "edit.docx"))
    assert [p.style.name for p in doc.paragraphs] == ["Heading 1", "List Bullet"]
    assert doc.paragraphs[1].text == "Tổng hợp"
    assert doc.paragraphs[1].runs[0].italic
    assert len(doc.tables) == 1
    rows = doc.tables[0].rows
    assert [[cell.text for cell in row.cells] for row in rows] == [
        ["Mục", "Số tiền"], ["A | B", "25"], ["Phí", "12"],
    ]
    assert rows[0].cells[0].paragraphs[0].runs[0].bold
    original = Document(write_docx_file(data, tmp_path / "layout.docx"))
    assert not original.tables
    assert any(p.text == "Phí\t12" for p in original.paragraphs)


def test_headerless_table_keeps_every_row():
    fixture = report()
    for item in fixture["runs"]:
        item["bold"] = False
    result = render_markdown([fixture])
    assert "|  |  |\n| --- | --- |\n| Mục | Số tiền |" in result


@pytest.mark.parametrize("rows", [
    [(10, 400), (32, 400)],
    [(10, 400), (32, 440), (54, 400)],
    [(10, 400), (32, 400), (200, 400)],
])
def test_ambiguous_columns_stay_text(rows):
    runs = []
    for y, x in rows:
        runs.extend([run("Entry", 50, y), run("2019", x, y)])
    result = render_markdown([page(runs)])
    assert "--- |" not in result
    assert result.count("Entry") == len(rows)


def test_vietnamese_combining_marks_across_font_runs(tmp_path):
    text = "Tiếng Việt"
    decomposed = unicodedata.normalize("NFD", text)
    data = [page([run(decomposed, 40, 40), run("a", 40, 140),
                  run("\u0306\u0301", 51, 140, bold=True)])]
    assert render_text(data) == f"===== Page 1 =====\n\n{text}\n\nắ\n"
    assert render_markdown(data).endswith(f"{text}\n\nắ\n")
    for writer in [write_docx_file, write_editable_docx]:
        doc = Document(writer(data, tmp_path / "test.docx"))
        assert [p.text for p in doc.paragraphs] == [text, "ắ"]
    assert data[0]["runs"][0]["text"] == decomposed


def test_editable_word_image_fallback(tmp_path, capsys):
    fixture = page([run("Text", 40, 40)])
    fixture["images"] = [
        {"src": src, "x": 30, "y": y, "w": 200, "h": 100}
        for src, y in [("good", 100), ("bad", 400)]
    ]
    path = write_editable_docx([fixture], tmp_path / "img.docx",
                               lambda src: make_png() if src == "good" else b"bad")
    assert len(Document(path).inline_shapes) == 1
    assert "1 image(s)" in capsys.readouterr().out


def test_cli_markdown_only_and_private_metadata(tmp_path, monkeypatch):
    driver = Mock()
    driver.execute_script.return_value = 1
    monkeypatch.setattr(pipeline.webdriver, "Chrome", lambda **kwargs: driver)
    monkeypatch.setattr(pipeline, "wait_for_document_ready", lambda *args: 1)
    monkeypatch.setattr(pipeline, "prepare_document_for_print", lambda *args: None)
    monkeypatch.setattr(pipeline, "extract_page_content", lambda *args: [report()])

    def read_pages(driver, filename, **kwargs):
        assert not kwargs["write_pdf"]
        kwargs["on_batch_loaded"]([1])

    monkeypatch.setattr(pipeline, "save_pdf_pages_individually", read_pages)
    url = "scribd.com/document/123/Report?secret_password=should-not-leak"
    args = [url, "--format", "markdown", "-o", str(tmp_path)]
    cli.main(args)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Report.md"]
    cli.main([*args, "--metadata"])
    manifest = (tmp_path / "Report.json").read_text(encoding="utf-8")
    assert "should-not-leak" not in manifest and "secret_password" not in manifest
    assert str(tmp_path) not in manifest
    info = json.loads(manifest)
    assert info["pages"] == 1 and info["document_id"] == "123"
    md = tmp_path / "Report (1).md"
    assert info["files"] == {"md": {"name": md.name, "bytes": md.stat().st_size}}
    assert "KẾ TOÁN" in md.read_text(encoding="utf-8")
    assert driver.quit.call_count == 2


def test_failed_pdf_print_restores_screen_media(tmp_path):
    from scribd_downloader.pdf import export_single_page

    driver = Mock()
    driver.execute_script.return_value = {"width": 600, "height": 850}
    driver.execute_cdp_cmd.side_effect = [{}, RuntimeError("printer stopped"), {}]
    with pytest.raises(RuntimeError, match="printer stopped"):
        export_single_page(driver, 0, 1, tmp_path)
    driver.execute_cdp_cmd.assert_called_with("Emulation.setEmulatedMedia", {"media": ""})


def test_linked_outline_repeated_titles_and_page_numbers(tmp_path):
    from scribd_downloader.markdown import write_markdown_file
    from scribd_downloader.quality import markdown_quality

    pages = [report(), dict(report(), pageNum=2)]
    path = write_markdown_file(pages, tmp_path / "book.md", toc=True)
    md = (tmp_path / "book.md").read_text(encoding="utf-8")
    assert md.startswith("<!-- odl:toc -->")
    assert md.count("<!-- /odl:toc -->") == 1
    for i in [1, 2]:
        assert md.count(f"- [KẾ TOÁN](#odl-section-{i})") == 1
        assert f'<a id="odl-section-{i}"></a>\n\n# KẾ TOÁN' in md
    quality = markdown_quality(pages, path)
    assert quality["status"] == "ok"
    assert all(p["word_overlap"] == 1 for p in quality["pages"])


def test_quality_flags_missing_negation_and_reordered_numbers(tmp_path):
    from scribd_downloader.quality import markdown_quality

    fixture = page([run("Không giảm từ 10,5% xuống 8%", 40, 40)])
    path = tmp_path / "book.md"
    path.write_text("<!-- Page 1 -->\n\nGiảm từ 8% xuống 10,5%", encoding="utf-8")
    quality = markdown_quality([fixture], path)
    assert quality["status"] == "review"
    issues = quality["pages"][0]["issues"]
    assert {"check-negation", "check-numbers", "low-word-overlap"} <= set(issues)
    assert "Không" not in json.dumps(quality, ensure_ascii=False)


def test_empty_text_is_flagged_and_outline_is_omitted(tmp_path):
    from scribd_downloader.markdown import write_markdown_file
    from scribd_downloader.quality import markdown_quality

    fixture = page([])
    path = write_markdown_file([fixture], tmp_path / "scan.md", toc=True)
    assert render_markdown([fixture], toc=True) == "<!-- Page 1 -->\n"
    result = markdown_quality([fixture], path)
    assert result["status"] == "review"
    assert "empty-text" in result["pages"][0]["issues"]
    assert result["pages"][0]["word_overlap"] is None
