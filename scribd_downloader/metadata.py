"""Optional local export manifest. Never serialize the input URL or browser state."""

import json
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .output import write_utf8


def write_metadata(job, page_count, saved, filename, *, quality=None):
    doc_id = job["info"]["doc_id"]
    data = {
        "document_id": doc_id,
        "name": unicodedata.normalize("NFC", job["base_name"]),
        "source": f"https://www.scribd.com/document/{doc_id}",
        "pages": page_count,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": __version__,
        "files": {
            fmt: {"name": Path(path).name, "bytes": Path(path).stat().st_size}
            for fmt, path in saved.items()
        },
    }
    if quality is not None:
        data["markdown_quality"] = quality
    return write_utf8(json.dumps(data, ensure_ascii=False, indent=2) + "\n", filename)
