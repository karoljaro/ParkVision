"""Private workspaces for the existing local.py/Compose stack (academic M7).

No alternate deployment entry point; invoke through local.py --work DIR.
Owner credentials are used only by offline tools, never the API/Agent runtime.
"""
import argparse
import base64
import fcntl
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import re
import secrets
import signal
import shutil
import ssl
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
import uuid
import sys

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / 'deploy/compose'

def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()

def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(value if isinstance(value, bytes) else value.encode())

def token(value):
    return '~' + base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')

class Workspace:
    def __init__(self, path):
        self.path = path.resolve()
        if self.path == ROOT or ROOT in self.path.parents:
            raise ValueError('Private workspace must be outside the repository')
        self.meta = json.loads((self.path / 'workspace.json').read_text())
        self.data = dict(line.split('=', 1) for line in (self.path / '.env').read_text().splitlines() if line)
        self.env = os.environ | self.data
        self.env['COMPOSE_PROJECT_NAME'] = self.meta['project']

    def run(self, args, *, payload=None, binary=False, log='operations', log_output=True):
        result = subprocess.run(args, cwd=ROOT, env=self.env, input=payload, capture_output=True)
        if log_output:
            with (self.path / (log + '.log')).open('ab') as stream:
                stream.write(result.stderr)
                if not binary:
                    stream.write(result.stdout)
        if result.returncode:
            raise RuntimeError(f'{log} failed (exit {result.returncode}); see private workspace log')
        return result.stdout if binary else result.stdout.decode().strip()

    def compose(self, *args, **kwargs):
        command = ['podman-compose', '--env-file', str(self.path / '.env'), '-p', self.meta['project']]
        for file in ['compose.yaml', 'compose.integration.yaml', 'compose.management.yaml', 'compose.routing.yaml', 'compose.web.yaml']:
            command += ['-f', str(COMPOSE / file)]
        command += ['-f', str(self.path / 'runtime.yaml'), '--profile', 'tools']
        return self.run(command + list(args), **kwargs)

    def ids(self):
        ids = self.run(['podman', 'ps', '-aq', '--filter', 'label=io.parkvision.workspace=' + self.meta['id']]).split()
        # Config.Env contains credentials. Keep both inspect output streams out
        # of persistent logs, including on an inspect failure.
        return json.loads(self.run(['podman', 'inspect', *ids], log_output=False)) if ids else []

    def sql(self, query):
        return self.compose('exec', '-T', 'db', 'psql', '-XAtq', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'parkvision', payload=query.encode())

    def admin(self, *args, **kwargs):
        # Dependencies were already checked by the launcher. podman-compose run
        # otherwise calls up(remove_orphans=True) and may tear down the runtime.
        return self.compose('run', '--rm', '--no-deps', '-T', 'migrate', *args, **kwargs)

    def wait(self, name, test, seconds=90):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if test():
                    return
            except (RuntimeError, OSError, urllib.error.URLError):
                pass
            time.sleep(.5)
        raise RuntimeError(name + ' readiness timeout; inspect private logs')

    def roles(self):
        for file, key, param in [('public-role.sql', 'PUBLIC', 'public_password'), ('ingest-role.sql', 'INGEST', 'runtime_password'), ('history-role.sql', 'HISTORY', 'history_password'), ('management-role.sql', 'OPERATOR', 'operator_password')]:
            password = self.data['PARKVISION_' + key + '_PASSWORD'].replace("'", "''")
            self.sql((COMPOSE / file).read_text().replace(":'" + param + "'", "'" + password + "'"))

    def clock(self, start):
        record=self.path/'clock-process.json'
        if record.exists():
            identity=json.loads(record.read_text());pid=identity['pid']
            if identity.get('pid_namespace',os.readlink('/proc/self/ns/pid'))!=os.readlink('/proc/self/ns/pid'):
                raise RuntimeError('Clock process belongs to another PID namespace; inspect on the host')
            try:
                stat=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]
                command=Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                same=stat==identity['start_ticks'] and command[1:]==[str(ROOT/'tools/runtime/clock_proof.py').encode(),b'--directory',str(self.path/'clock').encode(),b'']
                if stat==identity['start_ticks'] and not same:
                    raise RuntimeError('Clock process argv identity changed; refusing to signal or discard its record')
            except FileNotFoundError:same=False
            if same:
                if start:return
                os.kill(pid,signal.SIGTERM)
                for _ in range(60):
                    try:
                        current=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
                        if current[19]!=stat or current[0]=='Z':break
                    except FileNotFoundError:break
                    time.sleep(.1)
                else:raise RuntimeError('Owned clock process did not stop')
            record.unlink()
            if not start:
                (self.path/'clock-stop.json').write_bytes(encode(identity|{'original_process_exited':True}))
        if start:
            with (self.path/'clock.log').open('ab') as log:
                process=subprocess.Popen([sys.executable,str(ROOT/'tools/runtime/clock_proof.py'),'--directory',str(self.path/'clock')],stdout=log,stderr=log,start_new_session=True)
            stat=Path(f'/proc/{process.pid}/stat').read_text().rsplit(')',1)[1].split()[19]
            private(record,encode(dict(pid=process.pid,start_ticks=stat,pid_namespace=os.readlink('/proc/self/ns/pid'))))
            self.wait('measured chrony clock proof',lambda:(self.path/'clock/proof.json').is_file(),seconds=10)

    def up(self, *, build=False, agent=True):
        # Migrations/image replacement are offline operations. Stop writers and
        # wait for API exit before changing its dependencies or runtime image.
        if any(c['State']['Running'] for c in self.ids()):
            self.stop()
        self.compose('up', '-d', 'db')
        self.wait('database', lambda: self.compose('exec', '-T', 'db', 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'parkvision'))
        if build:
            self.run(['npm', '--prefix', 'apps/web', 'ci'], log='web-build')
            self.run(['npm', '--prefix', 'apps/web', 'run', 'build'], log='web-build')
            self.compose('build', 'api', 'web', log='build')
        self.admin('--migrate', 'true')
        self.admin('--migrate-management', 'true')
        self.roles()
        self.clock(True)
        epoch = self.sql('SELECT epoch FROM engine_integration.installation WHERE singleton')
        if not epoch:
            self.admin('--integration-admin', 'rotate-installation', '--epoch', self.data['PARKVISION_INSTALLATION_EPOCH'])
        elif epoch != self.data['PARKVISION_INSTALLATION_EPOCH']:
            raise ValueError('External epoch mismatch: use offline restore recovery')
        self.compose('up', '-d', '--force-recreate', '--no-deps', 'osrm')
        self.compose('up', '-d', '--force-recreate', '--no-deps', 'api')
        base = 'http://127.0.0.1:' + self.data['PARKVISION_API_PORT']
        self.wait('API', lambda: urllib.request.urlopen(base + '/health/ready', timeout=2).status == 200)
        self.wait('availability', lambda: urllib.request.urlopen(base + '/health/availability', timeout=2).status == 200)
        # Probe the actual OSRM HTTP service through the same API network.
        self.run(['podman', 'run', '--rm', '--network', self.meta['project'] + '_default', '--entrypoint', 'python', self.data['PARKVISION_AGENT_IMAGE'], '-c', "import urllib.request; assert urllib.request.urlopen('http://osrm:5000/nearest/v1/driving/7.4219,43.7367',timeout=5).status==200"])
        self.compose('up', '-d', '--force-recreate', '--no-deps', 'web')
        context = ssl.create_default_context(cafile=str(self.path / 'pki/client-ca.crt'))
        self.wait('HTTPS gateway', lambda: urllib.request.urlopen(self.data['PARKVISION_OPERATOR_ORIGIN'], context=context, timeout=2).status == 200)
        if agent:
            started=time.time()
            self.compose('up', '-d', '--force-recreate', '--no-deps', 'agent')
            def fresh_agent():
                value=json.loads((self.path/'runtime/state/diagnostics.json').read_text())
                return value.get('status')=='healthy' and started<=value['observed_at_unix']<=time.time() and time.time()-value['observed_at_unix']<10
            self.wait('Agent diagnostics',fresh_agent,seconds=30)

    def stop(self):
        initial = self.ids()
        processes=[]
        for container in initial:
            if container['State']['Running']:
                if not Path('/proc',str(container['State']['Pid']),'stat').exists():
                    raise RuntimeError('Container host PID is not visible; run lifecycle checks in the host PID namespace')
                lines=self.run(['podman','top',container['Id'],'hpid','args']).splitlines()[1:]
                # top may report '?' for a process that disappears during the
                # snapshot. Also walk actual host descendants of the container
                # init (Engine uses separate process groups, same cgroup).
                pids={int(line.split(None,1)[0]) for line in lines if line.split(None,1)[0].isdigit()}
                pending=[container['State']['Pid']]
                while pending:
                    parent=pending.pop();pids.add(parent)
                    try:children=Path(f'/proc/{parent}/task/{parent}/children').read_text().split()
                    except FileNotFoundError:continue
                    pending.extend(int(child) for child in children if int(child) not in pids)
                for pid in pids:
                    try:
                        raw=Path(f'/proc/{pid}/stat').read_text()
                        start=raw.rsplit(')',1)[1].split()[19]
                        processes.append(dict(pid=pid,start_ticks=start,container=container['Id']))
                    except FileNotFoundError:
                        pass
        for service in ['web', 'agent', 'api', 'osrm', 'db']:
            # Only services that actually exist in this owned workspace.
            selected = [c for c in initial if c['Config']['Labels'].get('com.docker.compose.service') == service and c['State']['Running']]
            if selected:
                self.run(['podman', 'stop', '--time', '40', *[c['Id'] for c in selected]])
                for c in selected:
                    self.run(['podman', 'wait', c['Id']])
        final = self.ids()
        self.clock(False)
        evidence = []
        for c in final:
            # Inspect the host PID, actual container state and the entire cgroup.
            state = c['State']
            evidence.append({'id': c['Id'], 'name': c['Name'], 'running': state['Running'], 'pid': state['Pid'], 'exit_code': state['ExitCode']})
            if state['Running'] or state['Pid']:
                raise RuntimeError('Owned container/process has not exited')
        for identity in processes:
            stat=Path('/proc')/str(identity['pid'])/'stat'
            try:
                same=stat.read_text().rsplit(')',1)[1].split()[19]==identity['start_ticks']
            except FileNotFoundError:
                same=False
            identity['original_process_exited']=not same
            if same:raise RuntimeError('Owned host process still exists after container stop')
        if self.meta.get("guidance"):
            for frame in (self.path/"preview").iterdir():
                if len(frame.stem)==64 and all(c in "0123456789abcdef" for c in frame.stem) and frame.suffix in ("", ".tmp"):
                    frame.unlink()
        result=dict(containers=evidence,host_processes=processes)
        (self.path / 'shutdown.json').write_bytes(encode(result))
        with (self.path/'shutdown-events.jsonl').open('ab') as stream:
            stream.write(encode(result)+b'\n')
        print('Stopped owned containers; inspect shutdown.json for actual PID/exit codes.')

    def activate(self):
        # One-time, authenticated demonstration-only decisions; never field approval.
        if (self.path / 'activated.json').exists():
            raise ValueError('Already activated; use existing operator reconcile/lifecycle actions')
        if self.sql('SELECT count(*) FROM management."AspNetUsers"')=='0':
            self.admin('--identity-admin', 'bootstrap', '--username', 'admin')
        client = Client(self)
        client.login()
        records = []
        for row in self.meta['units']:
            parking = row['parking_id']
            directory = self.path / 'runtime/inputs' / row['directory']
            manifest = json.loads((directory / 'manifest.json').read_text())
            spatial = (directory / 'map.json').read_text()
            mp = json.loads(spatial)
            route = '/api/v1/operator/parkings/' + token(parking)
            literal="'"+parking.replace("'","''")+"'"
            if self.sql('SELECT count(*) FROM public.parkings WHERE "Id"='+literal)=='0':
                client.call('POST', '/api/v1/admin/parkings', dict(id=parking, name=row['name'], time_zone=row['time_zone'], address=None, location=None, audience='demonstration'))
            existing=client.call('GET',route+'/deployments')
            if existing:
                records.append(existing[0]);continue
            authorities={r['slot_id']:r['camera_id'] for r in manifest['authorities']}
            slot_policy=[dict(slot_id=s['id'],authority_camera_id=authorities.get(s['id'])) for s in mp['slots']]
            policy = dict(parking_id=parking, map_id=mp['id'], map_revision=mp['revision'], map_sha256=digest(directory/'map.json'), configuration_revision=1, mode='paced', source_class='demonstration', cameras=[dict(camera_id=c['camera_id'],trust_mode='demonstration',revision=c['configuration_revision'],sha256=c['configuration_sha256']) for c in mp['cameras']], slots=slot_policy)
            policy_name='policy-'+hashlib.sha256(encode(policy)).hexdigest()[:16]+'.json'
            if not (directory/policy_name).exists():private(directory/policy_name,encode(policy))
            self.admin('--integration-admin','enroll','--agent',self.meta['agent_id'],'--certificate','/deployment/pki/agent.crt','--policy','/deployment/inputs/'+row['directory']+'/'+policy_name)
            current = client.call('GET', route)
            settings = dict(schema_version=1, audience='demonstration', classification='recorded_demonstration', parkings=[dict(parking_id=parking, time_zone=row['time_zone'], address=None, location=None, published=True)], sectors=[], area_sectors=[])
            if self.meta.get("guidance") and parking == "collingwood-hurontario":
                settings["routing"] = json.loads((ROOT/"contracts/routing/v1/collingwood-demo.json").read_text())
            draft = client.call('POST', route + '/drafts', dict(source_utf8=spatial, settings_utf8=encode(settings).decode()), current['etag'])
            package = dict(agent_id=self.meta['agent_id'], source_profile_sha256=digest(directory / 'manifest.json'), mode='paced', source_class='demonstration', cameras=[dict(camera_id=c['camera_id'], configuration_kind=c['configuration']['kind'], trust_mode=c['trust_mode'], configuration_utf8=(directory / ('configuration-' + str(i) + '.json')).read_text()) for i, c in enumerate(manifest['cameras'])], slots=slot_policy)
            draft = client.call('PUT', route + '/drafts/' + draft['id'] + '/runtime-package', package, draft['etag'])
            # Fetch current draft ETag/commitment after installing its runtime package.
            draft = client.call('GET', route + '/drafts/' + draft['id'])
            client.call('POST', route + '/drafts/' + draft['id'] + '/approve', dict(sha256=draft['sha256'], runtime_package_sha256=draft['runtime_package']['sha256'], comment='M7 isolated academic recorded demonstration. Geometry/configuration decision only; no LIVE or field qualification.'), draft['etag'])
            result = client.call('POST', route + '/deployments', dict(draft_id=draft['id'], sha256=draft['sha256']), current['etag'])
            records.append(result)
        private(self.path / 'activated.json', encode(records))
        print('Recorded demonstration configurations activated through authenticated M4 API.')

    def backup(self, target):
        target = target.resolve()
        target.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.stop()
        self.compose('up', '-d', 'db')
        self.wait('database', lambda: self.compose('exec', '-T', 'db', 'pg_isready', '-U', 'postgres'))
        try:
            private(target / 'database.dump', self.compose('exec', '-T', 'db', 'pg_dump', '-Fc', '-U', 'postgres', '-d', 'parkvision', binary=True))
            private(target / 'roles.sql', self.compose('exec', '-T', 'db', 'pg_dumpall', '--globals-only', '-U', 'postgres', binary=True))
            api = next(c for c in self.ids() if c['Config']['Labels'].get('com.docker.compose.service') == 'api')
            private(target / 'keys.tar', self.run(['podman', 'cp', api['Id'] + ':/parkvision-keys/.', '-'], binary=True))
            with tarfile.open(target / 'private.tar', 'w') as archive:
                for name in ['workspace.json', '.env', 'runtime.yaml', 'pki', 'authority', 'web-pki', 'clock', 'runtime', 'nvidia']:
                    if (self.path / name).exists():
                        archive.add(self.path / name, arcname=name)
            (target / 'private.tar').chmod(0o600)
            private(target / 'manifest.json', encode(dict(version=1, installation=self.meta['id'], files={f.name:digest(f) for f in target.iterdir() if f.is_file()})))
        finally:
            self.stop()
        print('Consistent stopped backup saved privately. Services remain stopped.')

