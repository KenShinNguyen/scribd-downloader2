from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from pypdf import PdfReader, PdfWriter

from scribd_downloader import output, pdf


def test_generated_name_already_used(sd):
    jobs, _ = sd.plan_downloads(
        ["scribd.com/document/" + path for path in ("1/A", "2/a-3", "3/A")]
    )
    assert [job["base_name"] for job in jobs] == ["A", "a-3", "A-3-1"]


def test_racing_writers_keep_both_files_and_existing_output(sd, tmp_path):
    target = tmp_path / "report.txt"
    target.write_bytes(b"original")
    part = tmp_path / "report.txt.part"
    part.write_bytes(b"unrelated")
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(lambda _: sd.write_text_file([], target), range(2)))
    assert {Path(path).name for path in paths} == {"report (1).txt", "report (2).txt"}
    assert target.read_bytes() == b"original"
    assert part.read_bytes() == b"unrelated"


def test_failed_publish_cleans_up(sd, tmp_path, monkeypatch):
    monkeypatch.setattr(output.os, "replace", Mock(side_effect=OSError("failed")))
    with pytest.raises(OSError, match="failed"):
        sd.write_text_file([], tmp_path / "file.txt")
    assert not list(tmp_path.iterdir())


@pytest.fixture
def export(sd, tmp_path, monkeypatch):
    driver = Mock()
    driver.execute_script.return_value = 3
    for name in ("configure_command_timeout", "release_page_batch"):
        monkeypatch.setattr(pdf, name, Mock())
    monkeypatch.setattr(pdf, "load_page_batch", Mock(
        return_value={"broken_images": [2], "fonts_pending": True}))
    monkeypatch.setattr(pdf.time, "sleep", Mock())
    target = tmp_path / "report.pdf"
    target.write_bytes(b"previous")

    def run(misses, sheets=1):
        def print_page(driver, index, count, folder):
            nonlocal misses
            if index == 1 and misses:
                misses -= 1
                return None
            path = Path(folder) / f"{index}.pdf"
            writer = PdfWriter()
            for _ in range(sheets):
                writer.add_blank_page(width=100 + index, height=200)
            writer.write(str(path))
            return str(path)

        monkeypatch.setattr(pdf, "export_single_page", print_page)
        return sd.save_pdf_pages_individually(driver, str(target), expected_pages=3)

    return run


def test_missing_page_does_not_publish_partial_pdf(export, tmp_path):
    with pytest.raises(RuntimeError, match="Page 2 of 3"):
        export(4)
    assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"previous"]


def test_page_recovers_on_last_retry(export, tmp_path):
    path = export(3)
    assert Path(path).name == "report (1).pdf"
    assert [p.mediabox.width for p in PdfReader(path).pages] == [100, 101, 102]
    assert (tmp_path / "report.pdf").read_bytes() == b"previous"


def test_incomplete_assets_are_reported(export, capsys):
    export(0)
    output = capsys.readouterr().out
    assert "images could not be downloaded on page(s) 2." in output
    assert "fonts were still loading on page(s) 1, 2, 3." in output


def test_wrong_merged_page_count(export):
    with pytest.raises(RuntimeError, match="Expected 3 PDF pages, got 6"):
        export(0, sheets=2)
