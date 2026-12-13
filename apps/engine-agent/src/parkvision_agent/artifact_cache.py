"""Shared logical-byte budget for immutable deployment files and staging."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import fcntl
import os
import re
import stat
import uuid

from .files import SafetyError, directory, read, sync_directory

CACHE_LIMIT = 256 * 1024**2


@contextmanager
def locked_cache(state, package_sha256):
    root = directory(Path(state) / "deployments")
    # The persistent zero-byte lock lives in the same private cache. Separate open
    # descriptions serialize both threads and processes; process death releases it.
    fd = os.open(root / ".cache.lock",
                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SafetyError("configuration_cache_lock")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield ArtifactCache(root, package_sha256)
    finally:
        os.close(fd)


class ArtifactCache:
    def __init__(self, root, package_sha256):
        self.root = root
        self.target = root / package_sha256.hex()
        self.staging = root / ".staging"
        self.files = {}
        self.additional = 0
        if self.staging.exists():
            directory(self.staging)
            # This reserved namespace is never referenced by a published manifest.
            # No cooperative writer can still own these files while we hold the lock.
            removed = False
            for path in self.staging.iterdir():
                if re.fullmatch(r"[0-9a-f]{32}\.tmp", path.name):
                    if not stat.S_ISREG(path.lstat().st_mode):
                        raise SafetyError("configuration_cache_entry")
                    path.unlink()
                    removed = True
            if removed:
                sync_directory(self.staging)
        self.used = 0
        for path in root.rglob("*"):
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                # Logical lengths count sparse files and leftover staging too.
                self.used += info.st_size
            elif not stat.S_ISDIR(info.st_mode):
                raise SafetyError("configuration_cache_entry")
        if self.used > CACHE_LIMIT:
            raise SafetyError("configuration_artifact_quota")

    def plan(self, name, raw):
        path = self.target / name
        if path in self.files:
            if self.files[path] != raw:
                raise SafetyError("configuration_artifact_changed")
        elif path.exists():
            if read(path, 16 * 1024**2) != raw:
                raise SafetyError("configuration_artifact_changed")
        else:
            self.additional += len(raw)
            if self.used + self.additional > CACHE_LIMIT:
                raise SafetyError("configuration_artifact_quota")
            self.files[path] = raw
        return {"path": str(path), "sha256": sha256(raw).hexdigest()}

    def commit(self):
        # The complete plan fits before the first write. Each temporary file
        # replaces its reserved final bytes by rename, never a second full copy.
        for path, raw in self.files.items():
            directory(path.parent)
            directory(self.staging)
            temporary = self.staging / (uuid.uuid4().hex + ".tmp")
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
                sync_directory(path.parent)
                sync_directory(self.staging)
            finally:
                if temporary.exists():
                    temporary.unlink()