class Client:
    def __init__(self, workspace):
        self.workspace = workspace
        self.csrf = None
        self.origin = workspace.data['PARKVISION_OPERATOR_ORIGIN']
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(workspace.path / 'pki/client-ca.crt'))))

    def call(self, method, path, body=None, etag=None):
        headers = {'Origin': self.origin, 'Content-Type': 'application/json', 'Idempotency-Key': uuid.uuid4().hex}
        if self.csrf:
            headers['X-CSRF-TOKEN'] = self.csrf
        if etag:
            headers['If-Match'] = etag
        request = urllib.request.Request(self.origin + path, method=method, headers=headers, data=encode(body) if body is not None else None)
        try:
            with self.opener.open(request, timeout=40) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            # No request bodies/cookies/credentials in diagnostics.
            raise RuntimeError(f'{method} {path}: HTTP {error.code}: {error.read().decode()}') from None

    def login(self):
        self.csrf = self.call('GET', '/api/v1/auth/csrf')['token']
        self.call('POST', '/api/v1/auth/login', dict(username='admin', password=self.workspace.data['PARKVISION_BOOTSTRAP_PASSWORD']))
        self.csrf = self.call('GET', '/api/v1/auth/csrf')['token']

def save_env(path, data):
    if any('\n' in str(value) for value in data.values()):
        raise ValueError('Newline in environment value')
    path.write_text(''.join(f'{key}={value}\n' for key, value in data.items()))
    path.chmod(0o600)

