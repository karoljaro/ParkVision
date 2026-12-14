import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'runtime'))
from clock_proof import bound
from operations import prepare, restore

class OperationalSafety(unittest.TestCase):
    def test_measured_chrony_bound_includes_root_distance_and_query(self):
        row='ID,1.2.3.4,2,1000,0.001,0,0,0,0,0,0.010,0.002,64,Normal'
        self.assertEqual(bound(row,1050,.003),21)
        for invalid in [row.replace('Normal','Not synchronised'),row.replace('1000','1'),row.replace('0.010','1.000'),row.replace('0.002','nan')]:
            with self.assertRaises(ValueError):bound(invalid,1050,.003)

    def test_prepare_preserves_existing_private_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            work=Path(directory);sentinel=work/'private';sentinel.write_text('preserved')
            args=argparse.Namespace(work=work,manifest=[Path('unused')],osrm_directory=Path('unused'))
            with self.assertRaises(FileExistsError):prepare(args)
            self.assertEqual(sentinel.read_text(),'preserved')

    def test_restore_rejects_tampered_backup_before_creating_database(self):
        with tempfile.TemporaryDirectory() as directory:
            backup=Path(directory)/'backup';backup.mkdir();(backup/'database.dump').write_bytes(b'tampered')
            (backup/'manifest.json').write_text(json.dumps({'files':{'database.dump':'0'*64}}))
            target=Path(directory)/'new'
            with self.assertRaisesRegex(ValueError,'Backup hash mismatch'):
                restore(argparse.Namespace(backup=backup,work=target))
            self.assertFalse(target.exists())


# Named M7 findings: exercise CLI failure cleanup and real interprocess flock.
import fcntl
import io
import subprocess
from unittest.mock import patch
import operations as op

class ReviewRegressions(unittest.TestCase):
    def backup(self, root, complete=True):
        backup=root/'backup';backup.mkdir()
        entries={'workspace.json':json.dumps(dict(id='source-installation',project='parkvision-source',profile='cpu',agent_id='source-agent',units=[])),'.env':'PARKVISION_TLS_DIRECTORY=/old/pki\n','runtime.yaml':'{}','runtime/agent.json':'{}'}
        if complete:
            entries.update({name:'fixture' for name in ['pki/server.crt','pki/server.key','pki/upstream-ca.crt','pki/client-ca.crt']})
        import tarfile
        with tarfile.open(backup/'private.tar','w') as archive:
            for name,value in entries.items():
                raw=value.encode();member=tarfile.TarInfo(name);member.size=len(raw);archive.addfile(member,io.BytesIO(raw))
        with tarfile.open(backup/'keys.tar','w'):pass
        (backup/'database.dump').write_bytes(b'fixture');(backup/'roles.sql').write_bytes(b'fixture')
        (backup/'manifest.json').write_text(json.dumps({'installation':'source-installation','files':{f.name:op.digest(f) for f in backup.iterdir()}}))
        return backup

    def assert_locked(self, target):
        # A separate process attempts the same inode, not a mock of flock.
        code="import fcntl,sys; f=open(sys.argv[1],'a'); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)"
        result=subprocess.run([sys.executable,'-c',code,str(target/'operations.lock')],capture_output=True)
        self.assertNotEqual(result.returncode,0,'Concurrent process acquired operation lock')
        self.assertIn(b'BlockingIOError',result.stderr)

    def test_incomplete_restore_cli_never_cleans_archived_source_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);backup=self.backup(root,complete=False);target=root/'target'
            with patch.object(sys,'argv',['local.py','restore','--work',str(target),'--backup',str(backup)]),patch.object(op.Workspace,'stop') as stop:
                with self.assertRaises((ValueError,FileNotFoundError)):op.main()
                stop.assert_not_called()
            self.assertFalse((target/'workspace.json').exists())

    def test_restore_lock_held_during_extraction(self):
        import tarfile
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);backup=self.backup(root,complete=False);target=root/'target';extract=tarfile.TarFile.extractall
            def inspect_lock(archive,*args,**kwargs):
                self.assert_locked(target)
                return extract(archive,*args,**kwargs)
            with patch.object(tarfile.TarFile,'extractall',inspect_lock):
                with self.assertRaises((ValueError,FileNotFoundError)):op.restore(argparse.Namespace(work=target,backup=backup,port_base=55140))

    def test_late_restore_failure_cleans_only_new_identity_under_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);backup=self.backup(root);target=root/'target';cleaned=[]
            def fail(workspace,*args,**kwargs):
                self.assert_locked(target)
                self.assertNotEqual(workspace.meta['id'],'source-installation')
                raise RuntimeError('injected resource startup failure')
            def cleanup(workspace):
                self.assert_locked(target);cleaned.append(workspace.meta['id'])
            with patch.object(op.Workspace,'compose',fail),patch.object(op.Workspace,'stop',cleanup):
                with self.assertRaisesRegex(RuntimeError,'injected'):op.restore(argparse.Namespace(work=target,backup=backup,port_base=55140))
            self.assertEqual(len(cleaned),1)
            self.assertNotEqual(cleaned[0],'source-installation')
            # Cleanup released the lock on return; it was not left stuck.
            with (target/'operations.lock').open('a') as lock:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_inspect_stdout_and_stderr_do_not_enter_operations_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'workspace.json').write_text(json.dumps({'id':'fixture','project':'fixture'}));(root/'.env').write_text('')
            private_value='Unique-secret-inspect-fixture-42'
            document=[{'Config':{'Env':['POSTGRES_PASSWORD='+private_value]}}]
            results=[subprocess.CompletedProcess([],0,b'container-id\n',b''),subprocess.CompletedProcess([],0,json.dumps(document).encode(),private_value.encode())]
            with patch.object(op.subprocess,'run',side_effect=results):
                self.assertEqual(op.Workspace(root).ids(),document)
            self.assertNotIn(private_value,(root/'operations.log').read_text())

if __name__=='__main__':unittest.main()
