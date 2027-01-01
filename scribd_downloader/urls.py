"""Parse document URLs and plan unique output names."""

import re
from urllib.parse import parse_qs, quote, unquote, urlparse


INVALID_URL = "Invalid Scribd URL"
# Characters that are not allowed in Windows filenames (plus control chars).
UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# File systems allow 255 bytes per name. Leave room for a document id, a
# collision suffix and the longest extension (.quality.html).
MAX_FILENAME_BYTES = 200


def is_scribd_host(hostname):
    """Return True only for scribd.com and its real subdomains."""
    hostname = (hostname or "").lower().rstrip(".")
    return hostname == "scribd.com" or hostname.endswith(".scribd.com")


def parse_scribd_url(url):
    """
    Parse a Scribd document URL.

    Accepts any scribd.com subdomain (www, de, es, fr, ...), http or https,
    a missing scheme, a missing title slug, the legacy /doc/ path and
    /presentation/ links.
    Lookalike hosts such as notscribd.com are rejected.

    Returns:
        A dict with "doc_id", "slug", "secret_password" and "embed_url",
        or None if the URL is not a Scribd document link.
    """
    url = (url or "").strip()
    if not url:
        return None

    if "://" not in url:
        url = f"https://{url}"

    try:
        parsed = urlparse(url)
    except ValueError:
        return None

    if parsed.scheme not in {"http", "https"} or not is_scribd_host(parsed.hostname):
        return None

    # Documents, old /doc/ links, presentations and the viewer links all
    # share one id space and open in the same /embeds/<id>/content viewer.
    match = re.match(
        r"^/(?:mobile/)?(?:document|doc|presentation|embeds|fullscreen)/(\d+)(?:/([^/?#]*))?",
        parsed.path,
        re.IGNORECASE,
    )
    if not match:
        return None

    doc_id = match.group(1)
    slug = unquote(match.group(2) or "")
    if slug == "content":
        # /embeds/<id>/content is the embed URL itself, not a title.
        slug = ""

    secret_values = parse_qs(parsed.query).get("secret_password")
    secret_password = secret_values[0] if secret_values else None

    embed_url = f"https://www.scribd.com/embeds/{doc_id}/content"
    if secret_password:
        embed_url += f"?secret_password={quote(secret_password, safe='')}"

    return {
        "doc_id": doc_id,
        "slug": slug,
        "secret_password": secret_password,
        "embed_url": embed_url,
    }


def convert_scribd_link(url):
    """
    Convert a Scribd document URL to the embed/content URL.

    Args:
        url: Scribd URL such as
            https://www.scribd.com/document/123456789/Document-Title,
            https://de.scribd.com/document/123456789/Document-Title
            or https://www.scribd.com/doc/123456789/Document-Title

    Returns:
        The embeddable content URL, or "Invalid Scribd URL" if no document id
        can be extracted.
    """
    info = parse_scribd_url(url)
    if not info:
        return INVALID_URL

    return info["embed_url"]


def redact_url(url):
    """Hide secret query values (e.g. secret_password) before printing a URL."""
    return re.sub(r"(secret_password=)[^&#]*", r"\1REDACTED", url or "")


def sanitize_filename(name, fallback="scribd_document"):
    """Make a string safe to use as a filename on Windows, macOS and Linux."""
    name = UNSAFE_FILENAME_CHARS.sub("_", name or "").strip().strip(".")
    name = name.encode("utf-8", "ignore")[:MAX_FILENAME_BYTES].decode("utf-8", "ignore")
    return name.rstrip(" .") or fallback


def get_base_name_from_url(url):
    """Build an output base name (no extension) from a Scribd URL."""
    info = parse_scribd_url(url)
    if info:
        return sanitize_filename(info["slug"] or info["doc_id"])

    parsed = urlparse(url or "")
    path = parsed.path.rstrip("/")
    last_segment = path.split("/")[-1] if path else ""
    return sanitize_filename(unquote(last_segment))


def get_filename_from_url(url):
    """
    Build an output filename from the document title in the URL.

    Args:
        url: Scribd document URL.

    Returns:
        Filename ending in ".pdf".
    """
    return f"{get_base_name_from_url(url)}.pdf"


def read_links_from_text(text):
    """Split text into link candidates: whitespace separated, '#' comments ignored."""
    links = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        links.extend(line.split())
    return links


def plan_downloads(urls):
    """
    Validate links, drop duplicates and give every document a unique name.

    Returns:
        (jobs, invalid_urls) where each job is
        {"url", "info", "base_name"}.
    """
    jobs = []
    invalid = []
    seen_ids = set()
    used_names = set()

    for url in urls:
        info = parse_scribd_url(url)
        if not info:
            invalid.append(url)
            continue

        if info["doc_id"] in seen_ids:
            continue
        seen_ids.add(info["doc_id"])

        base_name = get_base_name_from_url(url)
        if base_name.lower() in used_names:
            stem = f"{base_name}-{info['doc_id']}"
            base_name = stem
            index = 1
            while base_name.lower() in used_names:
                base_name = f"{stem}-{index}"
                index += 1
        used_names.add(base_name.lower())

        jobs.append({"url": url, "info": info, "base_name": base_name})

    return jobs, invalid