def render_runtime(path, meta, profile):
    # JSON is a YAML subset; no extra unpinned YAML parser is needed.
    labels = {'io.parkvision.workspace': meta['id']}
    services = {name:dict(labels=labels) for name in ['db', 'api', 'migrate', 'web', 'osrm']}
    for name in ['api', 'migrate']:
        services[name]['image'] = '${PARKVISION_API_IMAGE}'
    services['api']['environment']={'Management__KeyProtectionCertificate':'/run/parkvision-operator-tls/protection.crt','Management__KeyProtectionPrivateKey':'/run/parkvision-operator-tls/protection.key','Catalog__DataProtectionPath':'/parkvision-keys'}
    services['api'].update(user='1000:1000',userns_mode='keep-id',volumes=[str(path/'keys')+':/parkvision-keys:rw,z'])
    services['web']['image'] = '${PARKVISION_WEB_IMAGE}'
    services['migrate'].update(environment={'PARKVISION_BOOTSTRAP_PASSWORD':'${PARKVISION_BOOTSTRAP_PASSWORD}'}, volumes=[str(path / 'runtime') + ':/deployment:ro,z'])
    services['migrate'].update(user='1000:1000',userns_mode='keep-id')
    services['agent'] = dict(image='${PARKVISION_AGENT_IMAGE}', labels=labels, userns_mode='keep-id', stop_grace_period='40s', security_opt=['no-new-privileges:true'], cap_drop=['ALL'], environment={'PYTHONDONTWRITEBYTECODE':'1'}, volumes=[str(path / 'runtime') + ':/deployment:rw,z'], depends_on={'api':{'condition':'service_started'}}, mem_limit='6g', cpus=4)
    services['agent']['volumes'].append(str(path/'clock')+':/deployment/clock:ro,z')
    if meta.get("guidance"):
        preview = path / "preview"
        preview.mkdir(mode=0o700, exist_ok=True)
        services["agent"]["environment"]["PARKVISION_PREVIEW"] = "1"
        services["agent"]["volumes"].append(str(preview)+":/preview:rw,z")
        services["api"]["volumes"].append(str(preview)+":/preview:ro,z")
        services["api"]["environment"]["Routing__RequestsPerMinute"] = "120"
    for service in services.values():
        service['logging']={'driver':'k8s-file','options':{'max-size':'10mb'}}
    if profile == 'gpu':
        services['agent'].update(devices=[f'/dev/{name}:/dev/{name}' for name in ['nvidia0','nvidiactl','nvidia-uvm','nvidia-uvm-tools']], security_opt=['label=disable','no-new-privileges:true'])
        services['agent']['volumes'].append(str(path / 'nvidia') + ':/run/nvidia:ro')
    private(path / 'runtime.yaml', json.dumps({'services': services}, indent=2))

