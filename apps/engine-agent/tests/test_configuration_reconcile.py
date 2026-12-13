"""M4 immutable artifacts, local source boundaries and typed chunk binding."""
import asyncio
import copy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import unittest
from parkvision_agent import integration_pb2 as p
from parkvision_agent.config import load_unit
from parkvision_agent.configuration_reconcile import install, download
from parkvision_agent.files import SafetyError
from parkvision_agent.wire import parse
from test_agent import spatial, ROOT

class Packages(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.root.chmod(0o700)
        raw=(ROOT/'apps/engine/examples/parking-setup-v1.json').read_bytes()
        self.map=spatial();self.parking=self.map['parkings'][0]['id'];self.camera=self.map['cameras'][0]['camera_id']
        def put(name,raw):
            file=self.root/name;file.write_bytes(raw)
            return dict(path=str(file),sha256=sha256(raw).hexdigest())
        cfg=put('configuration.json',raw);mp=put('map.json',json.dumps(self.map).encode())
        self.manifest=dict(schema_version=1,mode='offline',map=mp,cameras=[dict(camera_id=self.camera,configuration=dict(cfg,kind='approved'),trust_mode='demonstration',source=dict(kind='video',path='trusted-source.mp4',sha256='a'*64),assets=dict(path='trusted-assets.json',sha256='b'*64))],authorities=[dict(parking_id=self.parking,slot_id=s['id'],camera_id=self.camera) for s in self.map['slots']])
        pin=put('manifest.json',json.dumps(self.manifest).encode())
        self.profile=load_unit(dict(parking_id=self.parking,manifest=pin,engine_python=sys.executable))
        self.package=p.ConfigurationPackage(schema_version=1,source_profile_sha256=bytes.fromhex(pin['sha256']),mode='offline',source_class=p.DEMONSTRATION,map=p.Pin(id=self.map['id'],revision=self.map['revision'],sha256=bytes.fromhex(mp['sha256'])),map_utf8=(self.root/'map.json').read_bytes())
        self.package.cameras.add(camera=p.CameraKey(parking_id=self.parking,camera_id=self.camera),configuration=p.Pin(id=self.camera,revision=self.map['cameras'][0]['configuration_revision'],sha256=sha256(raw).digest()),configuration_kind='approved',trust_mode='demonstration',configuration_utf8=raw)
        for s in self.map['slots']:self.package.authorities.add(slot_id=s['id'],camera_id=self.camera)
        self.command=p.Command(parking_id=self.parking,fencing_generation=7,configuration=p.ConfigurationTarget(deployment_id='test-deployment',configuration_revision=2))
    def apply(self):
        self.command.configuration.package_sha256=sha256(self.package.SerializeToString()).digest()
        return install(self.root/'state',self.profile,self.package,self.command)
    def test_selects_geometry_and_keeps_source_executable_local(self):
        unit=self.apply();manifest=json.loads(unit.manifest.read_bytes())
        self.assertEqual(unit.deployment_generation,7);self.assertEqual(unit.engine_python,sys.executable)
        self.assertEqual(manifest['cameras'][0]['source']['path'],str(self.root/'trusted-source.mp4'))
        self.assertEqual(unit.manifest.read_bytes(),self.apply().manifest.read_bytes())
    def test_remote_profile_cannot_change_camera_source_boundary(self):
        self.package.source_profile_sha256=b'x'*32
        with self.assertRaisesRegex(SafetyError,'profile_pin'):self.apply()
    def test_cannot_elevate_demonstration_to_qualified(self):
        self.package.cameras[0].trust_mode='qualified';self.package.source_class=p.REPLAY
        with self.assertRaisesRegex(SafetyError,'camera_scope'):self.apply()
    def test_cannot_inject_another_parking_or_camera(self):
        self.package.cameras[0].camera.parking_id='foreign'
        with self.assertRaisesRegex(SafetyError,'camera_scope'):self.apply()
    def test_duplicate_slot_authority_rejected(self):
        self.package.authorities.add().CopyFrom(self.package.authorities[0])
        with self.assertRaisesRegex(SafetyError,'slot_set'):self.apply()
    def test_artifact_tampering_is_rejected(self):
        self.package.cameras[0].configuration_utf8+=b' '
        with self.assertRaisesRegex(SafetyError,'camera_scope'):self.apply()
    def test_unknown_package_fields_not_silently_discarded(self):
        with self.assertRaisesRegex(SafetyError,'unknown_safety_field'):
            parse(p.ConfigurationPackage,self.package.SerializeToString()+b'\xf8\x7f\x01',limit=16*1024**2)
    def test_same_target_does_not_overwrite_existing_files(self):
        unit=self.apply();unit.manifest.write_bytes(b'changed')
        with self.assertRaisesRegex(SafetyError,'artifact_changed'):self.apply()

class ChunkBinding(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_hash_offset_or_total_rejected(self):
        class Channel:
            def unary_unary(self,*args,**kw):return self.invoke
            async def invoke(self,request,timeout):return self.chunk
        for chunk in [p.ConfigurationArtifactChunk(package_sha256=b'x'*32,offset=1,total_bytes=1,data=b'a'),p.ConfigurationArtifactChunk(package_sha256=b'x'*32,total_bytes=16777217,data=b'a'),p.ConfigurationArtifactChunk(package_sha256=b'y'*32,total_bytes=1,data=b'a')]:
            channel=Channel();channel.chunk=chunk
            with self.assertRaisesRegex(SafetyError,'chunk_binding'):
                await download(channel,p.ConfigurationTarget(deployment_id='fixture',package_sha256=b'x'*32))

class ManagedStop(unittest.IsolatedAsyncioTestCase):
    async def test_stops_pending_target_without_a_running_manifest(self):
        from datetime import datetime, timezone, timedelta
        from types import SimpleNamespace
        from parkvision_agent.runtime import Agent, UnitRunner
        from parkvision_agent.spool import Spool
        from test_agent import unit
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);root.chmod(0o700)
            spool=Spool(root/'state')
            try:
                cfg={'state':str(root/'state'),'installation_epoch':'epoch'}
                runner=UnitRunner(cfg,unit(spatial()),None,None,spool,None)
                agent=Agent.__new__(Agent);agent.config=cfg;agent.spool=spool;agent.clock=SimpleNamespace(uncertainty=lambda required:0);agent.runners={runner.unit.parking:runner}
                command=p.Command(command_id='pending-stop',parking_id=runner.unit.parking,installation_epoch='epoch',fencing_generation=10,kind=p.STOP,desired_revision='b'*64,deadline_utc=(datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat(),configuration=p.ConfigurationTarget(deployment_id='pending',package_sha256=bytes.fromhex('b'*64),configuration_revision=2))
                result=await agent.handle(command)
                self.assertEqual(result.status,'APPLIED');self.assertFalse(runner.enabled)
                runner.phase='running';runner.publication=SimpleNamespace(grant=p.SessionGrant(fencing_generation=11))
                command.command_id='stale-stop'
                result=await asyncio.wait_for(agent.handle(command),1)
                self.assertEqual(result.status,'REJECTED');self.assertEqual(runner.phase,'running')
            finally:spool.close()
