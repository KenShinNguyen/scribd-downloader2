"""Check Markdown against PDF text, or against the viewer layout when no PDF exists."""

import html
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .layout import layout_page, paragraph_text


PAGE = re.compile(r"^<!-- Page (\d+) -->$", re.MULTILINE)
ANCHOR = re.compile(r'^<a id="odl-section-\d+"></a>$', re.MULTILINE)
IMAGE_NOTE = re.compile(r"^\*\[Image on page \d+\]\*$", re.MULTILINE)
NUMBER = re.compile(r"[-−+]?\d+(?:[.,]\d+)*%?")
NEGATIONS = {"không", "chưa", "chẳng", "đừng", "chớ", "not", "no", "never", "without"}


def _words(text):
    return Counter(re.findall(r"[^\W_]+", text.casefold()))


def _compare(reference, content):
    issues = []
    reference = unicodedata.normalize("NFC", reference)
    content = ANCHOR.sub("", IMAGE_NOTE.sub("", content))
    content = html.unescape(re.sub(r"\\([^\w\s])", r"\1", content))
    expected, actual = _words(reference), _words(content)
    if not expected:
        issues.append("no-reference-text")
        coverage = None
    else:
        coverage = sum((expected & actual).values()) / sum(expected.values())
        if coverage < 0.95:
            issues.append("low-word-overlap")
    if not actual:
        issues.append("empty-text")
    if "�" in content:
        issues.append("lost-glyph")
    if any(actual[word] < expected[word] for word in NEGATIONS):
        issues.append("check-negation")
    if NUMBER.findall(reference) != NUMBER.findall(content):
        issues.append("check-numbers")
    return coverage, issues


def markdown_quality(pages, markdown_path, pdf_path=None):
    """Report review hints without including any document text in the manifest."""
    parts = PAGE.split(Path(markdown_path).read_text(encoding="utf-8"))
    numbers = [int(n) for n in parts[1::2]]
    content = dict(zip(numbers, parts[2::2]))
    document_issues = []
    if numbers != [page["pageNum"] for page in pages]:
        document_issues.append("page-order")
    pdf = None
    if pdf_path:
        from pypdf import PdfReader
        try:
            pdf = PdfReader(str(pdf_path))
        except Exception:
            document_issues.append("pdf-unreadable")

    results = []
    reference_kind = "pdf" if pdf is not None else "viewer-layout"
    for index, page in enumerate(pages):
        number = page["pageNum"]
        reference = None
        issues = []
        if pdf is not None:
            try:
                reference = pdf.pages[index].extract_text()
                if not reference or not reference.strip():
                    reference = None
                    reference_kind = "viewer-layout"
            except Exception:
                issues.append("pdf-text-unavailable")
        if reference is None:
            reference = "\n".join(
                paragraph_text(block) for block in layout_page(page)
                if block["type"] == "paragraph"
            )
        coverage, findings = _compare(reference, content.get(number, ""))
        results.append({
            "page": number,
            "word_overlap": round(coverage, 4) if coverage is not None else None,
            "issues": issues + findings,
        })
    return {
        "reference": reference_kind,
        "status": "review" if document_issues or any(r["issues"] for r in results) else "ok",
        "issues": document_issues,
        "pages": results,
    }
