"""Deterministic clock/resume regressions for the REST/SSE reference client."""
import copy
from datetime import datetime, timezone
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import availability_client as module


class ClientClockTests(unittest.TestCase):
    def setUp(self):
        self.wall = 1_800_000_000.0
        self.monotonic = 100.0
        self.patch = patch.object(module, 'time', SimpleNamespace(
            time=lambda: self.wall, monotonic=lambda: self.monotonic))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        date = lambda seconds: datetime.fromtimestamp(seconds, timezone.utc).isoformat()
        self.value = dict(parking_id='p', server_time=date(self.wall), map_url=None,
                          map=dict(id='map', revision=1), configuration_revision=1,
                          stream=dict(epoch='epoch', sequence='1', cursor='cursor'), quality='live',
                          slots=[dict(slot_id='s', qualified=True, state='free',
                                      valid_until=date(self.wall + 3), remaining_ttl_ms=3000)])
        self.client = module.Client('http://unused', 'p')
        self.client.get = lambda _: copy.deepcopy(self.value)
        self.assertEqual(1, self.client.sync()['qualified_free'])

    def test_suspend_clears_state_without_manual_clear(self):
        self.wall += 60
        self.assertEqual({'status': 'unknown'}, self.client.visible())
        self.assertIsNone(self.client.snapshot)
        self.assertIsNone(self.client.cursor)
        self.assertIsNone(self.client.offset_upper)

    def test_clock_rollback_invalidates_bound(self):
        self.wall -= 60
        self.assertEqual({'status': 'unknown'}, self.client.visible())

    def test_absolute_expiry_when_monotonic_did_not_advance(self):
        # Shorter-than-threshold suspend still cannot retain an expired slot.
        self.wall += 2.65
        self.monotonic += 2.65
        self.assertEqual(1, self.client.visible()['qualified_free'])
        self.wall += .15
        self.assertEqual(0, self.client.visible()['qualified_free'])

    def test_old_buffered_snapshot_after_resume_requires_resync(self):
        self.wall += 60
        newer = copy.deepcopy(self.value)
        newer['stream']['sequence'] = '2'
        with self.assertRaisesRegex(ValueError, 'clock_resync'):
            self.client.apply(newer)
        self.assertEqual({'status': 'unknown'}, self.client.visible())

    def test_heartbeat_after_resume_cannot_preserve_free(self):
        client = self.client
        class Response(io.BytesIO):
            def readline(inner, *args):
                self.wall += 60
                return super().readline(*args)
        with patch.object(module.urllib.request, 'urlopen', return_value=Response(b'event: heartbeat\n\n')):
            with self.assertRaisesRegex(ValueError, 'clock_resync'):
                client.stream(self.monotonic + 10)
        self.assertEqual({'status': 'unknown'}, client.visible())

    def test_normal_expiry_is_exclusive_and_heartbeat_cannot_extend_it(self):
        self.wall += 2.75
        self.monotonic += 2.75
        self.assertEqual(0, self.client.visible()['qualified_free'])

    def test_resync_after_resume_accepts_only_new_evidence(self):
        self.wall += 60
        self.assertEqual({'status': 'unknown'}, self.client.visible())
        self.value['server_time'] = datetime.fromtimestamp(self.wall, timezone.utc).isoformat()
        self.assertEqual(0, self.client.sync()['qualified_free'])
        self.value['server_time'] = datetime.fromtimestamp(self.wall, timezone.utc).isoformat()
        self.value['slots'][0]['valid_until'] = datetime.fromtimestamp(self.wall + 3, timezone.utc).isoformat()
        self.assertEqual(1, self.client.sync()['qualified_free'])


if __name__ == '__main__':
    unittest.main()
