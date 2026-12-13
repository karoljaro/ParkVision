"""M4 representative HTTPS/PostgreSQL workflow on an explicitly disposable DB.

Uses synthetic Engine geometry. Requires an empty bootstrap Identity DB, migrated
schemas, operator/public/ingest roles and a running host. Never target a demo DB.
No external IAM, CV inference, WAN/soak or acceptance metadata is exercised.
"""
import argparse, base64, concurrent.futures, copy, hashlib, http.cookiejar, json, os, ssl, subprocess, time, urllib.error, urllib.request, uuid
from pathlib import Path

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--base-url',required=True);p.add_argument('--ca',type=Path,required=True)
p.add_argument('--container',required=True);p.add_argument('--disposable-database',required=True)
p.add_argument('--evidence',type=Path,required=True);p.add_argument('--admin-password-env',default='PARKVISION_TEST_ADMIN_PASSWORD')
a=p.parse_args();ROOT=Path(__file__).resolve().parents[2];checks=[]
if not a.disposable_database.endswith('_m4'):raise SystemExit('Explicit disposable database ending _m4 required')
a.evidence.mkdir(parents=True,exist_ok=True)
def check(name,value):
    if not value:raise AssertionError(name)
    checks.append(name)
def sql(query,role=None,fail=False):
    pod=['podman']
    if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
    query=('SET ROLE '+role+'; ' if role else '')+query
    r=subprocess.run(pod+['exec','-i',a.container,'psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d',a.disposable_database],input=query,text=True,capture_output=True)
    if fail:return r.returncode!=0 and (fail is True or fail in r.stderr)
    if r.returncode:raise RuntimeError(r.stderr)
    return r.stdout.strip()
def lit(s):return "'"+s.replace("'","''")+"'"
def token(s):return '~'+base64.urlsafe_b64encode(s.encode()).decode().rstrip('=')
class Client:
    def __init__(self):
        self.jar=http.cookiejar.CookieJar();self.csrf=None
        self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(a.ca))))
    def call(self,method,path,body=None,etag=None,key=None,status=200,csrf=True,origin=None,raw=None):
        headers={'Origin':origin or a.base_url,'Accept':'application/json'}
        if method not in ('GET','HEAD'):
            if csrf and self.csrf:headers['X-CSRF-TOKEN']=self.csrf
            headers['Content-Type']='application/json'
        if etag:headers['If-Match']=etag
        if key:headers['Idempotency-Key']=key
        request=urllib.request.Request(a.base_url+path,data=raw if raw is not None else (json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if body is not None else None),headers=headers,method=method)
        try:r=self.opener.open(request,timeout=20)
        except urllib.error.HTTPError as e:r=e
        raw=r.read();data=json.loads(raw) if raw else None
        if r.status!=status:raise AssertionError(f'{method} {path}: {r.status} != {status}: {data}')
        if status>=400:check('problem_'+str(status)+'_'+(data or {}).get('code','empty'),r.headers.get_content_type()=='application/problem+json' and bool(data.get('trace_id')))
        return data,dict(r.headers)
    def refresh(self):self.csrf=self.call('GET','/api/v1/auth/csrf')[0]['token']
    def login(self,username,password):
        self.refresh();result=self.call('POST','/api/v1/auth/login',{'username':username,'password':password})[0];self.refresh();return result
    def write(self,method,path,body,etag=None,key=None,status=200):return self.call(method,path,body,etag,key or uuid.uuid4().hex,status)[0]

