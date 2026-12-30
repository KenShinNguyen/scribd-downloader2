"""OCR and HTML quality report regressions."""

import base64
from unittest.mock import Mock

from scribd_downloader import ocr
from scribd_downloader.quality_html import write_quality_html
from scribd_downloader.quality import markdown_quality
from scribd_downloader.markdown import render_markdown
from conftest import make_png


def test_ocr_tsv_creates_positioned_runs(monkeypatch):
    data = make_png(4, 2)
    source = "data:image/png;base64," + base64.b64encode(data).decode()
    page = {
        "pageNum": 1,
        "width": 400,
        "height": 200,
        "runs": [],
        "images": [{"src": source, "x": 0, "y": 0, "w": 400, "h": 200}],
    }
    monkeypatch.setattr(ocr.shutil, "which", lambda name: "/usr/bin/tesseract")
    result = Mock(returncode=0, stdout=(
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
        "left\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t1\t0\t2\t1\t95\tTiếng\n"
        "5\t1\t1\t1\t1\t2\t3\t0\t1\t1\t90\tViệt\n"
    ).encode(), stderr=b"")
    monkeypatch.setattr(ocr.subprocess, "run", lambda *args, **kwargs: result)
    output = ocr.ocr_page(page, "vie+eng")
    assert output["ocr"] is True
    assert output["ocr_language"] == "vie+eng"
    assert output["runs"][0]["text"] == "Tiếng Việt"
    assert output["runs"][0]["x"] == 100
    assert output["runs"][0]["w"] == 300


def test_ocr_keeps_existing_text_and_ignores_small_figures(monkeypatch):
    page = {"pageNum": 1, "width": 400, "height": 200,
            "runs": [{"text": "already"}], "images": []}
    runner = Mock()
    monkeypatch.setattr(ocr.subprocess, "run", runner)
    assert ocr.ocr_page(page) is page
    runner.assert_not_called()


def test_quality_report_is_self_contained_and_has_page_rows(tmp_path):
    quality = {
        "status": "review",
        "issues": ["page-order"],
        "pages": [{"page": 2, "word_overlap": 0.8, "issues": ["check-numbers"]}],
    }
    path = write_quality_html(quality, tmp_path / "report.html")
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert path.endswith("report.html")
    assert "check-numbers" in html
    assert "80.0%" in html
    assert "<script" not in html.lower()


def test_quality_uses_viewer_layout_when_pdf_text_is_empty(tmp_path):
    page = {"pageNum": 1, "width": 400, "height": 200,
            "runs": [{"text": "Tiếng Việt", "x": 10, "y": 10, "w": 100,
                      "size": 16, "font": "Arial", "color": "rgb(0, 0, 0)",
                      "bold": False, "italic": False}], "images": []}
    md = tmp_path / "one.md"
    md.write_text(render_markdown([page]), encoding="utf-8")
    pdf = tmp_path / "empty.pdf"
    pdf.write_bytes(b"not a real pdf")
    result = markdown_quality([page], md, pdf)
    assert result["reference"] == "viewer-layout"
    assert result["status"] == "review"
    assert "pdf-unreadable" in result["issues"]
