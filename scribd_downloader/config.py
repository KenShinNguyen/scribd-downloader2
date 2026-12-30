"""Resolve settings once per CLI invocation, without import-time environment reads."""

import math
import os
from dataclasses import dataclass, fields

DEFAULT_PAPER_WIDTH_INCHES = 7.25
DEFAULT_PAPER_HEIGHT_INCHES = 10.5
SUPPORTED_FORMATS = ("pdf", "txt", "docx", "md")


def _boolean(value):
    value = value.strip().lower()
    if value in {"1", "yes", "true", "on"}:
        return True
    if value in {"0", "no", "false", "off"}:
        return False
    raise ValueError("expected a boolean")


@dataclass(frozen=True)
class Settings:
    """Each field maps to SCRIBD_<UPPERCASE_FIELD>. Timeouts are seconds."""

    cdp_timeout: int = 600
    document_ready_timeout: int = 30
    page_load_timeout: int = 120
    export_batch_size: int = 8
    print_retries: int = 3
    headless: bool = True
    editable_word: bool = False
    metadata: bool = False
    toc: bool = False
    ocr: bool = False
    ocr_lang: str = "vie+eng"
    quality_html: bool = False

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            key = f"SCRIBD_{item.name.upper()}"
            if item.type is bool:
                if type(value) is not bool:
                    raise ValueError(f"{key} must be a boolean")
                continue
            if item.type is str:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{key} must be a non-empty string")
                continue
            minimum = {"page_load_timeout": 10, "print_retries": 0}.get(item.name, 1)
            if type(value) is not int or value < minimum:
                raise ValueError(f"{key} must be an integer >= {minimum}")

    @classmethod
    def from_env(cls, env=None, **overrides):
        """Explicit options override the environment, then built-in defaults."""
        env = os.environ if env is None else env
        values = {name: value for name, value in overrides.items() if value is not None}
        for item in fields(cls):
            key = f"SCRIBD_{item.name.upper()}"
            if item.name in values or key not in env:
                continue
            try:
                convert = _boolean if item.type is bool else str if item.type is str else int
                values[item.name] = convert(env[key])
            except ValueError:
                expected = ("a boolean (1/0, yes/no, true/false, on/off)" if item.type is bool
                            else "a non-empty string" if item.type is str else "an integer")
                raise ValueError(f"{key} must be {expected}") from None
        return cls(**values)


def legacy_number(name, default, minimum):
    """Read settings used only by the older bulk loader and PDF stream helper."""
    value = type(default)(os.getenv(name, default))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return max(minimum, value)
