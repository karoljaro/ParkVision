"""Atomic publication identity, crash boundaries and precision regression tests."""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from parkvision.capture.occupancy_output import LiveOutput
from parkvision.publication import MAX_EVENT_INDEX, event_index, identify, identity, validate_event

RUN = 'a' * 32


def publication(index=0, run=RUN):
    s = identify(dict(schema_version=1, kind='parkvision_multi_camera', run_id=run,
                      as_of='2000-01-01T00:00:00+00:00', slots=[], confirmed_free=0), index)
    return dict(schema_version=2, event='heartbeat', event_index=str(index), camera=None, snapshot=s), s


def current(path):
    return json.loads((path / 'snapshot.json').read_bytes())


def history(path):
    return [json.loads(line) for line in (path / 'events.jsonl').read_bytes().splitlines()]


def test_identical_state_publications_have_distinct_atomic_identity(tmp_path):
    with LiveOutput(tmp_path) as writer:
        for i in range(3):
            e, s = publication(i)
            writer.publish(e, s)
            assert identity(current(tmp_path)) == (RUN, i)
            assert history(tmp_path)[-1]['snapshot'] == current(tmp_path)
    assert len({json.dumps(e['snapshot']) for e in history(tmp_path)}) == 3
    evidence = [dict(e['snapshot']) for e in history(tmp_path)]
    for s in evidence:
        del s['publication']
    assert evidence[0] == evidence[1] == evidence[2]


@pytest.mark.parametrize('boundary,committed,journal_count', [(1,0,1),(2,0,2),(3,1,2)])
def test_interruption_boundaries_and_new_run_recovery(tmp_path, boundary, committed, journal_count):
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication())
        calls = 0
        def guard():
            nonlocal calls
            calls += 1
            if calls == boundary:
                raise OSError('injected stop')
        with pytest.raises(OSError, match='injected stop'):
            writer.publish(*publication(1), check_current=guard)
        assert identity(current(tmp_path)) == (RUN, committed)
        assert len(history(tmp_path)) == journal_count
        with pytest.raises(ValueError, match='restart'):
            writer.publish(*publication(1))
    with LiveOutput(tmp_path) as restarted:
        with pytest.raises(ValueError, match='new run_id'):
            restarted.publish(*publication())
        restarted.publish(*publication(run='b'*32))
    assert identity(current(tmp_path)) == ('b'*32, 0)


@pytest.mark.parametrize('boundary', ['before_append','after_append','after_replace'])
def test_real_process_exit_preserves_explicit_last_replace(tmp_path, boundary):
    code = '''
import json,os,sys
from pathlib import Path
from parkvision.capture.occupancy_output import LiveOutput
from parkvision.publication import identify
p=Path(sys.argv[1]);boundary=sys.argv[2]
def pair(i):
 s=identify(dict(schema_version=1,kind='parkvision_multi_camera',run_id='a'*32),i)
 return dict(schema_version=2,event='heartbeat',event_index=str(i),snapshot=s),s
with LiveOutput(p) as w:
 w.publish(*pair(0))
 if boundary=='after_replace':
  import parkvision.capture.occupancy_output as output
  output._sync_directory=lambda _:os._exit(73)
 calls=[0]
 def guard():
  calls[0]+=1
  if calls[0]==(1 if boundary=='before_append' else 2):os._exit(73)
 w.publish(*pair(1),check_current=None if boundary=='after_replace' else guard)
'''
    result = subprocess.run([sys.executable, '-B', '-c', code, str(tmp_path), boundary], env=os.environ.copy())
    assert result.returncode == 73
    expected = 1 if boundary == 'after_replace' else 0
    assert identity(current(tmp_path)) == (RUN, expected)
    assert len(history(tmp_path)) == (1 if boundary == 'before_append' else 2)
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication(run='c'*32))
    assert identity(current(tmp_path)) == ('c'*32, 0)


