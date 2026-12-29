"""Stage and publish output files without overwriting existing files."""

import os
import tempfile
from contextlib import contextmanager


@contextmanager
def staged_output(filename):
    """Stage files on the destination filesystem and clean up on failure."""
    filename = os.path.abspath(filename)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(filename), prefix=".export-") as folder:
        staged = os.path.join(folder, "output.part")
        yield staged


def publish_output(staged, filename):
    """Reserve a name exclusively, including when two downloads finish together."""
    filename = os.path.abspath(filename)
    stem, suffix = os.path.splitext(filename)
    candidate = filename
    index = 0
    while True:
        try:
            with open(candidate, "xb"):
                pass
        except FileExistsError:
            index += 1
            candidate = f"{stem} ({index}){suffix}"
            continue
        try:
            os.replace(staged, candidate)
        except OSError:
            os.unlink(candidate)
            raise
        return candidate


def write_utf8(text, filename):
    """Publish a UTF-8 document and return its actual, collision-safe path."""
    with staged_output(filename) as staged:
        with open(staged, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return publish_output(staged, filename)
