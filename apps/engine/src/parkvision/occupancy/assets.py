"""Helpers for verifying local Occupancy assets."""

from hashlib import file_digest
from pathlib import Path


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()
