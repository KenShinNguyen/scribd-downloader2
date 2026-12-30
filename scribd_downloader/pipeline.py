"""Coordinate one browser session and its requested outputs."""

import os
import tempfile

from selenium import webdriver

from .browser import build_chrome_options, hide_cookie_dialogs
from .config import Settings
from .diagnostics import diagnose_load_failure, wait_for_document_ready
from .editable import write_editable_docx
from .extraction import extract_page_content
from .markdown import write_markdown_file
from .metadata import write_metadata
from .ocr import ocr_page
from .pdf import save_pdf_pages_individually
from .printing import inject_print_styles, prepare_document_for_print
from .quality import markdown_quality
from .quality_html import write_quality_html
from .text import write_text_file
from .urls import redact_url
from .word import write_docx_file


def download_document(job, formats, output_dir, *, settings=None):
    """
    Export one Scribd document in the requested formats.

    Returns:
        Dict mapping format -> saved absolute path.
    """
    settings = settings or Settings.from_env()
    info = job["info"]
    converted_url = info["embed_url"]
    output_paths = {
        fmt: os.path.join(output_dir, f"{job['base_name']}.{fmt}")
        for fmt in formats
    }

    print(f"Link embed: {redact_url(converted_url)}")
    for path in output_paths.values():
        print(f"Output filename: {path if output_dir != '.' else os.path.basename(path)}")

    saved = {}
    extracted_pages = []
    wants_content = any(fmt in output_paths for fmt in ("txt", "docx", "md")) or settings.ocr

    with tempfile.TemporaryDirectory(
        prefix="scribd-chrome-profile-"
    ) as runtime_profile_dir:
        driver = None

        try:
            print("\nStarting Chrome browser...")

            options = build_chrome_options(runtime_profile_dir, settings=settings)

            driver = webdriver.Chrome(
                options=options
            )

            driver.get(converted_url)
            detected = wait_for_document_ready(driver, settings.document_ready_timeout)
            print(f"Viewer ready: {detected} page(s) detected.")

            hide_cookie_dialogs(driver)
            print("Cookie dialogs hidden.")

            total_pages = driver.execute_script(
                """
                return document.querySelectorAll('.outer_page').length;
                """
            )

            if total_pages == 0:
                raise RuntimeError(
                    diagnose_load_failure(
                        driver,
                        os.path.join(output_dir, f"scribd-debug-{info['doc_id']}"),
                    )
                )

            prepare_document_for_print(driver)

            inject_print_styles(driver)

            if "pdf" in output_paths:
                print(
                    f"\nSaving PDF as: {output_paths['pdf']}"
                )
                print(
                    "  Export mode: "
                    "Individual document pages"
                )
                print("  Margins: None")
                print(
                    "  Headers/Footers: Disabled"
                )
                print(
                    "  ChromeDriver command timeout: "
                    f"{settings.cdp_timeout}s"
                )
            else:
                print("\nReading document text and images...")

            driver.execute_script(
                "window.scrollTo(0, 0)"
            )

            def collect_batch(page_numbers):
                batch = extract_page_content(driver, page_numbers)
                for i, number in enumerate(page_numbers):
                    page = batch[i] if i < len(batch) else None
                    if (not page or page["pageNum"] != number
                            or page["width"] <= 0 or page["height"] <= 0):
                        raise RuntimeError(f"Could not read page {number}.")
                if settings.ocr:
                    batch = [ocr_page(page, settings.ocr_lang) for page in batch]
                extracted_pages.extend(batch)

            saved_path = save_pdf_pages_individually(
                driver,
                output_paths.get("pdf", ""),
                write_pdf="pdf" in output_paths,
                expected_pages=total_pages,
                settings=settings,
                on_batch_loaded=collect_batch if wants_content else None,
            )

            if "pdf" in output_paths:
                if not saved_path:
                    raise RuntimeError(
                        "PDF export failed."
                    )
                saved["pdf"] = saved_path
                print(
                    "PDF saved successfully to: "
                    f"{saved_path}"
                )

        finally:
            if driver is not None:
                driver.quit()
                print("Browser closed.")

    if "txt" in output_paths:
        saved["txt"] = write_text_file(extracted_pages, output_paths["txt"])
        print(f"TXT saved successfully to: {saved['txt']}")

    if "md" in output_paths:
        saved["md"] = write_markdown_file(extracted_pages, output_paths["md"], toc=settings.toc)
        print(f"Markdown saved successfully to: {saved['md']}")

    if "docx" in output_paths:
        print("Building DOCX (downloading page images)...")
        writer = write_editable_docx if settings.editable_word else write_docx_file
        saved["docx"] = writer(extracted_pages, output_paths["docx"])
        print(f"DOCX saved successfully to: {saved['docx']}")

    quality = None
    if "md" in saved and (settings.metadata or settings.quality_html):
        quality = markdown_quality(extracted_pages, saved["md"], saved.get("pdf"))
        if quality["status"] == "review":
            print("  Warning: review the Markdown quality findings in the JSON/HTML report.")
    if settings.quality_html and quality is not None:
        quality_path = os.path.join(output_dir, f"{job['base_name']}.quality.html")
        saved["quality_html"] = write_quality_html(quality, quality_path)
        print(f"Quality report saved successfully to: {saved['quality_html']}")
    if settings.metadata:
        filename = os.path.join(output_dir, f"{job['base_name']}.json")
        saved["json"] = write_metadata(job, total_pages, saved, filename, quality=quality)
        print(f"Metadata saved successfully to: {saved['json']}")

    return saved