def prepare(a):
    path = a.work.resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError('External private workspace required')
    if not a.manifest or not a.osrm_directory:
        raise ValueError('Explicit single-parking --manifest(s) and --osrm-directory required')
    path.mkdir(parents=True, exist_ok=False, mode=0o700)
    osrm = a.osrm_directory.resolve()
    manifest = json.loads((osrm / 'manifest.json').read_text())
    for file, pin in manifest['files'].items():
        if digest(osrm / file) != pin:
            raise ValueError('OSRM file pin mismatch')
    if digest(osrm / 'region.osm.pbf') != manifest['input_sha256']:
        raise ValueError('OSRM source pin mismatch')
    identifier = uuid.uuid4().hex[:12]
    meta = dict(id=identifier, project='parkvision-' + identifier, agent_id='agent-' + identifier, units=[], profile=a.profile)
    data = {key:secrets.token_urlsafe(32) for key in ['POSTGRES_PASSWORD','PARKVISION_PUBLIC_PASSWORD','PARKVISION_INGEST_PASSWORD','PARKVISION_HISTORY_PASSWORD','PARKVISION_OPERATOR_PASSWORD']}
    data.update(PARKVISION_BOOTSTRAP_PASSWORD=secrets.token_urlsafe(32)+'Aa1!', PARKVISION_INSTALLATION_EPOCH=str(uuid.uuid4()), PARKVISION_AUDIENCE='demonstration', PARKVISION_TLS_DIRECTORY=str(path/'pki'), PARKVISION_OPERATOR_TLS_DIRECTORY=str(path/'pki'), PARKVISION_WEB_TLS_DIRECTORY=str(path/'web-pki'), PARKVISION_CLOCK_DIRECTORY=str(path/'clock'), PARKVISION_OSRM_DIRECTORY=str(osrm), PARKVISION_OSRM_SHA256=manifest['input_sha256'], PARKVISION_OSRM_AT=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime((osrm/'manifest.json').stat().st_mtime)), PARKVISION_OSRM_WEST='7.40', PARKVISION_OSRM_SOUTH='43.71', PARKVISION_OSRM_EAST='7.46', PARKVISION_OSRM_NORTH='43.76', PARKVISION_API_IMAGE='localhost/parkvision-m7-api:0.4', PARKVISION_WEB_IMAGE='localhost/parkvision-m7-web:0.4', PARKVISION_AGENT_IMAGE=a.agent_image)
    for key, offset in [('DB',0),('API',1),('INGEST',2),('OPERATIONS',3),('OPERATOR',4),('WEB',5)]:
        data['PARKVISION_'+key+'_PORT'] = str(a.port_base+offset)
    data['PARKVISION_OPERATOR_ORIGIN'] = 'https://localhost:' + data['PARKVISION_WEB_PORT']
    for directory in ['pki', 'authority', 'web-pki', 'clock', 'keys', 'runtime', 'runtime/pki', 'runtime/inputs']:
        (path / directory).mkdir(exist_ok=True, mode=0o755)
    for directory in ['pki', 'clock', 'keys']:
        (path / directory).chmod(0o700)
    if getattr(a, "guidance", False):
        meta["guidance"] = True
        data.update(PARKVISION_API_IMAGE="localhost/parkvision-drive-api:0.4",
                    PARKVISION_WEB_IMAGE="localhost/parkvision-drive-web:0.4")
    save_env(path/'.env', data)
    private(path/'workspace.json', encode(meta))
    render_runtime(path, meta, a.profile)
    w = Workspace(path)
    def run(*args):
        return w.run(list(args), log='prepare')
    if a.engine_python or a.engine_wheel:
        if not a.engine_python or not a.engine_wheel:
            raise ValueError('Both --engine-python and --engine-wheel required to build the runtime')
        sys_path=str(ROOT/'tools/runtime')
        import sys
        sys.path.insert(0,sys_path)
        from image_context import build
        # Build dependencies are provisioned only in this private environment.
        context=build(path/'image-build',a.engine_python,a.engine_wheel)
        run('podman','build','-t',a.agent_image,str(context))
    run('openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(path/'authority/ca.key'),'-out',str(path/'pki/client-ca.crt'),'-days','365','-subj','/CN=ParkVision private local CA','-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign')
    for name, usage, subject in [('server','serverAuth','localhost'),('agent','clientAuth',meta['agent_id'])]:
        folder = path / ('pki' if name == 'server' else 'runtime/pki')
        run('openssl','req','-newkey','rsa:2048','-nodes','-keyout',str(folder/(name+'.key')),'-out',str(folder/(name+'.csr')),'-subj','/CN='+subject)
        extension = 'basicConstraints=critical,CA:FALSE\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage='+usage+'\n'
        if name == 'server':
            extension += 'subjectAltName=DNS:localhost,DNS:api,IP:127.0.0.1\n'
        private(folder/(name+'.ext'),extension)
        run('openssl','x509','-req','-in',str(folder/(name+'.csr')),'-CA',str(path/'pki/client-ca.crt'),'-CAkey',str(path/'authority/ca.key'),'-set_serial','0x'+uuid.uuid4().hex,'-out',str(folder/(name+'.crt')),'-days','365','-extfile',str(folder/(name+'.ext')))
        (folder/(name+'.key')).chmod(0o600)
    (path/'authority/ca.key').chmod(0o600)
    for dest in [path/'pki/upstream-ca.crt', path/'runtime/pki/ca.crt']:
        shutil.copyfile(path/'pki/client-ca.crt',dest)
    # API/migrator/Agent use keep-id non-root UID 1000. Nginx's rootless
    # master reads PEMs before dropping its worker UID. No world-readable key.
    for pem in (path/'pki').glob('*.crt'):
        pem.chmod(0o444)
    # Independent material survives TLS renewal; never rotate with server PEM.
    run('openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(path/'pki/protection.key'),'-out',str(path/'pki/protection.crt'),'-days','365','-subj','/CN=ParkVision key protection','-addext','basicConstraints=critical,CA:FALSE','-addext','keyUsage=critical,digitalSignature,keyEncipherment')
    (path/'pki/protection.crt').chmod(0o444)
    (path/'pki/protection.key').chmod(0o600)
    for file in ['server.crt','server.key','upstream-ca.crt']:
        shutil.copyfile(path/'pki'/file,path/'web-pki'/file)
        (path/'web-pki'/file).chmod(0o600)
    # Clone exact source assets to this private deployment; never rewrite originals.
    for index, source in enumerate(a.manifest):
        original = json.loads(source.read_text())
        if a.recordings_manifest:
            recordings = json.loads(a.recordings_manifest.read_text())
            for camera in original['cameras']:
                candidate = next(c for c in recordings['cameras'] if c['camera_id']==camera['camera_id'] and c['configuration']['sha256']==camera['configuration']['sha256'])
                camera['source']=candidate['source']
        unit_dir = str(index+1)
        directory = path/'runtime/inputs'/unit_dir
        directory.mkdir()
        def clone(pin, name):
            src = Path(pin['path'])
            if digest(src) != pin['sha256']:
                raise ValueError('Input asset pin mismatch: '+name)
            shutil.copyfile(src, directory/name)
            return dict(path='/deployment/inputs/'+unit_dir+'/'+name, sha256=pin['sha256'])
        mp = json.loads(Path(original['map']['path']).read_text())
        original['map'] = clone(original['map'],'map.json')
        if len(mp['parkings']) != 1:
            raise ValueError('Exactly one parking per provisioned unit')
        parking = mp['parkings'][0]
        original['mode'] = 'paced'
        for camera_index, camera in enumerate(original['cameras']):
            for kind in ['configuration','reference','source','assets','integrity']:
                if kind not in camera:
                    continue
                pin = camera[kind]
                suffix = Path(pin['path']).suffix
                name = kind+'-'+str(camera_index)+suffix
                if kind == 'configuration':
                    name = 'configuration-'+str(camera_index)+'.json'
                copied = clone(pin,name)
                camera[kind] = pin | copied
                if kind == 'assets':
                    assets = json.loads((directory/name).read_text())
                    for asset_key, asset in assets.items():
                        src = Path(pin['path']).parent / asset
                        target = asset_key+src.suffix
                        shutil.copyfile(src,directory/target)
                        assets[asset_key] = '/deployment/inputs/'+unit_dir+'/'+target
                    (directory/name).write_bytes(encode(assets))
                    camera[kind]['sha256'] = digest(directory/name)
            camera['device'] = 'cuda' if a.profile == 'gpu' else 'cpu'
        (directory/'manifest.json').write_bytes(encode(original))
        meta['units'].append(dict(parking_id=parking['id'], name=parking['name'], time_zone='America/Toronto' if 'collingwood' in parking['id'] else 'UTC', directory=unit_dir, source_manifest=str(source.resolve()), source_manifest_sha256=digest(source)))
    config = dict(agent_id=meta['agent_id'], installation_epoch=data['PARKVISION_INSTALLATION_EPOCH'], target='api:7443', ca='/deployment/pki/ca.crt', certificate='/deployment/pki/agent.crt', private_key='/deployment/pki/agent.key', state='/deployment/state', clock_proof='/deployment/clock/proof.json', units=[dict(parking_id=u['parking_id'],manifest=dict(path='/deployment/inputs/'+u['directory']+'/manifest.json',sha256=digest(path/'runtime/inputs'/u['directory']/'manifest.json')),engine_python='/opt/engine/bin/python') for u in meta['units']])
    private(path/'runtime/agent.json',encode(config))
    if a.profile == 'gpu':
        (path/'nvidia').mkdir()
        libs = subprocess.check_output(['ldconfig','-p'],text=True)
        for name in ['libcuda.so.1', 'libnvidia-ptxjitcompiler.so.1', 'libnvidia-nvvm.so.4']:
            candidates = [line.split('=>')[-1].strip() for line in libs.splitlines() if line.strip().startswith(name+' ')]
            if candidates:
                shutil.copyfile(candidates[0],path/'nvidia'/name)
            elif name == 'libcuda.so.1':
                raise ValueError('Host NVIDIA CUDA driver library unavailable')
    (path/'workspace.json').write_bytes(encode(meta))
    print('Private workspace prepared; no services started. Next: up --build, then one-time activate.')

def restore(a):
    backup = a.backup.resolve()
    manifest = json.loads((backup/'manifest.json').read_text())
    for name, pin in manifest['files'].items():
        if digest(backup/name) != pin:
            raise ValueError('Backup hash mismatch')
    required={'private.tar','database.dump','roles.sql','keys.tar'}
    if not required<=manifest['files'].keys():raise ValueError('Incomplete backup manifest')
    path = a.work.resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError('New external workspace required')
    path.mkdir(parents=True,exist_ok=False,mode=0o700)
    with (path/'operations.lock').open('x') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        _restore_locked(a,backup,manifest,path)

def _restore_locked(a,backup,manifest,path):
    content=path/'.restore-input'
    content.mkdir(mode=0o700)
    w=None
    try:
        with tarfile.open(backup/'private.tar') as archive:
            archive.extractall(content,filter='data')
        for name in ['workspace.json','.env','runtime.yaml','pki/server.crt','pki/server.key','pki/upstream-ca.crt','pki/client-ca.crt','runtime/agent.json']:
            if not (content/name).is_file():raise ValueError('Incomplete private backup: '+name)
        if (content/'operations.lock').exists() or (content/'operations.lock').is_symlink():
            raise ValueError('Backup must not supply the operation lock')
        old_meta=json.loads((content/'workspace.json').read_text())
        data=dict(line.split('=',1) for line in (content/'.env').read_text().splitlines() if line)
        old_path=Path(data['PARKVISION_TLS_DIRECTORY']).parent
        for key,value in data.items():
            if value.startswith(str(old_path)+'/'):
                data[key]=str(path)+value[len(str(old_path)):]
        # Upgrade private layout of earlier local backups without changing key bytes.
        if (content/'pki/ca.key').exists():
            (content/'authority').mkdir(exist_ok=True,mode=0o700)
            (content/'pki/ca.key').rename(content/'authority/ca.key')
        (content/'web-pki').mkdir(exist_ok=True,mode=0o700)
        for file in ['server.crt','server.key','upstream-ca.crt']:
            shutil.copyfile(content/'pki'/file,content/'web-pki'/file)
            (content/'web-pki'/file).chmod(0o600)
        data['PARKVISION_WEB_TLS_DIRECTORY']=str(path/'web-pki')
        for key,offset in [('DB',0),('API',1),('INGEST',2),('OPERATIONS',3),('OPERATOR',4),('WEB',5)]:
            data['PARKVISION_'+key+'_PORT']=str(a.port_base+offset)
        data['PARKVISION_OPERATOR_ORIGIN']='https://localhost:'+data['PARKVISION_WEB_PORT']
        data['PARKVISION_INSTALLATION_EPOCH']=str(uuid.uuid4())
        meta=old_meta|dict(id=uuid.uuid4().hex[:12], restored_from=manifest['installation'])
        meta['project']='parkvision-'+meta['id']
        (content/'workspace.json').write_bytes(encode(meta));save_env(content/'.env',data)
        (content/'runtime.yaml').unlink()
        # Retain old leases/spool/commands in archive; never use them as a live writer.
        if (content/'runtime/state').exists():
            (content/'runtime/state').rename(content/'restored-agent-state-DO-NOT-RUN')
        config=json.loads((content/'runtime/agent.json').read_text());config['installation_epoch']=data['PARKVISION_INSTALLATION_EPOCH']
        (content/'runtime/agent.json').write_bytes(encode(config))
        for child in content.iterdir():
            child.rename(path/child.name)
        content.rmdir()
        render_runtime(path,meta,meta['profile'])
        w=Workspace(path)
        w.compose('up','-d','db')
        w.wait('database',lambda:w.compose('exec','-T','db','pg_isready','-h','127.0.0.1','-U','postgres','-d','parkvision'))
        # This is a newly created, installation-owned volume only. PostGIS image
        # initialization preinstalls topology; restore needs a truly empty template0
        # DB so its extension/schema definitions do not collide.
        w.compose('exec','-T','db','dropdb','-U','postgres','parkvision')
        w.compose('exec','-T','db','createdb','-U','postgres','--template=template0','parkvision')
        # Recreate known login roles without restoring a cluster superuser password.
        roles=[]
        for role,key in [('parkvision_public','PUBLIC'),('parkvision_ingest','INGEST'),('parkvision_history','HISTORY'),('parkvision_operator','OPERATOR')]:
            password=data['PARKVISION_'+key+'_PASSWORD'].replace("'","''")
            roles.append("IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='"+role+"') THEN CREATE ROLE "+role+" LOGIN PASSWORD '"+password+"' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS; END IF;")
        w.sql('DO $$ BEGIN '+''.join(roles)+' END $$;')
        w.compose('exec','-T','db','pg_restore','--exit-on-error','--no-owner','--no-acl','-U','postgres','-d','parkvision',payload=(backup/'database.dump').read_bytes())
        w.roles()
        w.admin('--integration-admin','rotate-installation','--epoch',data['PARKVISION_INSTALLATION_EPOCH'])
        (path/'keys').mkdir(exist_ok=True,mode=0o700)
        with tarfile.open(backup/'keys.tar') as archive:
            archive.extractall(path/'keys',filter='data')
        # First start excludes Agent, so expiry/unknown can be inspected before recovery.
        w.up(agent=False)
        print('Restored to distinct workspace/DB; new epoch, old writer state quarantined. Agent remains stopped.')
    except BaseException:
        # Only this newly generated identity can own resources of this attempt.
        # Never construct a cleanup Workspace from archived or partial metadata.
        if w is not None:w.stop()
        raise

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['prepare','up','start','stop','restart','status','logs','activate','backup','restore'])
    p.add_argument('--work',type=Path,required=True)
    p.add_argument('--profile',choices=['cpu','gpu'],help='Immutable source profile selected at prepare time (default GPU)')
    p.add_argument('--manifest',type=Path,action='append')
    p.add_argument('--recordings-manifest',type=Path,help='Optional accepted full recordings; exact camera/config pin must match each unit')
    p.add_argument('--osrm-directory',type=Path)
    p.add_argument('--guidance', action='store_true')
    p.add_argument('--agent-image',default='localhost/parkvision-m7-agent:0.4.0')
    p.add_argument('--engine-python',type=Path,help='Existing accepted CPython 3.15 ML interpreter; exported without upgrades')
    p.add_argument('--engine-wheel',type=Path,help='Accepted Engine 0.3.3 wheel; existing bundle verifies its fixed hash')
    p.add_argument('--port-base',type=int,default=54870)
    p.add_argument('--build',action='store_true')
    p.add_argument('--backup',type=Path)
    p.add_argument('--service',choices=['db','api','web','osrm','agent'],default='api')
    a=p.parse_args()
    if not 1024<=a.port_base<=65529:
        p.error('port base must leave six loopback ports')
    if a.profile and a.action!='prepare':
        p.error('Select --profile during prepare; changing an activated device profile requires a new approved source package')
    if a.action=='prepare':
        a.profile=a.profile or 'gpu'
        prepare(a);return
    if a.action=='restore':
        if not a.backup:p.error('--backup directory required')
        restore(a);return
    w=Workspace(a.work)
    with (w.path/'operations.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.action in ['up','start','restart']:
            if a.action=='restart':w.stop()
            try:w.up(build=a.build)
            except BaseException:
                w.stop()
                raise
            print('Started full system: '+w.data['PARKVISION_OPERATOR_ORIGIN'])
        elif a.action=='stop':w.stop()
        elif a.action=='activate':w.activate()
        elif a.action=='status':
            print(w.compose('ps'))
            base='http://127.0.0.1:'+w.data['PARKVISION_OPERATIONS_PORT']
            try:
                with urllib.request.urlopen(base+'/operations/status',timeout=5) as response:print(response.read().decode())
            except OSError:print('Operations unavailable (stopped/unready).')
            diagnostics=w.path/'runtime/state/diagnostics.json'
            if diagnostics.exists():
                value=json.loads(diagnostics.read_text());value['measurement_stale']=not 0<=time.time()-value['observed_at_unix']<10;print(json.dumps(value))
            print(json.dumps({'workspace_available_bytes':shutil.disk_usage(w.path).free}))
        elif a.action=='logs':print(w.compose('logs','--tail','100',a.service))
        elif a.action=='backup':
            if not a.backup:p.error('--backup NEW_DIRECTORY required')
            w.backup(a.backup)