@pytest.mark.parametrize('boundary', ['staging','snapshot_fsync','journal_write','journal_fsync','replace','directory_fsync'])
def test_write_failures_never_reuse_identity(tmp_path, monkeypatch, boundary):
    import parkvision.capture.occupancy_output as output
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication())
        with monkeypatch.context() as patch:
            def fail(*args, **kwargs):
                raise OSError('injected write failure')
            if boundary == 'staging':
                patch.setattr(output.tempfile, 'NamedTemporaryFile', fail)
            elif boundary == 'replace':
                patch.setattr(output.os, 'replace', fail)
            elif boundary == 'directory_fsync':
                patch.setattr(output, '_sync_directory', fail)
            elif boundary == 'journal_write':
                original = writer._journal
                class Partial:
                    def __getattr__(self, name): return getattr(original, name)
                    def write(self, data):
                        original.write(data[:12]); fail()
                writer._journal = Partial()
            else:
                real = output.os.fsync
                def sync(fd):
                    if (fd == writer._journal.fileno()) == (boundary == 'journal_fsync'):
                        fail()
                    real(fd)
                patch.setattr(output.os, 'fsync', sync)
            with pytest.raises(OSError, match='injected write failure'):
                writer.publish(*publication(1))
        assert identity(current(tmp_path)) == (RUN, int(boundary == 'directory_fsync'))
        assert len(history(tmp_path)) == (2 if boundary in {'replace','directory_fsync'} else 1)
        with pytest.raises(ValueError, match='restart'):
            writer.publish(*publication(1))
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication(run='b'*32))
    assert identity(current(tmp_path)) == ('b'*32, 0)
    assert not list(tmp_path.glob('.snapshot.*.tmp'))


@pytest.mark.parametrize('index', [0,2**53-1,2**53,2**53+1,MAX_EVENT_INDEX])
def test_uint64_round_trip(index):
    e, s = publication(index)
    assert validate_event(json.loads(json.dumps(e)), json.loads(json.dumps(s))) == (RUN,index)
    assert e['event_index'] == s['publication']['event_index'] == str(index)


@pytest.mark.parametrize('value', [None,True,0,-1,'','01','-1','+1','1.0','1e3',' 1','1\n','١',str(2**64),'9'*100])
def test_invalid_index_rejected(value):
    with pytest.raises(ValueError): event_index(value)


@pytest.mark.parametrize('index', [True,-1,2**64])
def test_identity_allocation_rejects_exhaustion(index):
    with pytest.raises(ValueError): publication(index)


@pytest.mark.parametrize('mutation', [
    lambda e,s: e.update(event_index='1'),
    lambda e,s: s['publication'].update(run_id='b'*32),
    lambda e,s: s['publication'].update(extra='x'),
    lambda e,s: s.update(schema_version=3),
    lambda e,s: s.update(schema_version=True),
    lambda e,s: e.update(schema_version=1),
    lambda e,s: s.pop('publication'),
    lambda e,s: s.update(kind='unknown'),
])
def test_invalid_or_conflicting_publication_rejects_before_append(tmp_path, mutation):
    e,s = publication()
    mutation(e,s)
    with LiveOutput(tmp_path) as writer, pytest.raises(ValueError):
        writer.publish(e,s)
    assert not (tmp_path/'snapshot.json').exists()
    assert (tmp_path/'events.jsonl').read_bytes() == b''


def test_equal_identity_with_different_payload_is_rejected(tmp_path):
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication())
        e,s = publication()
        s['confirmed_free'] = 1
        with pytest.raises(ValueError,match='Nonconsecutive'):
            writer.publish(e,s)
        e,s = publication(1)
        other = copy.deepcopy(s); other['confirmed_free']=1
        with pytest.raises(ValueError,match='Conflicting journal snapshot'):
            writer.publish(e,other)
    assert identity(current(tmp_path)) == (RUN,0)


def test_historical_v1_has_no_identity_and_is_read_only(tmp_path):
    old = dict(schema_version=1,kind='parkvision_multi_camera',run_id='historical')
    e = dict(schema_version=1,event='heartbeat',event_index=0,snapshot=old)
    assert identity(old) is None
    assert validate_event(e) is None
    (tmp_path/'events.jsonl').write_text(json.dumps(e)+'\n')
    (tmp_path/'snapshot.json').write_text(json.dumps(old))
    with LiveOutput(tmp_path) as writer:
        with pytest.raises(ValueError,match='schema'):
            writer.publish(e,old)
        writer.publish(*publication())
    assert history(tmp_path)[0] == e
    with pytest.raises(ValueError): identity({**old,'publication':{'event_index':'0'}})


