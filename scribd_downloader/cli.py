"""Command-line parsing and batch execution."""

import argparse
import json
import os
import sys
from dataclasses import asdict

from . import __version__
from .config import SUPPORTED_FORMATS, Settings
from .pipeline import download_document
from .urls import plan_downloads, read_links_from_text, redact_url


def parse_formats(value):
    """Parse '--format pdf,docx' into an ordered, de-duplicated tuple."""
    requested = [part.strip().lower() for part in (value or "").split(",") if part.strip()]
    if not requested:
        raise argparse.ArgumentTypeError("at least one format is required")

    requested = ["md" if part == "markdown" else part for part in requested]
    unknown = [part for part in requested if part != "all" and part not in SUPPORTED_FORMATS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unsupported format(s): {', '.join(unknown)} "
            f"(choose from {', '.join(SUPPORTED_FORMATS)} or all)"
        )

    return SUPPORTED_FORMATS if "all" in requested else tuple(dict.fromkeys(requested))


def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog="scribd-downloader.py",
        description="Download Scribd documents as PDF, TXT, DOCX or Markdown.",
        epilog=(
            "examples:\n"
            "  python scribd-downloader.py\n"
            "  python scribd-downloader.py https://www.scribd.com/document/123/Title\n"
            "  python scribd-downloader.py URL1 URL2 --format pdf,docx\n"
            "  python scribd-downloader.py --file links.txt -o downloads\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "urls",
        nargs="*",
        metavar="URL",
        help="Scribd document link(s). If none are given you will be prompted.",
    )
    parser.add_argument(
        "-f",
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="Text file with Scribd links, one per line ('#' starts a comment). "
        "Use '-' to read from standard input. Can be repeated.",
    )
    parser.add_argument(
        "--format",
        dest="formats",
        type=parse_formats,
        default=("pdf",),
        metavar="FORMATS",
        help="Comma-separated output formats: pdf, txt, docx, md, or all (default: pdf).",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=".",
        metavar="DIR",
        help="Folder to save files in (default: current folder).",
    )
    parser.add_argument("--editable-word", action=argparse.BooleanOptionalAction,
                        help="Use flowing text, headings and native tables for DOCX.")
    parser.add_argument("--toc", action=argparse.BooleanOptionalAction,
                        help="Add a linked outline to Markdown when headings are detected.")
    parser.add_argument("--ocr", action=argparse.BooleanOptionalAction,
                        help="Run local Tesseract OCR on scanned full-page images.")
    parser.add_argument("--ocr-lang", default=None,
                        help="Tesseract language list, for example vie+eng.")
    parser.add_argument("--quality-html", action=argparse.BooleanOptionalAction,
                        help="Write a self-contained HTML page-level Markdown quality report.")
    parser.add_argument("--metadata", action=argparse.BooleanOptionalAction,
                        help="Write a JSON file with source ID, page count and output filenames.")
    parser.add_argument("--version", action="version", version=f"scribd-downloader {__version__}")
    parser.add_argument("--show-config", action="store_true",
                        help="Print effective settings as JSON and exit.")
    group = parser.add_argument_group("browser and export settings")
    group.add_argument("--batch-size", dest="export_batch_size", type=int,
                       help="Pages loaded together (default: 8).")
    group.add_argument("--page-timeout", dest="page_load_timeout", type=int,
                       help="Seconds per batch, minimum 10 (default: 120).")
    group.add_argument("--ready-timeout", dest="document_ready_timeout", type=int,
                       help="Seconds to wait for the viewer (default: 30).")
    group.add_argument("--cdp-timeout", type=int,
                       help="Seconds for Chrome print commands (default: 600).")
    group.add_argument("--print-retries", type=int,
                       help="Extra attempts for a missing print target (default: 3).")
    group.add_argument("--headless", action=argparse.BooleanOptionalAction,
                       help="Use headless Chrome (default: enabled).")
    return parser


def collect_urls(args, input_func=input, stdin=None):
    """Gather links from arguments, --file inputs, or an interactive prompt."""
    urls = list(args.urls)

    for path in args.file:
        if path == "-":
            urls.extend(read_links_from_text((stdin or sys.stdin).read()))
        else:
            with open(path, encoding="utf-8-sig") as handle:
                urls.extend(read_links_from_text(handle.read()))

    if not urls and not args.file:
        urls = read_links_from_text(input_func("Input link Scribd: "))

    return urls


def print_invalid_url_help(invalid_urls):
    for url in invalid_urls:
        print(f"Error: Not a valid Scribd document URL: {redact_url(url)}")
    print(
        "Example: "
        "https://www.scribd.com/document/"
        "123456789/Document-Title"
    )
    print(
        "Example: "
        "https://www.scribd.com/doc/"
        "123456789/Document-Title"
    )


def main(argv=None):
    """Run the exporter from the command line or interactively."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env(
            export_batch_size=args.export_batch_size,
            page_load_timeout=args.page_load_timeout,
            document_ready_timeout=args.document_ready_timeout,
            cdp_timeout=args.cdp_timeout,
            print_retries=args.print_retries,
            headless=args.headless,
            toc=args.toc,
            metadata=args.metadata,
            editable_word=args.editable_word,
            ocr=args.ocr,
            ocr_lang=args.ocr_lang,
            quality_html=args.quality_html,
        )
    except ValueError as error:
        parser.error(str(error))
    if args.show_config:
        print(json.dumps(asdict(settings), indent=2))
        return

    if "docx" in args.formats:
        try:
            import docx  # noqa: F401
        except ImportError:
            parser.error(
                "DOCX export needs python-docx. Install it with: "
                "pip install -r requirements.txt"
            )

    try:
        urls = collect_urls(args)
    except OSError as error:
        parser.error(f"could not read links file: {error}")

    jobs, invalid_urls = plan_downloads(urls)

    if invalid_urls:
        print_invalid_url_help(invalid_urls)

    if not jobs:
        if not invalid_urls:
            print("Error: Please provide a valid Scribd document URL")
        raise SystemExit(1)

    os.makedirs(args.output_dir, exist_ok=True)

    failures = []
    successes = []

    for number, job in enumerate(jobs, start=1):
        if len(jobs) > 1:
            print(f"\n=== Document {number}/{len(jobs)}: {job['base_name']} ===")
        try:
            download_document(job, args.formats, args.output_dir, settings=settings)
            successes.append(job)
        except Exception as error:
            # Timeouts and broken files raise many unrelated types (urllib3,
            # subprocess, pypdf, ...). None of them may stop the other documents.
            print(f"Export failed: {str(error) or type(error).__name__}")
            failures.append((job, error))

    if len(jobs) > 1:
        print(
            f"\nSummary: {len(successes)} succeeded, {len(failures)} failed"
            + (f", {len(invalid_urls)} invalid link(s) skipped" if invalid_urls else "")
            + "."
        )
        for job, error in failures:
            first_line = str(error).splitlines()[0] if str(error) else type(error).__name__
            print(f"  FAILED {job['base_name']}: {first_line}")

    if failures or invalid_urls:
        raise SystemExit(1)
