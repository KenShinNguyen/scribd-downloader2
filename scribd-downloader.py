"""Legacy script entry point and compatibility imports for existing callers."""

from scribd_downloader.browser import (
    build_chrome_options,
    configure_command_timeout,
    hide_cookie_dialogs,
    load_all_pages,
    load_page_batch,
    release_page_batch,
    scroll_through_pages,
)
from scribd_downloader.cli import (
    build_arg_parser,
    collect_urls,
    main,
    parse_formats,
    print_invalid_url_help,
)
from scribd_downloader.diagnostics import (
    classify_load_failure,
    count_document_pages,
    diagnose_load_failure,
    wait_for_document_ready,
)
from scribd_downloader.editable import write_editable_docx
from scribd_downloader.markdown import render_markdown, write_markdown_file
from scribd_downloader.metadata import write_metadata
from scribd_downloader.ocr import find_tesseract, ocr_page
from scribd_downloader.quality import markdown_quality
from scribd_downloader.quality_html import write_quality_html
from scribd_downloader.extraction import extract_page_content
from scribd_downloader.images import apply_picture_crop, crop_image_data, fetch_image_bytes
from scribd_downloader.layout import (
    _run_style,
    attach_image_bullets,
    build_lines,
    build_paragraphs,
    convert_line_images_to_text,
    css_color_to_hex,
    estimated_width,
    is_opaque_image,
    layout_page,
    line_widths,
    paragraph_text,
    remove_covered_runs,
    starts_with_list_marker,
)
from scribd_downloader.output import publish_output, staged_output
from scribd_downloader.pdf import (
    export_single_page,
    read_pdf_stream_to_file,
    save_pdf_pages_individually,
)
from scribd_downloader.pipeline import download_document
from scribd_downloader.printing import (
    detect_document_paper_size,
    inject_print_styles,
    prepare_document_for_print,
    wait_for_render_stability,
)
from scribd_downloader.text import render_text, write_text_file
from scribd_downloader.urls import (
    convert_scribd_link,
    get_base_name_from_url,
    get_filename_from_url,
    is_scribd_host,
    parse_scribd_url,
    plan_downloads,
    read_links_from_text,
    redact_url,
    sanitize_filename,
)
from scribd_downloader.word import (
    _set_run_property,
    find_repeating_footers,
    float_picture_behind_text,
    footer_key,
    set_character_scale,
    set_character_spacing,
    write_docx_file,
)


if __name__ == "__main__":
    main()