admin=Client();anonymous=Client()
try:
    anonymous.call('GET','/api/v1/auth/me',status=401)
    anonymous.refresh();anonymous.call('POST','/api/v1/auth/login',{'username':'admin','password':'invalid'},csrf=False,status=400)
    anonymous.call('POST','/api/v1/auth/login',{'username':'admin','password':'invalid'},origin='https://foreign.invalid',status=403)
    admin.login('admin',os.environ[a.admin_password_env])
    cookies=list(admin.jar);check('secure_httponly_samesite_host_cookies',all(c.secure and 'httponly' in {k.lower() for k in c._rest} and str(next((v for k,v in c._rest.items() if k.lower()=='samesite'),None)).lower()=='strict' for c in cookies))
    prefix=uuid.uuid4().hex[:8];pid='m4/'+prefix+' 🅿 A';other='m4/'+prefix+' B';path='/api/v1/operator/parkings/'+token(pid)
    park=admin.write('POST','/api/v1/admin/parkings',{'id':pid,'name':'Synthetic M4 A','time_zone':'Etc/UTC','address':None,'location':{'longitude':17,'latitude':51},'audience':'demonstration'})
    admin.write('POST','/api/v1/admin/parkings',{'id':other,'name':'Synthetic M4 B','time_zone':'UTC','address':None,'location':None,'audience':'demonstration'})
    password='Synthetic-Operator42!'
    user=admin.write('POST','/api/v1/admin/users',{'username':'operator-'+prefix,'password':password,'administrator':False})
    viewer=admin.write('POST','/api/v1/admin/users',{'username':'viewer-'+prefix,'password':password,'administrator':False})
    for u,permissions in [(user,dict(configure=True,approve=True,operate=True,history=True)),(viewer,dict(configure=False,approve=False,operate=False,history=False))]:
        admin.write('PUT','/api/v1/admin/users/'+u['id']+'/grants/'+token(pid),permissions,u['etag'])
    operator=Client();operator.login(user['username'],password);read=Client();read.login(viewer['username'],password)
    operator.call('GET','/api/v1/operator/parkings/'+token(other),status=404)
    operator.call('GET','/api/v1/admin/users',status=403)
    read.call('GET',path+'/history',status=403)
    check('assigned_parking_list', [x['id'] for x in operator.call('GET','/api/v1/operator/parkings')[0]]==[pid])
    read.call('POST',path+'/drafts/validate',{'source_utf8':'{}','settings_utf8':'{}'},status=403)
    original=json.loads((ROOT/'contracts/engine-bridge/v1/fixtures/synthetic.spatialmap.json').read_bytes());oldpid=original['parkings'][0]['id']
    mp=copy.deepcopy(original);mp['id']='m4-map-'+prefix;mp['revision']=1;mp['parkings']=[dict(id=pid,name='Synthetic M4 A')]
    mp['areas']=[dict(x,parking_id=pid) for x in original['areas'] if x['parking_id']==oldpid];areas={x['id'] for x in mp['areas']};frames={x['frame_id'] for x in mp['areas']}
    mp['frames']=[x for x in mp['frames'] if x['id'] in frames];mp['features']=[x for x in mp['features'] if x['area_id'] in areas]
    mp['slots']=[dict(x,parking_id=pid) for x in mp['slots'] if x['parking_id']==oldpid];mp['cameras']=[dict(x,parking_id=pid) for x in mp['cameras'] if x['parking_id']==oldpid]
    settings={'schema_version':1,'audience':'demonstration','classification':'synthetic_fixture','parkings':[{'parking_id':pid,'time_zone':'Etc/UTC','address':None,'location':{'longitude':17,'latitude':51},'published':True}],'sectors':[],'area_sectors':[]}
    def body(m):return {'source_utf8':json.dumps(m,ensure_ascii=False,separators=(',',':')),'settings_utf8':json.dumps(settings,separators=(',',':'))}
    request=body(mp)
    operator.call('POST',path+'/drafts/validate',request)
    operator.call('POST',path+'/drafts/validate',dict(request,source_utf8='{}'),status=422)
    operator.call('POST',path+'/drafts',request,key=uuid.uuid4().hex,status=428)
    operator.call('POST',path+'/drafts',request,etag='"stale"',key=uuid.uuid4().hex,status=412)
    operator.call('POST',path+'/drafts',request,etag=park['etag'],status=428)
    key=uuid.uuid4().hex;draft=operator.write('POST',path+'/drafts',request,park['etag'],key)
    check('draft_exact_bytes_retained',draft['source_utf8']==request['source_utf8'] and draft['settings_utf8']==request['settings_utf8'] and draft['state']=='draft' and draft['approval'] is None)
    check('draft_idempotent_retry',operator.write('POST',path+'/drafts',request,park['etag'],key)==draft)
    operator.call('POST',path+'/drafts',dict(request,source_utf8=request['source_utf8']+' '),etag=park['etag'],key=key,status=409)
    operator.call('POST',path+'/deployments',{'draft_id':draft['id'],'sha256':draft['sha256']},etag=park['etag'],key=uuid.uuid4().hex,status=409)
    dp=path+'/drafts/'+draft['id'];edited=operator.write('PUT',dp,dict(request,source_utf8=request['source_utf8']+'\n'),draft['etag'])
    check('draft_edit_versions_hash',edited['version']==2 and edited['sha256']!=draft['sha256'])
    operator.call('POST',dp+'/approve',{'sha256':draft['sha256'],'comment':'Synthetic fixture only'},etag=draft['etag'],key=uuid.uuid4().hex,status=412)
    draft=edited
    read.call('POST',dp+'/approve',{'sha256':draft['sha256'],'comment':'Synthetic fixture only'},etag=draft['etag'],key=uuid.uuid4().hex,status=403)
    approved=operator.write('POST',dp+'/approve',{'sha256':draft['sha256'],'comment':'Synthetic geometry reviewed for M4 test only; no field approval.'},draft['etag'])
    check('approval_actor_server_time_exact_version',approved['approval']['actor_id']==user['id'] and approved['approval']['version']==2 and approved['state']=='approved')
    check('approval_does_not_activate',operator.call('GET',path)[0]['configuration_revision'] is None)
    operator.call('PUT',dp,request,etag=draft['etag'],key=uuid.uuid4().hex,status=409)
    key=uuid.uuid4().hex;deployment=operator.write('POST',path+'/deployments',{'draft_id':draft['id'],'sha256':draft['sha256']},park['etag'],key)
    check('activation_idempotent_receipt',operator.write('POST',path+'/deployments',{'draft_id':draft['id'],'sha256':draft['sha256']},park['etag'],key)==deployment)
    park=operator.call('GET',path)[0]
    check('active_revision_catalog_membership',park['configuration_revision']==1 and operator.call('GET',dp)[0]['state']=='awaiting_configuration' and deployment['catalog_status']=='active')
    public='/api/v1/parkings/'+token(pid)
    availability=anonymous.call('GET',public+'/availability')[0]
    check('new_activation_unknown_no_free',availability['counts']['free']==0 and len(availability['slots'])==len(mp['slots']) and all(not x['qualified'] for x in availability['slots']))
    publicpark=anonymous.call('GET',public)[0];publicmap=anonymous.call('GET',publicpark['map_url'])[0]
    check('public_projection_privacy',all(x not in json.dumps(publicmap) for x in ['private_reference','cameras','source_utf8','settings_utf8','created_by']))
    check('configuration_gap_history_atomic',sql('SELECT count(*) FROM engine_integration.history_facts WHERE parking_id='+lit(pid)+" AND kind='configuration_activated'")=='1')
    check('n03_late_membership_insert_denied',sql('INSERT INTO public.slot_memberships("ParkingId","ConfigurationRevision","SlotId","AreaId") SELECT "ParkingId","ConfigurationRevision","SlotId",NULL FROM public.slot_memberships WHERE "ParkingId"='+lit(pid)+' LIMIT 1',fail='Revision is sealed'))
    check('n03_late_frame_insert_denied',sql('INSERT INTO public.map_frames SELECT "MapId","Revision",\'late\',"Kind","Units","Axes","PrivateReference" FROM public.map_frames WHERE "MapId"='+lit(mp['id'])+' LIMIT 1',fail='Revision is sealed'))
    check('approved_draft_update_denied_in_db',sql('UPDATE management."Drafts" SET "Version"="Version"+1 WHERE "Id"='+lit(draft['id'])+'::uuid',fail='Approved draft is immutable'))
    check('audit_immutable_in_db',sql('UPDATE management."Audit" SET "Outcome"=\'tampered\' WHERE "ActorId"='+lit(user['id']),fail='Immutable revision'))
    check('rls_no_scope_empty',sql('SELECT count(*) FROM public.parkings','parkvision_operator')=='0')
    check('rls_parking_scope_read',sql('BEGIN; SELECT set_config(\'parkvision.parking\','+lit(pid)+',true); SELECT count(*) FROM public.parkings; COMMIT','parkvision_operator').splitlines()[-1]=='1')
    check('rls_pool_scope_not_retained',sql('SELECT count(*) FROM public.parkings','parkvision_operator')=='0')
    mp2=copy.deepcopy(mp);mp2['revision']=2;removed=mp2['slots'].pop()['id'];mp2['features']=[f for f in mp2['features'] if f.get('slot_id')!=removed]
    for c in mp2['cameras']:c['projections']=[f for f in c['projections'] if f['slot_id']!=removed]
    d2=operator.write('POST',path+'/drafts',body(mp2),park['etag']);operator.write('POST',path+'/drafts/'+d2['id']+'/approve',{'sha256':d2['sha256'],'comment':'Synthetic revision 2.'},d2['etag'])
    # Genuine concurrent HTTP requests use separate cookie containers.
    def activate2(_):
        c=Client();[c.jar.set_cookie(copy.copy(cookie)) for cookie in operator.jar];c.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(c.jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(a.ca))));c.csrf=operator.csrf
        try:return c.write('POST',path+'/deployments',{'draft_id':d2['id'],'sha256':d2['sha256']},park['etag'])
        except AssertionError as e:
            if '409 != 200' in str(e) or '412 != 200' in str(e):return 'conflict'
            raise
    with concurrent.futures.ThreadPoolExecutor(2) as pool:race=list(pool.map(activate2,range(2)))
    check('concurrent_activation_single_winner',sum(isinstance(x,dict) for x in race)==1 and race.count('conflict')==1)
    check('old_configuration_superseded',operator.call('GET',dp)[0]['state']=='superseded')
    after=anonymous.call('GET',public+'/availability')[0]
    check('new_membership_no_old_slot_or_free',after['configuration_revision']==2 and removed not in [s['slot_id'] for s in after['slots']] and after['counts']['free']==0)
    check('historical_membership_unchanged',sql('SELECT count(*) FROM public.slot_memberships WHERE "ParkingId"='+lit(pid)+' AND "ConfigurationRevision"=1')==str(len(mp['slots'])))
    check('n02_active_pin_mismatch_denied',sql('UPDATE public.parkings SET "MapRevision"=1 WHERE "Id"='+lit(pid),fail='parking_full_pin'))
    # Location-only mutation must invalidate an existing spatial cursor.
    cursor=anonymous.call('GET','/api/v1/parkings?limit=1')[0]['next_cursor']
    park=operator.call('GET',path)[0];patch={k:park[k] for k in ['name','time_zone','address','location','published']};patch['location']={'longitude':17.01,'latitude':51.01}
    operator.write('PATCH',path,patch,park['etag'])
    if cursor:anonymous.call('GET','/api/v1/parkings?limit=1&cursor='+urllib.parse.quote(cursor),status=409)
    else:check('n01_location_etag_changed',operator.call('GET',path)[0]['etag']!=park['etag'])
    history=operator.call('GET',path+'/history')[0];check('parking_audit_no_foreign_records',all(row['parking_id']==pid for row in history['items']) and any(row['action'].startswith('approve_draft') for row in history['items']))
    u=admin.call('GET','/api/v1/admin/users/'+user['id'])[0]
    admin.write('PUT','/api/v1/admin/users/'+user['id']+'/grants/'+token(pid),dict(configure=False,approve=False,operate=False,history=False),u['etag'])
    operator.call('GET','/api/v1/auth/me',status=401)
    admin.write('PUT','/api/v1/admin/users/'+viewer['id']+'/access',{'enabled':False,'administrator':False},admin.call('GET','/api/v1/admin/users/'+viewer['id'])[0]['etag'])
    read.call('GET','/api/v1/auth/me',status=401)
    check('disabled_identity_revokes_cookie',True)
    result={'classification':'synthetic representative HTTPS/PostgreSQL workflow; no CV qualification','passed':len(checks),'checks':checks,'parking_id':pid,'map':mp,'settings':settings,'user_id':user['id']}
    (a.evidence/'management-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps({'passed':len(checks),'checks':checks},indent=2))
except Exception:
    (a.evidence/'management-partial.json').write_text(json.dumps({'passed':len(checks),'checks':checks},indent=2));raise
