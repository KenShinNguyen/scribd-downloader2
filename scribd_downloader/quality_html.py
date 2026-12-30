"""HTML report for page-level Markdown quality findings."""

import html

from .output import write_utf8


def write_quality_html(quality, filename):
    """Write a small self-contained report without embedding document text."""
    rows = []
    for page in quality.get("pages", []):
        issues = page.get("issues") or []
        state = "ok" if not issues else "review"
        overlap = page.get("word_overlap")
        shown = "—" if overlap is None else f"{overlap:.1%}"
        rows.append(
            "<tr><td>{}</td><td class={}>{}</td><td>{}</td><td>{}</td></tr>".format(
                page.get("page", ""),
                "ok" if state == "ok" else "review",
                state,
                shown,
                html.escape(", ".join(issues) or "—"),
            )
        )
    summary = html.escape(", ".join(quality.get("issues") or []) or "—")
    document = (
        "<!doctype html><meta charset=utf-8><title>Markdown quality report</title>"
        "<style>body{font:14px system-ui;margin:2rem}table{border-collapse:collapse}"
        "td,th{border:1px solid #ccc;padding:.45rem;text-align:left}"
        ".ok{color:#176b37}.review{color:#a33}</style>"
        "<h1>Markdown quality report</h1>"
        f"<p>Status <strong class={'ok' if quality.get('status') == 'ok' else 'review'}>"
        f"{html.escape(quality.get('status', 'review'))}</strong></p>"
        f"<p>Document issues {summary}</p>"
        "<table><thead><tr><th>Page</th><th>Status</th><th>Word overlap</th>"
        "<th>Issues</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )
    return write_utf8(document + "\n", filename)
