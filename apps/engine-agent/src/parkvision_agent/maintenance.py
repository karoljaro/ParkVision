"""Offline, archive-first retirement of permanently fenced spool quarantine.

The running Agent's flock prevents concurrent maintenance. No age-only deletion;
every affected parking needs a durable confirmed withdrawal and no local authority.
Command identities/checkpoints/observed markers are retained. Run artifacts are
never removed by this command.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import uuid
from .config import load
from .files import SafetyError, directory, sync_directory
from .spool import Spool


def compact(config_path, archive):
    config, _ = load(config_path)
    archive = directory(archive)
    state = Path(config['state']).absolute()
    if archive == state or state in archive.parents:
        raise SafetyError('archive_must_be_outside_state')
    spool = Spool(state)
    try:
        if spool.authorities():
            raise SafetyError('authority_retirement_unconfirmed')
        if spool.db.execute('SELECT count(*) FROM withdrawal WHERE confirmed=0').fetchone()[0]:
            raise SafetyError('withdrawal_retirement_unconfirmed')
        if spool.db.execute('SELECT count(*) FROM frozen f WHERE NOT EXISTS(SELECT 1 FROM withdrawal w WHERE w.parking=f.parking AND w.confirmed=1)').fetchone()[0]:
            raise SafetyError('quarantine_without_withdrawal_proof')
        count=spool.db.execute('SELECT count(*) FROM frozen').fetchone()[0]
        if not count:
            return {'retired_publications':0}
        file=archive/('spool-'+uuid.uuid4().hex+'.sqlite')
        fd=os.open(file,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        with sqlite3.connect(file) as copy:
            spool.db.backup(copy)
            if copy.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise SafetyError('archive_integrity')
            if copy.execute('SELECT count(*) FROM frozen').fetchone()[0]!=count:
                raise SafetyError('archive_incomplete')
        digest=sha256()
        with file.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):digest.update(block)
            os.fsync(stream.fileno())
        sync_directory(archive)
        proof={'schema_version':1,'archive_sha256':digest.hexdigest(),'retired_publications':count,'saved_at_utc':datetime.now(timezone.utc).isoformat()}
        manifest=file.with_suffix('.json')
        with manifest.open('x') as stream:
            json.dump(proof,stream);stream.flush();os.fsync(stream.fileno())
        os.chmod(manifest,0o600);sync_directory(archive)
        with spool.db:
            spool.db.execute('CREATE TABLE IF NOT EXISTS retirement(archive_sha256 TEXT PRIMARY KEY, publications INTEGER NOT NULL, saved_at_utc TEXT NOT NULL)')
            spool.db.execute('INSERT INTO retirement VALUES(?,?,?)',(proof['archive_sha256'],count,proof['saved_at_utc']))
            spool.db.execute('DELETE FROM frozen')
        # Space is returned only after the archive proof and logical retirement
        # committed. An interrupted VACUUM is recoverable by SQLite itself.
        spool.db.execute('VACUUM')
        return proof
    finally:
        spool.close()


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--archive-directory',type=Path,required=True)
    a=p.parse_args()
    print(json.dumps(compact(a.config,a.archive_directory)))

if __name__=='__main__':main()
