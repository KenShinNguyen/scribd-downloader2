"""Print single sheets and assemble a verified PDF."""

import base64
import os
import tempfile
import time
from io import BytesIO

from .browser import configure_command_timeout, load_page_batch, release_page_batch
from .config import Settings, legacy_number
from .output import publish_output, staged_output


def read_pdf_stream_to_file(driver, stream_handle, filename):
    """Read a streamed CDP PDF result and write it to disk in chunks."""
    try:
        chunk_size = legacy_number("SCRIBD_PDF_STREAM_CHUNK_SIZE", 1024 * 1024, 1)
        with open(filename, "wb") as file_handle:
            while True:
                chunk = driver.execute_cdp_cmd(
                    "IO.read",
                    {
                        "handle": stream_handle,
                        "size": chunk_size,
                    },
                )

                data = chunk.get("data", "")
                if not data and chunk.get("eof"):
                    break

                if chunk.get("base64Encoded"):
                    file_handle.write(base64.b64decode(data))
                else:
                    file_handle.write(data.encode("utf-8"))

                if chunk.get("eof"):
                    break
    finally:
        driver.execute_cdp_cmd("IO.close", {"handle": stream_handle})


def export_single_page(driver, index, page_count, spool_dir):
    """
    Print one Scribd page to a one-sheet PDF in spool_dir.

    Returns:
        The page PDF path, or None if the page had to be skipped.
    """
    from pypdf import PdfReader

    page_info = driver.execute_script(
        """
        const targetIndex = arguments[0];

        const pages = Array.from(
            document.querySelectorAll(
                '.outer_page'
            )
        );

        const target = document.getElementById(`outer_page_${targetIndex + 1}`);

        if (!target) {
            return null;
        }

        /*
         * Remove previous isolated-print style.
         */
        const oldStyle = document.getElementById(
            'isolated-page-print-style'
        );

        if (oldStyle) {
            oldStyle.remove();
        }

        // Keep inline positioning intact. Later batches still need the
        // original containing blocks to measure absolute text coordinates.
        const rect = target.getBoundingClientRect();

        const width = Math.ceil(rect.width);
        const height = Math.ceil(rect.height);

        /*
         * Mark the target instead of relying on nth-child.
         */
        pages.forEach((page) => {
            page.removeAttribute(
                'data-export-target'
            );
        });

        target.setAttribute(
            'data-export-target',
            'true'
        );

        const style = document.createElement(
            'style'
        );

        style.id = 'isolated-page-print-style';

        style.textContent = `
            @page {
                size: ${width}px ${height}px;
                margin: 0;
            }

            @media print {
                html,
                body {
                    width: ${width}px !important;
                    height: ${height}px !important;
                    min-width: ${width}px !important;
                    min-height: ${height}px !important;
                    max-width: ${width}px !important;
                    max-height: ${height}px !important;

                    margin: 0 !important;
                    padding: 0 !important;

                    overflow: hidden !important;

                    -webkit-print-color-adjust:
                        exact !important;

                    print-color-adjust:
                        exact !important;
                }

                .outer_page {
                    display: none !important;
                }

                .outer_page[
                    data-export-target="true"
                ] {
                    display: block !important;
                    visibility: visible !important;

                    position: absolute !important;

                    top: 0 !important;
                    left: 0 !important;
                    right: auto !important;
                    bottom: auto !important;

                    width: ${width}px !important;
                    height: ${height}px !important;

                    min-width: 0 !important;
                    min-height: 0 !important;

                    max-width: none !important;
                    max-height: none !important;

                    margin: 0 !important;
                    padding: 0 !important;

                    transform: none !important;

                    break-before: auto !important;
                    break-after: auto !important;
                    break-inside: auto !important;

                    page-break-before:
                        auto !important;

                    page-break-after:
                        auto !important;

                    page-break-inside:
                        auto !important;

                    overflow: hidden !important;
                }
            }
        `;

        document.head.appendChild(style);

        return {
            width,
            height
        };
        """,
        index,
    )

    if not page_info:
        print(
            f"  Cannot print page "
            f"{index + 1}: element missing"
        )
        return None

    width_px = int(page_info["width"])
    height_px = int(page_info["height"])

    if width_px <= 0 or height_px <= 0:
        print(
            f"  Cannot print page {index + 1}: "
            f"invalid geometry "
            f"{width_px}x{height_px}"
        )
        return None

    width_inches = width_px / 96.0
    height_inches = height_px / 96.0

    print(
        f"  Page {index + 1}/{page_count} "
        f"{width_px}x{height_px}px "
        f"-> "
        f'{width_inches:.3f}"'
        f'x{height_inches:.3f}"'
    )

    driver.execute_cdp_cmd(
        "Emulation.setEmulatedMedia",
        {
            "media": "print",
        },
    )

    try:
        result = driver.execute_cdp_cmd(
            "Page.printToPDF",
            {
                "landscape": False,
                "displayHeaderFooter": False,
                "printBackground": True,
                "scale": 1,
                "paperWidth": width_inches,
                "paperHeight": height_inches,
                "marginTop": 0,
                "marginBottom": 0,
                "marginLeft": 0,
                "marginRight": 0,
                "preferCSSPageSize": True,
                "pageRanges": "1",
                "transferMode": "ReturnAsBase64",
            },
        )
    finally:
        driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": ""})

    pdf_bytes = base64.b64decode(
        result["data"]
    )

    page_reader = PdfReader(BytesIO(pdf_bytes))
    if len(page_reader.pages) != 1:
        raise RuntimeError(
            f"Document page "
            f"{index + 1} produced "
            f"{len(page_reader.pages)} "
            "PDF sheets; expected exactly 1."
        )

    page_path = os.path.join(
        spool_dir,
        f"page-{index + 1:08d}.pdf",
    )
    with open(page_path, "wb") as page_handle:
        page_handle.write(pdf_bytes)

    print(
        f"    OK: exactly 1 PDF sheet"
    )
    return page_path


