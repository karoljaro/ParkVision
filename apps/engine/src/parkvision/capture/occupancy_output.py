"""Single-writer occupancy journal and atomic current snapshot."""

import fcntl
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from ..demonstration_snapshot import MAX_SNAPSHOT_BYTES
from ..publication import PUBLICATION_KINDS, identity, read_document, validate_event


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _repair_tail(stream):
    """Keep completed records and recover at most the last unterminated line."""
    size = stream.seek(0, os.SEEK_END)
    if not size:
        return
    stream.seek(-1, os.SEEK_END)
    if stream.read(1) == b"\n":
        return

    end = size
    boundary = 0
    while end:
        start = max(0, end - 65536)
        stream.seek(start)
        index = stream.read(end - start).rfind(b"\n")
        if index >= 0:
            boundary = start + index + 1
            break
        end = start

    stream.seek(boundary)
    try:
        complete = isinstance(json.loads(stream.read()), dict)
    except UnicodeDecodeError, json.JSONDecodeError:
        complete = False
    if complete:
        stream.write(b"\n")
    else:
        stream.truncate(boundary)
    os.fsync(stream.fileno())


class LiveOutput:
    """Own a directory while publishing. Each restart leaves the journal intact.

    A journal event is synced before the corresponding snapshot is replaced.
    An interrupted publish can leave a newer journal event and an older snapshot,
    but readers of the snapshot always see a complete JSON document.
    """

    snapshot_name = "snapshot.json"
    journal_name = "events.jsonl"
    journal_mode = "a+b"
    max_snapshot_bytes = None

    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self._resources = ExitStack()
        self._seen_runs = None
        self._active_run = None
        self._next_index = 0
        self._failed = False
        try:
            self._lock = self._resources.enter_context(
                (directory / ".live-occupancy.lock").open("a+b")
            )
            try:
                fcntl.flock(self._lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise BlockingIOError(
                    f"Another live runner owns output directory: {directory}"
                ) from error
            self._open_journal()
        except BaseException:
            self._resources.close()
            raise

    def _open_journal(self):
        journal_path = self.directory / self.journal_name
        if journal_path.parent != self.directory:
            journal_path.parent.mkdir(exist_ok=True)
        self._journal = self._resources.enter_context(
            journal_path.open(self.journal_mode, buffering=0)
        )
        _repair_tail(self._journal)
        if journal_path.parent != self.directory:
            _sync_directory(journal_path.parent)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def close(self) -> None:
        self._resources.close()

    def _append(self, data: bytes) -> None:
        offset = self._journal.seek(0, os.SEEK_END)
        pending = memoryview(data)
        try:
            while pending:
                written = self._journal.write(pending)
                if not written:
                    raise OSError("Could not append to the live occupancy journal")
                pending = pending[written:]
            os.fsync(self._journal.fileno())
        except OSError:
            self._journal.truncate(offset)
            raise

    def _check_publication(self, event, snapshot):
        if not isinstance(event, dict) or not isinstance(snapshot, dict):
            raise ValueError("Expected publication objects")
        embedded = event.get("snapshot")
        runtime = (
            snapshot.get("kind") in PUBLICATION_KINDS
            or (isinstance(embedded, dict) and embedded.get("kind") in PUBLICATION_KINDS)
            or "publication" in snapshot
            or snapshot.get("schema_version", 1) != 1
        )
        if self._failed:
            raise ValueError("Publication writer failed; restart with a new run_id")
        if not runtime:
            if self._active_run is not None:
                raise ValueError("Cannot replace an identified publication with an untyped snapshot")
            return None
        run, index = validate_event(event, snapshot, allow_legacy=False)
        if self._seen_runs is None:
            seen = set()
            active, expected = None, 0
            self._journal.seek(0)
            for line in self._journal:
                record = read_document(line)
                # The validator must decide whether this is supported legacy or
                # v2. Filtering by kind first would silently skip corrupt records.
                previous = validate_event(record)
                if previous is not None:
                    old_run, old_index = previous
                    if old_run != active:
                        if old_run in seen or old_index != 0:
                            raise ValueError("Invalid journal run transition")
                        seen.add(old_run)
                        active, expected = old_run, 0
                    if old_index != expected:
                        raise ValueError("Nonconsecutive journal event_index")
                    expected += 1
                elif active is not None:
                    raise ValueError("Legacy record after v2 publication")
            # Also refuse reuse if the journal was externally lost/rotated.
            current = self.directory / self.snapshot_name
            if current.exists():
                old = read_document(current.read_bytes())
                previous = identity(old)
                if previous is not None:
                    seen.add(previous[0])
            self._seen_runs = seen
        if run != self._active_run:
            if run in self._seen_runs or index != 0:
                raise ValueError("A new writer/run requires a new run_id and event_index zero")
        elif index != self._next_index:
            raise ValueError("Nonconsecutive publication event_index")
        return run, index

    def publish(self, event: dict, snapshot: dict, *, check_current=None) -> None:
        """Commit a snapshot, with optional guards at the filesystem boundaries."""
        if self._journal.closed:
            raise ValueError("Live output is closed")
        publication = self._check_publication(event, snapshot)
        record = json.dumps(
            event, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        current = (
            json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        ).encode("utf-8")
        if (
            self.max_snapshot_bytes is not None
            and len(current) > self.max_snapshot_bytes
        ):
            raise ValueError("Snapshot exceeds the presentation size limit")
        staged = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self.directory, prefix=".snapshot.", suffix=".tmp", delete=False
            ) as stream:
                staged = Path(stream.name)
                stream.write(current)
                stream.flush()
                os.fsync(stream.fileno())
            if check_current is not None:
                check_current()
            self._append((record + "\n").encode("utf-8"))
            if publication is not None:
                self._active_run, index = publication
                self._seen_runs.add(self._active_run)
                self._next_index = index + 1
            if check_current is not None:
                check_current()
            os.replace(staged, self.directory / self.snapshot_name)
            _sync_directory(self.directory)
            if check_current is not None:
                check_current()
        except BaseException:
            if publication is not None:
                # The caller cannot know whether append/replace became durable.
                # Never reuse the same identity for an error/terminal retry.
                self._failed = True
            raise
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


class DemonstrationOutput(LiveOutput):
    """Publish a current snapshot and one immutable history per completed run."""

    snapshot_name = "demonstration.json"
    journal_mode = "x+b"
    max_snapshot_bytes = MAX_SNAPSHOT_BYTES

    def __init__(self, directory: Path, run_id: str):
        if UUID(run_id).hex != run_id:
            raise ValueError("Expected a hexadecimal demonstration run ID")
        self.journal_name = f"demonstration-runs/{run_id}.jsonl"
        super().__init__(directory)

    def _open_journal(self):
        try:
            super()._open_journal()
        except BaseException as error:
            self.withdraw_snapshot(f"Cannot initialize demonstration journal: {error}")
            raise

    def withdraw_snapshot(self, failure: str) -> None:
        """Withdraw the demo snapshot under the same lock as publication."""
        if self._lock.closed:
            raise ValueError("Demonstration output is closed")
        try:
            try:
                (self.directory / self.snapshot_name).unlink()
            except FileNotFoundError:
                return
            _sync_directory(self.directory)
        except OSError as error:
            raise OSError(
                f"{failure}. Cannot withdraw demonstration snapshot: {error}. "
                "Any previous publication remains subject to the dashboard TTL."
            ) from error
