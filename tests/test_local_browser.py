"""Exercise two print batches with a local viewer and the installed Chrome driver."""

import json
import shutil
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest
from conftest import make_png
from docx import Document
from pypdf import PdfReader
from selenium import webdriver
from selenium.webdriver.chrome.service import Service

from scribd_downloader import cli, pipeline
from scribd_downloader.browser import build_chrome_options, load_page_batch
from scribd_downloader.config import Settings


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


ASSET_VIEWER = """<!doctype html><meta charset="utf-8">
<style>@font-face { font-family: Slow; src: url(/slow.ttf) }</style>
<div id="outer_page_1"></div><div id="outer_page_2"></div><div id="outer_page_3"></div>
<script>
  const content = {
    1: '<span style="font-family:Slow">Text</span>',
    2: '<img src="/flaky.png"><img><img src="/plain.svg">',
    3: '<img src="/missing.png">',
  };
  window.docManager = {pages: {}};
  for (const number of [1, 2, 3]) {
    window.docManager.pages[number] = {
      display() {}, turnOnImages() {},
      load() {
        this.loadHasStarted = true;
        const box = document.getElementById('outer_page_' + number);
        box.innerHTML = '<div>' + content[number] + '</div>';
        this.innerPageElem = box.firstChild;
      },
    };
  }
</script>"""


@pytest.fixture
def asset_server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            status, kind, body = 200, "text/html", ASSET_VIEWER.encode()
            if self.path == "/slow.ttf":
                time.sleep(1.5)
                kind, body = "font/ttf", b"not a font"
            elif self.path == "/plain.svg":
                kind, body = "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>'
            elif self.path == "/missing.png" or (
                self.path == "/flaky.png" and requests.count(self.path) < 3
            ):
                status, body = 503, b""
            elif self.path == "/flaky.png":
                kind, body = "image/png", make_png()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/", requests
    server.shutdown()
    server.server_close()


@pytest.mark.skipif(not shutil.which("chromedriver"), reason="needs local Chrome and chromedriver")
def test_batch_waits_for_fonts_and_retries_images(tmp_path, asset_server):
    url, requests = asset_server
    options = build_chrome_options(tmp_path, settings=Settings())
    options.add_argument("--no-proxy-server")
    driver = webdriver.Chrome(service=Service(shutil.which("chromedriver")), options=options)
    try:
        driver.get(url)
        started = time.monotonic()
        loaded = load_page_batch(driver, [1], settings=Settings())
        assert time.monotonic() - started >= 1.4
        assert loaded == {"broken_images": [], "fonts_pending": False}

        # The flaky image recovers; empty and size-less SVG images are not errors.
        assert load_page_batch(driver, [2, 3], settings=Settings())["broken_images"] == [3]
        assert driver.execute_script(
            "return document.querySelector('#outer_page_2 img').naturalWidth") == 4
        assert requests.count("/missing.png") == 4
    finally:
        driver.quit()