def test_republication_does_not_change_evidence_deadline_or_revive_expired_view(tmp_path):
    from test_view_expiry_regression import setup,at
    registry,stream,old = setup()
    with LiveOutput(tmp_path) as writer:
        for i in range(3):
            raw = registry.snapshot(at(2))
            raw.update(kind='parkvision_multi_camera',run_id=RUN)
            s=identify(raw,i)
            writer.publish(dict(schema_version=2,event='heartbeat',event_index=str(i),snapshot=s),s)
        deadlines=[e['snapshot']['slots'] for e in history(tmp_path)]
        assert deadlines[0] == deadlines[1] == deadlines[2]
        # Even another publication does not create an observation or remove the watermark.
        expired=registry.snapshot(at(4));expired.update(kind='parkvision_multi_camera',run_id=RUN)
        s=identify(expired,3)
        writer.publish(dict(schema_version=2,event='heartbeat',event_index='3',snapshot=s),s)
        assert current(tmp_path)['confirmed_free']==0
    with pytest.raises(ValueError,match='Regressing'):
        registry.observe(stream,[old],bundle_sequence=1,view_status='verified',view_valid_until=at(6),at=at(4))
    assert registry.snapshot(at(4))['confirmed_free']==0


def test_audit_matches_explicit_current_not_latest_appended(tmp_path):
    from tools.contracts.validate_publication import audit
    with LiveOutput(tmp_path) as writer:
        writer.publish(*publication())
        calls=0
        def guard():
            nonlocal calls
            calls+=1
            if calls==2:raise OSError('stop')
        with pytest.raises(OSError):writer.publish(*publication(1),check_current=guard)
    result=audit(tmp_path/'snapshot.json',tmp_path/'events.jsonl')
    assert result['publication']['event_index']=='0'
    assert result['journal_ahead_events']==1
    assert 'not evaluated' in result['evidence_freshness']
    event=history(tmp_path)[0];event['snapshot']['confirmed_free']=1
    (tmp_path/'events.jsonl').write_text(json.dumps(event)+'\n')
    with pytest.raises(ValueError,match='Conflicting journal snapshot'):
        audit(tmp_path/'snapshot.json',tmp_path/'events.jsonl')


@pytest.mark.parametrize('bad', [b'{"schema_version":2,"schema_version":1}\n', b'{"snapshot":null}\n', b'[]\n', b'{"bad":NaN}\n'])
def test_invalid_history_cannot_be_bypassed_by_a_second_attempt(tmp_path,bad):
    (tmp_path/'events.jsonl').write_bytes(bad)
    with LiveOutput(tmp_path) as writer:
        for _ in range(2):
            with pytest.raises(ValueError):writer.publish(*publication())
    assert (tmp_path/'events.jsonl').read_bytes()==bad
    assert not (tmp_path/'snapshot.json').exists()


def test_nonconsecutive_or_reused_run_in_history_is_rejected(tmp_path):
    first,_=publication()
    second,_=publication(2)
    (tmp_path/'events.jsonl').write_text(json.dumps(first)+'\n'+json.dumps(second)+'\n')
    with LiveOutput(tmp_path) as writer,pytest.raises(ValueError,match='Nonconsecutive'):
        writer.publish(*publication(run='b'*32))


def test_torn_v2_journal_repair_retains_identity_without_guessing_commit(tmp_path):
    with LiveOutput(tmp_path) as writer:writer.publish(*publication())
    before=current(tmp_path)
    with (tmp_path/'events.jsonl').open('ab') as log:log.write(b'{"schema_version":2,"event_index":"1"')
    with LiveOutput(tmp_path) as writer:writer.publish(*publication(run='b'*32))
    assert history(tmp_path)[0]['snapshot']==before
    assert len(history(tmp_path))==2
    assert identity(current(tmp_path))==('b'*32,0)


def test_routing_validates_v2_identity_before_consuming_rows():
    from test_multicamera import fixture_map,ORIGIN
    from test_spatial import graph_for
    from parkvision.spatial.routing import route_to_available
    spatial=fixture_map();graph=graph_for(spatial)
    raw=dict(schema_version=1,kind='parkvision_multi_camera',run_id=RUN,
             map_id=spatial['id'],map_revision=spatial['revision'],as_of=ORIGIN.isoformat(),slots=[])
    s=identify(raw,0)
    assert route_to_available(graph,spatial,'entry',s,at=ORIGIN)['status']=='no_available_slot'
    s['publication']['event_index']='01'
    with pytest.raises(ValueError):route_to_available(graph,spatial,'entry',s,at=ORIGIN)


def test_journal_snapshot_equality_preserves_json_types(tmp_path):
    e,s=publication()
    e['snapshot']=copy.deepcopy(s)
    e['snapshot']['confirmed_free']=False
    with LiveOutput(tmp_path) as writer,pytest.raises(ValueError,match='Conflicting journal snapshot'):
        writer.publish(e,s)
