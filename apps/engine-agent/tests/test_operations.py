import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from parkvision_agent.operations import write_status
from parkvision_agent.spool import Spool

class OperationsTests(unittest.TestCase):
    def test_diagnostics_do_not_serialize_secrets_or_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            spool = Spool(d)
            try:
                spool.put('parking', 'session', b'secret-frozen-envelope')
                agent=SimpleNamespace(config={'state':d,'private_key':'SECRET'},spool=spool,runners={})
                write_status(agent)
                raw=(Path(d)/'diagnostics.json').read_text()
                self.assertNotIn('secret',raw.lower());self.assertNotIn('PRIVATE',raw)
                doc=json.loads(raw);self.assertEqual(1,doc['spool']['pending_publications']);self.assertGreater(doc['spool']['pending_bytes'],0)
                self.assertEqual(0,doc['spool']['pending_withdrawals']);self.assertEqual([],doc['units'])
            finally:spool.close()

class ReceiptRaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_pending_query_does_not_resend_acknowledged_row(self):
        import asyncio
        import time
        from hashlib import sha256
        from parkvision_agent.transport import Publication
        from parkvision_agent import integration_pb2 as p
        with tempfile.TemporaryDirectory() as d:
            spool=Spool(d)
            wire=p.PublicationEnvelope(installation_epoch='epoch',parking_id='parking',fencing_generation=1,lease_id='lease',run_id='run',event_index=0,source_class=p.DEMONSTRATION).SerializeToString()
            digest=sha256(wire).digest();seq=spool.put('parking','session',wire)
            original=spool.pending;cached=original('parking','session');calls=0
            def pending(*args):
                nonlocal calls
                calls+=1
                # Deterministic stale DB-query result after receive() has fsynced
                # ACK and removed the row/in-flight key.
                return cached if calls<=2 else original(*args)
            spool.pending=pending
            pub=Publication({'installation_epoch':'epoch'},SimpleNamespace(parking='parking'),None,spool)
            pub.deadline=time.monotonic()+10
            pub.grant=p.SessionGrant(agent_session_id='session',fencing_generation=1,lease_id='lease',max_inflight_messages=4,max_inflight_bytes=16*1024**2)
            replies=asyncio.Queue();writes=[]
            async def write(frame):
                writes.append(frame)
                await replies.put(p.BackendFrame(receipt=p.Receipt(installation_epoch='epoch',parking_id='parking',fencing_generation=1,run_id='run',event_index=0,envelope_sha256=digest,disposition=p.ACCEPTED,commit_sequence=1)))
            pub.write=write;pub.call=SimpleNamespace(read=replies.get)
            tasks=[asyncio.create_task(pub.receive()),asyncio.create_task(pub.send_pending())]
            try:
                await asyncio.sleep(.15)
                self.assertEqual(1,len(writes))
                self.assertFalse(any(t.done() for t in tasks))
                self.assertEqual([],original('parking','session'))
                self.assertEqual(1,spool.db.execute('SELECT count(*) FROM checkpoint').fetchone()[0])
            finally:
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True);spool.close()

class MaintenanceTests(unittest.TestCase):
    def test_quarantine_requires_withdrawal_and_archive_before_retirement(self):
        from hashlib import sha256
        from unittest.mock import patch
        from parkvision_agent.maintenance import compact
        from parkvision_agent.files import SafetyError
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)/'state';archive=Path(d)/'archive';spool=Spool(state)
            spool.put('parking','old-session',b'exact-unacknowledged-envelope');spool.close()
            with patch('parkvision_agent.maintenance.load',return_value=({'state':str(state)},[])):
                with self.assertRaises(SafetyError):compact(Path('ignored'),archive)
                spool=Spool(state);spool.withdrawal('parking',b'exact-withdrawal');spool.confirm_withdrawal('parking',sha256(b'exact-withdrawal').digest());spool.close()
                proof=compact(Path('ignored'),archive);self.assertEqual(1,proof['retired_publications'])
                file=next(archive.glob('*.sqlite'))
                self.assertEqual(proof['archive_sha256'],sha256(file.read_bytes()).hexdigest())
                with sqlite3.connect(file) as db:self.assertEqual(b'exact-unacknowledged-envelope',db.execute('SELECT wire FROM frozen').fetchone()[0])
                spool=Spool(state)
                try:
                    self.assertEqual(0,spool.diagnostics()['pending_publications']);self.assertEqual(1,spool.db.execute('SELECT count(*) FROM retirement').fetchone()[0]);self.assertEqual(1,spool.db.execute('SELECT confirmed FROM withdrawal').fetchone()[0])
                finally:spool.close()

class LiveReceiptRaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_acknowledged_row_does_not_block_fresh_live_row(self):
        import asyncio
        import time
        from datetime import datetime, timezone, timedelta
        from hashlib import sha256
        from parkvision_agent.transport import Publication
        from parkvision_agent import integration_pb2 as p
        with tempfile.TemporaryDirectory() as d:
            spool=Spool(d)
            def envelope(index, age):
                return p.PublicationEnvelope(installation_epoch='epoch',parking_id='parking',fencing_generation=1,lease_id='lease',run_id='run',event_index=index,source_class=p.LIVE,snapshot_utf8=json.dumps({'published_at':(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat()}).encode()).SerializeToString()
            old=envelope(0,10);digest=sha256(old).digest();seq=spool.put('parking','session',old)
            cached=spool.pending('parking','session')
            spool.put('parking','session',envelope(1,0));original=spool.pending
            pub=Publication({'installation_epoch':'epoch'},SimpleNamespace(parking='parking'),None,spool)
            pub.clock=SimpleNamespace(uncertainty=lambda required:0);pub.deadline=time.monotonic()+15
            pub.grant=p.SessionGrant(agent_session_id='session',fencing_generation=1,lease_id='lease',max_inflight_messages=4,max_inflight_bytes=16*1024**2)
            replies=asyncio.Queue();pub.call=SimpleNamespace(read=replies.get);writes=[]
            def receipt(index,digest):return p.BackendFrame(receipt=p.Receipt(installation_epoch='epoch',parking_id='parking',fencing_generation=1,run_id='run',event_index=index,envelope_sha256=digest,disposition=p.ACCEPTED,commit_sequence=index+1))
            pub.inflight[('run',0)]=(seq,old,digest,time.monotonic())
            await replies.put(receipt(0,digest));receiver=asyncio.create_task(pub.receive());sender=None
            try:
                for _ in range(100):
                    if not pub.inflight:break
                    await asyncio.sleep(.005)
                self.assertFalse(pub.inflight)
                self.assertEqual(0,pub.received_index)
                spool.pending=lambda *args:cached+original(*args)
                async def write(frame):
                    e=p.PublicationEnvelope.FromString(frame.publication.envelope_wire);writes.append(e.event_index)
                    await replies.put(receipt(e.event_index,frame.publication.envelope_sha256))
                pub.write=write;sender=asyncio.create_task(pub.send_pending())
                for _ in range(100):
                    if pub.received_index==1 and not pub.inflight:break
                    if sender.done():sender.result()
                    await asyncio.sleep(.005)
                self.assertEqual([1],writes)
                self.assertFalse(sender.done())
                self.assertEqual([],original('parking','session'))
                r=p.Receipt.FromString(spool.db.execute('SELECT receipt FROM checkpoint').fetchone()[0]);self.assertEqual(1,r.event_index)
            finally:
                tasks=[t for t in (sender,receiver) if t is not None]
                for t in tasks:t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True);spool.close()

    async def test_ack_received_during_age_await_suppresses_stale_age_error(self):
        import asyncio
        import time
        from datetime import datetime,timezone,timedelta
        from unittest.mock import patch
        from parkvision_agent.transport import Publication
        from parkvision_agent import integration_pb2 as p
        with tempfile.TemporaryDirectory() as d:
            spool=Spool(d)
            wire=p.PublicationEnvelope(run_id='run',event_index=0,source_class=p.LIVE,snapshot_utf8=json.dumps({'published_at':(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()}).encode()).SerializeToString()
            spool.put('parking','session',wire)
            pub=Publication({'installation_epoch':'epoch'},SimpleNamespace(parking='parking'),None,spool)
            pub.clock=SimpleNamespace(uncertainty=lambda required:0);pub.deadline=time.monotonic()+15
            pub.grant=p.SessionGrant(agent_session_id='session')
            original=asyncio.to_thread;validated=asyncio.Event()
            async def during_validation(function,*args,**kwargs):
                if function.__name__=='check_age':
                    # Unit scheduling seam: a validated receipt watermark becomes
                    # visible while the sender awaits its off-thread age check.
                    pub.received_run='run';pub.received_index=0;validated.set()
                return await original(function,*args,**kwargs)
            sender=None
            try:
                with patch('parkvision_agent.transport.asyncio.to_thread',during_validation):
                    sender=asyncio.create_task(pub.send_pending());await asyncio.wait_for(validated.wait(),1)
                    await asyncio.sleep(.05)
                    self.assertFalse(sender.done(),repr(sender.exception()) if sender.done() else '')
            finally:
                if sender:sender.cancel();await asyncio.gather(sender,return_exceptions=True)
                spool.close()

    async def test_unacknowledged_expired_live_row_still_fails_closed(self):
        import time
        from datetime import datetime,timezone,timedelta
        from parkvision_agent.transport import Publication
        from parkvision_agent.files import SafetyError
        from parkvision_agent import integration_pb2 as p
        with tempfile.TemporaryDirectory() as d:
            spool=Spool(d)
            wire=p.PublicationEnvelope(run_id='run',event_index=0,source_class=p.LIVE,snapshot_utf8=json.dumps({'published_at':(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()}).encode()).SerializeToString()
            spool.put('parking','session',wire)
            pub=Publication({'installation_epoch':'epoch'},SimpleNamespace(parking='parking'),None,spool)
            pub.clock=SimpleNamespace(uncertainty=lambda required:0);pub.deadline=time.monotonic()+15;pub.grant=p.SessionGrant(agent_session_id='session')
            try:
                with self.assertRaisesRegex(SafetyError,'queued_live_source_expired'):await pub.send_pending()
                self.assertEqual(1,len(spool.pending('parking','session')))
            finally:spool.close()