def save_pdf_pages_individually(
    driver,
    filename,
    timeout_seconds=None,
    write_pdf=True,
    on_batch_loaded=None,
    expected_pages=None,
    *,
    settings=None,
):
    """
    Walk the document in bounded batches: load, (print), release.

    Args:
        write_pdf: When False, pages are loaded and released but not printed
            (used for TXT/DOCX-only exports).
        on_batch_loaded: Optional callback receiving the list of 1-based page
            numbers right after each batch is loaded (used to extract text).

    Returns:
        The absolute PDF path, or None when write_pdf is False.
    """
    from pypdf import PdfWriter

    settings = settings or Settings.from_env()
    if timeout_seconds is None:
        timeout_seconds = settings.cdp_timeout

    configure_command_timeout(
        driver,
        timeout_seconds,
    )

    page_count = driver.execute_script(
        """
        return document.querySelectorAll(
            '.outer_page'
        ).length;
        """
    )

    if expected_pages is not None and page_count != expected_pages:
        raise RuntimeError(f"Page count changed from {expected_pages} to {page_count}.")
    if page_count <= 0:
        raise RuntimeError(
            "No .outer_page elements found."
        )

    print(
        f"Exporting {page_count} "
        "document pages in bounded batches "
        f"of {settings.export_batch_size}..."
    )

    spool = tempfile.TemporaryDirectory(
        prefix="scribd-pdf-pages-"
    )
    page_files = []
    broken_image_pages = []
    pending_font_pages = []

    try:
        for index in range(page_count):
            if index % settings.export_batch_size == 0:
                batch_end = min(
                    page_count,
                    index + settings.export_batch_size,
                )
                batch_page_numbers = list(
                    range(index + 1, batch_end + 1)
                )
                print(
                    f"  Loading page batch "
                    f"{index + 1}-{batch_end}/{page_count}..."
                )
                loaded = load_page_batch(driver, batch_page_numbers, settings=settings)
                broken_image_pages.extend(loaded["broken_images"])
                if loaded["fonts_pending"]:
                    pending_font_pages.extend(batch_page_numbers)
                # Loading temporarily sets the transport timeout for the async script.
                configure_command_timeout(driver, timeout_seconds)
                if on_batch_loaded is not None:
                    on_batch_loaded(batch_page_numbers)

            if write_pdf:
                for attempt in range(settings.print_retries + 1):
                    if attempt:
                        time.sleep(0.25 * attempt)
                    page_path = export_single_page(driver, index, page_count, spool.name)
                    if page_path:
                        page_files.append(page_path)
                        break
                else:
                    raise RuntimeError(f"Page {index + 1} of {page_count} could not be printed.")

            is_batch_end = (
                (index + 1) % settings.export_batch_size == 0
                or index + 1 == page_count
            )
            if is_batch_end:
                release_page_batch(
                    driver,
                    batch_page_numbers,
                )

        # Printed after the page-by-page log so the warning is easy to see.
        if broken_image_pages:
            print(
                "  Warning: some images could not be downloaded on page(s) "
                f"{', '.join(map(str, broken_image_pages))}. Check these pages and try again."
            )
        if pending_font_pages:
            print(
                "  Warning: fonts were still loading on page(s) "
                f"{', '.join(map(str, pending_font_pages))}. Text may look different there."
            )

        if not write_pdf:
            return None

        if not page_files:
            raise RuntimeError(
                "No valid document pages "
                "were exported."
            )

        print(
            f"Merging {len(page_files)} "
            "disk-spooled PDF pages..."
        )
        with staged_output(filename) as staged:
            writer = PdfWriter()
            try:
                for page_path in page_files:
                    writer.append(page_path)
                if len(writer.pages) != page_count:
                    raise RuntimeError(f"Expected {page_count} PDF pages, got {len(writer.pages)}.")
                with open(staged, "wb") as output_handle:
                    writer.write(output_handle)
            finally:
                writer.close()
            filename = publish_output(staged, filename)

    finally:
        spool.cleanup()

    return os.path.abspath(filename)
