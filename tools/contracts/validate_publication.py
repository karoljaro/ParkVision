"""Audit an explicit current publication against its write-ahead journal (no ingest)."""

import argparse
import json
from pathlib import Path
import sys


def audit(snapshot_path, journal_path):
    from parkvision.publication import identity, read_document, validate_event

    snapshot = read_document(snapshot_path.read_bytes())
    target = identity(snapshot, allow_legacy=False)
    matched = None
    active_run = None
    seen_runs = set()
    expected = 0
    trailing = 0
    with journal_path.open('rb') as journal:
        for line in journal:
            if not line.endswith(b'\n'):
                # Current cannot be committed by an unterminated record.
                break
            event = read_document(line)
            item = validate_event(event)
            if item is None:
                if active_run is not None:
                    raise ValueError('Legacy entry after v2 publication')
                continue
            run, index = item
            if run != active_run:
                if run in seen_runs or index != 0:
                    raise ValueError('Invalid journal run transition')
                seen_runs.add(run)
                active_run, expected = run, 0
            if index != expected:
                raise ValueError('Nonconsecutive journal event_index')
            expected += 1
            if item == target:
                validate_event(event, snapshot, allow_legacy=False)
                matched = event
            elif matched is not None:
                trailing += 1
    if matched is None:
        raise ValueError('Current identity is absent from the durable journal')
    return dict(schema_version=2, publication=snapshot['publication'],
                matching_event=matched['event'], journal_ahead_events=trailing,
                evidence_freshness='not evaluated; identity never renews evidence')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine-src', type=Path, required=True)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--journal', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.engine_src))
    try:
        print(json.dumps(audit(args.snapshot,args.journal),ensure_ascii=False))
    except (OSError,ValueError,TypeError,KeyError) as error:
        parser.exit(1,f'Invalid publication: {error}\n')


if __name__ == '__main__':
    main()
