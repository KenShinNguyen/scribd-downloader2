"""Exercise two print batches with a local viewer and the installed Chrome driver."""

import json
import shutil
import unicodedata
from urllib.parse import quote

import pytest
from docx import Document
from pypdf import PdfReader
from selenium import webdriver
from selenium.webdriver.chrome.service import Service

from scribd_downloader import cli, pipeline


def viewer():
    pages = []
    for number in range(1, 4):
        cells = []
        for row, values in enumerate([("Khoản mục", "Số tiền"), ("Tiền mặt", "100"), ("Tiền gửi", "200")]):
            for x, value in zip((40, 350), values):
                style = "bold" if row == 0 else "normal"
                cells.append(
                    f'<span style="position:absolute;left:{x}px;top:{180 + row * 25}px;'
                    f'font-weight:{style}">{value}</span>'
                )
        heading = unicodedata.normalize("NFD", f"Tài liệu mẫu trang {number}")
        pages.append(
            f'<div id="outer_page_{number}" class="outer_page" '
            'style="position:relative;width:600px;height:850px">'
            '<div class="text_layer" style="font-family:Arial">'
            f'<span style="font-size:30px;font-weight:bold">{heading}</span>'
            + "".join(cells) + "</div></div>"
        )
    return '<!doctype html><meta charset="utf-8">' + "".join(pages) + """
        <script>
          window.docManager = {pages: {}};
          for (let i = 1; i <= 3; i++) {
            window.docManager.pages[i] = {
              innerPageElem: document.getElementById('outer_page_' + i),
              display() {}, turnOnImages() {}, remove() {}
            };
          }
        </script>
    """


@pytest.mark.skipif(not shutil.which("chromedriver"), reason="needs local Chrome and chromedriver")
def test_local_multibatch_exports(tmp_path, monkeypatch):
    chrome = webdriver.Chrome

    def local_browser(options):
        driver = chrome(service=Service(shutil.which("chromedriver")), options=options)
        navigate = driver.get
        driver.get = lambda url: navigate("data:text/html;charset=utf-8," + quote(viewer()))
        return driver

    monkeypatch.setattr(pipeline.webdriver, "Chrome", local_browser)
    cli.main(["scribd.com/document/123/Sample", "--format", "all", "--metadata",
              "--editable-word", "--batch-size", "2", "-o", str(tmp_path)])
    manifest = json.loads((tmp_path / "Sample.json").read_text(encoding="utf-8"))
    assert manifest["pages"] == 3
    assert set(manifest["files"]) == {"pdf", "txt", "md", "docx"}

    pdf = PdfReader(str(tmp_path / "Sample.pdf"))
    text = (tmp_path / "Sample.txt").read_text(encoding="utf-8")
    md = (tmp_path / "Sample.md").read_text(encoding="utf-8")
    doc = Document(tmp_path / "Sample.docx")
    assert len(pdf.pages) == len(doc.tables) == 3
    # An earlier print must never remove the containing block positioning
    # used by the last batch, or its table moves above its heading.
    for i, sheet in enumerate(pdf.pages, 1):
        heading = f"Tài liệu mẫu trang {i}"
        assert heading in unicodedata.normalize("NFC", sheet.extract_text())
        assert f"===== Page {i} =====\n\n{heading}" in text
        assert f"<!-- Page {i} -->\n\n# {heading}\n\n| Khoản mục | Số tiền |" in md
        assert doc.tables[i - 1].cell(2, 0).text == "Tiền gửi"
    assert [p.text for p in doc.paragraphs if p.style.name == "Heading 1"] == [
        f"Tài liệu mẫu trang {i}" for i in range(1, 4)
    ]
