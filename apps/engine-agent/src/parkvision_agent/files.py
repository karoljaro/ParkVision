"""Private, bounded, no-follow filesystem boundaries."""

import os
import stat
from pathlib import Path


class SafetyError(ValueError):
    """Stop the affected unit; never turn damaged evidence into a publication."""


def directory(path):
    path = Path(path).absolute()
    # Reject symlinks in every existing component, including parent directories.
    for component in [*reversed(path.parents), path]:
        if component.is_symlink():
            raise SafetyError("symlink_directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SafetyError("state_directory_permissions")
    return path


def open_read(path):
    path = Path(path)
    for component in [*reversed(path.parents), path.parent]:
        if component.is_symlink():
            raise SafetyError("symlink_parent")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SafetyError("non_regular_file")
    return os.fdopen(fd, "rb")


def read(path, limit):
    with open_read(path) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise SafetyError("file_size_limit")
    return raw


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
