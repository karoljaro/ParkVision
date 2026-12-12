"""SQLite is a local spool, never the M2.2 ingest database.

FULL rollback-journal transactions persist frozen bytes before send; receipt
checkpoint and deletion are one durable commit. One process owns the private DB.
All entry points run off the asyncio thread, serialized by an internal lock.
"""

import fcntl
import os
import sqlite3
import threading
import json
from . import integration_pb2 as p
from .wire import parse
from hashlib import sha256
from .files import SafetyError, directory, sync_directory


class Spool:
    def __init__(self, path, *, per_parking=128 * 1024**2, total=512 * 1024**2):
        self.path = directory(path)
        self.lockfile = (self.path / "owner.lock").open("a+b")
        fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.guard = threading.RLock()
        self.per_parking, self.total = per_parking, total
        dbfile = self.path / "spool.sqlite"
        if dbfile.is_symlink():
            raise SafetyError("spool_symlink")
        self.db = sqlite3.connect(dbfile, check_same_thread=False)
        os.chmod(dbfile, 0o600)
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA busy_timeout=1000")
        self.db.execute(
            "PRAGMA max_page_count=126976"
        )  # 496MiB main, 16MiB reserve for bounded rollback journal
        if self.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SafetyError("spool_integrity")
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS frozen (seq INTEGER PRIMARY KEY, parking TEXT NOT NULL, session TEXT NOT NULL, wire BLOB NOT NULL, hash BLOB NOT NULL, receipt BLOB, receipt_hash BLOB, UNIQUE(parking,session,hash))"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS checkpoint (parking TEXT PRIMARY KEY, receipt BLOB NOT NULL, hash BLOB NOT NULL)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS withdrawal (parking TEXT PRIMARY KEY, wire BLOB NOT NULL, hash BLOB NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS authority (parking TEXT PRIMARY KEY, wire BLOB NOT NULL, run TEXT NOT NULL, hash BLOB NOT NULL)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS command (id TEXT PRIMARY KEY, hash BLOB NOT NULL, result BLOB, request BLOB, result_hash BLOB)"
            )
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(command)")}
        if not {"request", "result_hash"} <= columns:
            # Old completed results have no independent integrity proof. Do not
            # bless them by hashing/backfilling possibly corrupted bytes.
            if self.db.execute("SELECT count(*) FROM command").fetchone()[0]:
                raise SafetyError("unsupported_command_state")
            with self.db:
                for column in ["request", "result_hash"]:
                    if column not in columns:
                        self.db.execute(
                            "ALTER TABLE command ADD COLUMN " + column + " BLOB"
                        )
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS observed (parking TEXT PRIMARY KEY, data BLOB NOT NULL, hash BLOB NOT NULL)"
            )
        for parking, data, digest in self.db.execute(
            "SELECT parking,data,hash FROM observed"
        ):
            self._observation(parking, data, digest)
        for row in self.db.execute(
            "SELECT id,hash,result,request,result_hash FROM command"
        ):
            self._command(row)
        for name in ["checkpoint", "authority"]:
            if "hash" not in {
                row[1] for row in self.db.execute("PRAGMA table_info(" + name + ")")
            }:
                raise SafetyError("unsupported_spool_schema")
        sync_directory(self.path)
        for receipt, digest in self.db.execute(
            "SELECT receipt,receipt_hash FROM frozen"
        ):
            if (
                (receipt is None) != (digest is None)
                or receipt is not None
                and sha256(receipt).digest() != digest
            ):
                raise SafetyError("stored_receipt_hash")
        for receipt, digest in self.db.execute("SELECT receipt,hash FROM checkpoint"):
            if sha256(receipt).digest() != digest:
                raise SafetyError("checkpoint_hash")
        for wire, run, digest in self.db.execute("SELECT wire,run,hash FROM authority"):
            if sha256(wire + run.encode()).digest() != digest:
                raise SafetyError("authority_hash")
        for wire, digest in self.db.execute(
            "SELECT wire,hash FROM frozen UNION ALL SELECT wire,hash FROM withdrawal"
        ):
            if sha256(wire).digest() != digest:
                raise SafetyError("spool_hash")

    def authority(self, parking, wire, run=""):
        with self.guard, self.db:
            self.db.execute(
                "INSERT INTO authority VALUES(?,?,?,?) ON CONFLICT(parking) DO UPDATE SET wire=excluded.wire,run=excluded.run,hash=excluded.hash",
                (parking, wire, run, sha256(wire + run.encode()).digest()),
            )

    def authorities(self):
        with self.guard:
            return self.db.execute("SELECT parking,wire,run FROM authority").fetchall()

    def clear_authority(self, parking):
        with self.guard, self.db:
            self.db.execute("DELETE FROM authority WHERE parking=?", (parking,))

    def _insert(self, parking, session, wire):
        digest = sha256(wire).digest()
        row = self.db.execute(
            "SELECT seq FROM frozen WHERE parking=? AND session=? AND hash=?",
            (parking, session, digest),
        ).fetchone()
        if row:
            return row[0]
        count, size = self.db.execute(
            "SELECT count(*),coalesce(sum(length(wire)),0) FROM frozen WHERE parking=?",
            (parking,),
        ).fetchone()
        total = self.db.execute(
            "SELECT coalesce(sum(length(wire)),0) FROM frozen"
        ).fetchone()[0]
        if (
            count >= 1024
            or size + len(wire) > self.per_parking
            or total + len(wire) > self.total
        ):
            raise SafetyError("spool_quota")
        return self.db.execute(
            "INSERT INTO frozen(parking,session,wire,hash) VALUES(?,?,?,?)",
            (parking, session, wire, digest),
        ).lastrowid

    def put(self, parking, session, wire):
        with self.guard, self.db:
            return self._insert(parking, session, wire)

    @staticmethod
    def _observation(parking, data, digest):
        if sha256(data).digest() != digest:
            raise SafetyError("observation_hash")
        values = json.loads(data)
        if len(values) != 6 or values[0] != parking:
            raise SafetyError("observation_scope")
        return values

    def capture(self, parking, session, run, index, source_hash, make_wire):
        """Freeze at most once per observed identity, even after ACK/delete.

        The callback is never invoked for a repeated identity. Reader advancement,
        frozen bytes and the durable observation marker are reconciled before a
        reconnect can consume another candidate. Only one bounded marker/parking.
        """
        with self.guard, self.db:
            row = self.db.execute(
                "SELECT data,hash FROM observed WHERE parking=?", (parking,)
            ).fetchone()
            if row:
                previous = self._observation(parking, *row)
                if previous[1] == session:
                    if previous[2] != run or index < int(previous[3]):
                        raise SafetyError("observed_identity_rollback")
                    if index == int(previous[3]):
                        if previous[4] != source_hash.hex():
                            raise SafetyError("observed_source_changed")
                        return False
            elif self.db.execute("SELECT count(*) FROM observed").fetchone()[0] >= 128:
                raise SafetyError("observation_quota")
            wire = make_wire()
            self._insert(parking, session, wire)
            data = json.dumps(
                [
                    parking,
                    session,
                    run,
                    str(index),
                    source_hash.hex(),
                    sha256(wire).hexdigest(),
                ],
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode()
            self.db.execute(
                "INSERT INTO observed VALUES(?,?,?) ON CONFLICT(parking) DO UPDATE SET data=excluded.data,hash=excluded.hash",
                (parking, data, sha256(data).digest()),
            )
            return True

    def pending(self, parking, session, limit=4):
        with self.guard:
            rows = self.db.execute(
                "SELECT seq,wire,hash FROM frozen WHERE parking=? AND session=? AND receipt IS NULL ORDER BY seq LIMIT ?",
                (parking, session, limit),
            ).fetchall()
            for _, wire, digest in rows:
                if sha256(wire).digest() != digest:
                    raise SafetyError("spool_hash")
            return rows

    def ack(self, seq, digest, receipt):
        with self.guard:
            with self.db:
                row = self.db.execute(
                    "SELECT parking,session,hash FROM frozen WHERE seq=?", (seq,)
                ).fetchone()
                if row is None or row[2] != digest:
                    raise SafetyError("checkpoint_mismatch")
                self.db.execute(
                    "UPDATE frozen SET receipt=?,receipt_hash=? WHERE seq=?",
                    (receipt, sha256(receipt).digest(), seq),
                )
            # Commit each contiguous checkpoint/delete separately: bounded
            # rollback journal even after many out-of-order receipts.
            while True:
                first = self.db.execute(
                    "SELECT seq,receipt,receipt_hash FROM frozen WHERE parking=? AND session=? ORDER BY seq LIMIT 1",
                    row[:2],
                ).fetchone()
                if first is None or first[1] is None:
                    break
                if sha256(first[1]).digest() != first[2]:
                    raise SafetyError("stored_receipt_hash")
                with self.db:
                    self.db.execute(
                        "INSERT INTO checkpoint VALUES(?,?,?) ON CONFLICT(parking) DO UPDATE SET receipt=excluded.receipt,hash=excluded.hash",
                        (row[0], first[1], sha256(first[1]).digest()),
                    )
                    self.db.execute("DELETE FROM frozen WHERE seq=?", (first[0],))

    def withdrawal(self, parking, wire=None):
        with self.guard, self.db:
            if wire is not None:
                digest = sha256(wire).digest()
                self.db.execute(
                    "INSERT INTO withdrawal VALUES(?,?,?,0) ON CONFLICT(parking) DO UPDATE SET wire=excluded.wire,hash=excluded.hash,confirmed=0",
                    (parking, wire, digest),
                )
            return self.db.execute(
                "SELECT wire,hash,confirmed FROM withdrawal WHERE parking=?", (parking,)
            ).fetchone()

    def confirm_withdrawal(self, parking, digest):
        with self.guard, self.db:
            result = self.db.execute(
                "UPDATE withdrawal SET confirmed=1 WHERE parking=? AND hash=?",
                (parking, digest),
            )
            if result.rowcount != 1:
                raise SafetyError("withdrawal_checkpoint")

    @staticmethod
    def command_result(command, wire):
        result = parse(p.CommandResult, wire)
        if (result.command_id, result.parking_id, result.fencing_generation) != (
            command.command_id,
            command.parking_id,
            command.fencing_generation,
        ) or result.status not in {"APPLIED", "FAILED", "REJECTED"}:
            raise SafetyError("command_result_scope_status")
        return result

    @classmethod
    def _command(cls, row):
        command_id, digest, result, request, result_hash = row
        if request is None or sha256(request).digest() != digest:
            raise SafetyError("command_request_hash")
        command = parse(p.Command, request)
        if command.command_id != command_id:
            raise SafetyError("command_request_identity")
        if (result is None) != (result_hash is None):
            raise SafetyError("command_result_hash")
        if result is not None:
            if sha256(digest + result).digest() != result_hash:
                raise SafetyError("command_result_hash")
            cls.command_result(command, result)
        return result

    def begin_command(self, command_id, wire):
        digest = sha256(wire).digest()
        request = parse(p.Command, wire)
        if request.command_id != command_id:
            raise SafetyError("command_request_identity")
        with self.guard, self.db:
            row = self.db.execute(
                "SELECT id,hash,result,request,result_hash FROM command WHERE id=?",
                (command_id,),
            ).fetchone()
            if row:
                result = self._command(row)
                if row[1] != digest:
                    raise SafetyError("command_conflict")
                return False, result
            if self.db.execute("SELECT count(*) FROM command").fetchone()[0] >= 4096:
                raise SafetyError("command_quota")
            self.db.execute(
                "INSERT INTO command(id,hash,request) VALUES(?,?,?)",
                (command_id, digest, wire),
            )
            return True, None

    def finish_command(self, command_id, result):
        with self.guard, self.db:
            row = self.db.execute(
                "SELECT id,hash,result,request,result_hash FROM command WHERE id=?",
                (command_id,),
            ).fetchone()
            if row is None:
                raise SafetyError("unknown_command_result")
            self._command(row)
            self.command_result(parse(p.Command, row[3]), result)
            if row[2] is not None:
                if result != row[2]:
                    raise SafetyError("command_result_conflict")
                return
            self.db.execute(
                "UPDATE command SET result=?,result_hash=? WHERE id=?",
                (result, sha256(row[1] + result).digest(), command_id),
            )

    def diagnostics(self):
        with self.guard:
            pending, size = self.db.execute("SELECT count(*),coalesce(sum(length(wire)),0) FROM frozen").fetchone()
            commands, incomplete = self.db.execute("SELECT count(*),coalesce(sum(result IS NULL),0) FROM command").fetchone()
            return {"pending_publications": pending, "pending_bytes": size,
                    "commands": commands, "incomplete_commands": incomplete,
                    "pending_withdrawals": self.db.execute("SELECT count(*) FROM withdrawal WHERE confirmed=0").fetchone()[0],
                    "allocated_bytes": self.db.execute("PRAGMA page_count").fetchone()[0] * self.db.execute("PRAGMA page_size").fetchone()[0],
                    "quota_bytes": self.total, "command_quota": 4096}

    def close(self):
        with self.guard:
            self.db.close()
            self.lockfile.close()
