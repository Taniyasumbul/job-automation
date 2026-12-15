"""Activate an explicitly retained automation resume in the authenticated workspace."""
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .resume_parser import DATA_DIR, DEFAULT_RESUME, SHARED_DATA_DIR, build_profile
from .recommend import MAX_BYTES


def main():
    if DATA_DIR == SHARED_DATA_DIR:
        raise SystemExit("An account workspace is required.")
    content = sys.stdin.buffer.read(MAX_BYTES + 1)
    if not content.startswith(b"%PDF-") or len(content) > MAX_BYTES:
        raise SystemExit("Invalid automation resume.")
    os.umask(0o077)
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=DATA_DIR, suffix=".pdf", delete=False) as file:
        temporary = Path(file.name)
        file.write(content)
    try:
        if not build_profile(temporary, persist=False).resume_text.strip():
            raise ValueError("The resume has no readable text.")
        temporary.replace(DEFAULT_RESUME)
    finally:
        temporary.unlink(missing_ok=True)
    for filename in ("current_matches.json", "last_search.json"):
        (DATA_DIR / filename).unlink(missing_ok=True)
    build_profile(DEFAULT_RESUME)
    from . import workspace_store

    workspace_store.save()


if __name__ == "__main__":
    main()
