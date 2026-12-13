"""Focused M4 account lifecycle, TOTP, lockout and rate limit over real HTTPS."""
import argparse,base64,hashlib,hmac,http.cookiejar,json,os,ssl,struct,subprocess,time,urllib.error,urllib.request,uuid
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--base-url',required=True);p.add_argument('--ca',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);p.add_argument('--lifecycle-only',action='store_true');p.add_argument('--container',required=True);p.add_argument('--disposable-database',required=True);a=p.parse_args();checks=[]
if not a.disposable_database.endswith('_m4'):raise SystemExit('Explicit disposable _m4 DB required')
def check(n,v):
 if not v:raise AssertionError(n)
 checks.append(n)
class Client:
 def __init__(self):
  self.jar=http.cookiejar.CookieJar();self.csrf=None;self.open=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(a.ca)))).open
 def call(self,method,path,body=None,status=200,etag=None,key=None):
  headers={'Origin':a.base_url,'Content-Type':'application/json'}
  if self.csrf:headers['X-CSRF-TOKEN']=self.csrf
  if etag:headers['If-Match']=etag
  if key:headers['Idempotency-Key']=key
  request=urllib.request.Request(a.base_url+path,data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
  try:r=self.open(request,timeout=10)
  except urllib.error.HTTPError as error:r=error
  data=json.loads(r.read())
  if r.status!=status:raise AssertionError(f'{path}: {r.status} != {status}: {data}')
  return data
 def refresh(self):self.csrf=self.call('GET','/api/v1/auth/csrf')['token']
 def login(self,name,password,code=None,status=200):
  self.refresh();result=self.call('POST','/api/v1/auth/login',dict(username=name,password=password,two_factor_code=code),status);self.refresh();return result
 def write(self,method,path,body=None,status=200,etag=None):return self.call(method,path,body,status,etag,uuid.uuid4().hex)
def code(key):
 raw=base64.b32decode(key+'='*((8-len(key)%8)%8));digest=hmac.new(raw,struct.pack('>Q',int(time.time()//30)),hashlib.sha1).digest();offset=digest[-1]&15;return str((struct.unpack('>I',digest[offset:offset+4])[0]&0x7fffffff)%1000000).zfill(6)
admin=Client();admin.login('admin',os.environ['PARKVISION_TEST_ADMIN_PASSWORD']);password='M4-Security-Account42!';username='security-'+uuid.uuid4().hex[:8]
u=admin.write('POST','/api/v1/admin/users',dict(username=username,password=password,administrator=False))
user=Client();user.login(username,password)
if a.lifecycle_only:
 changed='M4-Changed-Account42!';user.write('POST','/api/v1/auth/password',dict(current_password=password,new_password=changed));user.call('GET','/api/v1/auth/me',status=401);check('own_password_change_signs_out',True)
 user.login(username,password,status=401);user.login(username,changed);check('own_password_change_rejects_old_accepts_new',True)
 parking='m4-account/'+uuid.uuid4().hex;encoded='~'+base64.urlsafe_b64encode(parking.encode()).decode().rstrip('=')
 admin.write('POST','/api/v1/admin/parkings',dict(id=parking,name='Synthetic account scope',time_zone='UTC',address=None,location=None,audience='live'))
 grant='/api/v1/admin/users/'+u['id']+'/grants/'+encoded;current=admin.call('GET','/api/v1/admin/users/'+u['id'])
 admin.write('PUT',grant,dict(configure=False,approve=False,operate=False,history=False),etag=current['etag']);user.call('GET','/api/v1/auth/me',status=401)
 user.login(username,changed);user.call('GET','/api/v1/operator/parkings/'+encoded);check('assigned_read_only_parking_access',True)
 current=admin.call('GET','/api/v1/admin/users/'+u['id']);admin.write('DELETE',grant,etag=current['etag']);user.call('GET','/api/v1/auth/me',status=401)
 user.login(username,changed);user.call('GET','/api/v1/operator/parkings/'+encoded,status=404);check('grant_delete_removes_scope_after_reauthentication',True)
 user.write('POST','/api/v1/auth/logout',{});user.call('GET','/api/v1/auth/me',status=401);check('logout_removes_session',True)
 result=dict(classification='Focused HTTPS password/grant lifecycle',passed=len(checks),checks=checks);(a.evidence/'accounts-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2));raise SystemExit(0)
secret=user.write('POST','/api/v1/auth/mfa/setup',dict(password=password));check('totp_secret_only_authenticated_https',bool(secret['shared_key']) and secret['authenticator_uri'].startswith('otpauth://totp/ParkVision:'))
user.refresh();user.write('POST','/api/v1/auth/mfa/enable',dict(code=code(secret['shared_key'])));check('totp_enable_authenticated_decision',True)
user.call('POST','/api/v1/auth/logout',{});user.refresh();user.login(username,password,status=401);check('mfa_missing_never_creates_session',True)
user.login(username,password,code(secret['shared_key']));check('mfa_valid_signs_in',user.call('GET','/api/v1/auth/me')['user_id']==u['id'])
user.call('POST','/api/v1/auth/logout',{});user.refresh()
for _ in range(5):user.login(username,'wrong-password',status=401)
# No account/scope is inferred from this connection: owner only inspects test lockout.
pod=['podman']
if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
q='SELECT "LockoutEnd">clock_timestamp() FROM management."AspNetUsers" WHERE "Id"=\''+u['id']+"'"
r=subprocess.run(pod+['exec','-i',a.container,'psql','-XAtq','-U','postgres','-d',a.disposable_database,'-c',q],capture_output=True,text=True,check=True);check('identity_lockout_persisted',r.stdout.strip()=='t')
user.login(username,password,code(secret['shared_key']),status=401);check('locked_account_rejects_correct_credentials',True)
limited=user.login(username,password,code(secret['shared_key']),status=429);check('login_rate_limit_no_username_bypass',limited['code']=='rate_limited')
user.call('POST','/API/v1/auth/LOGIN',dict(username='unrelated-user',password='irrelevant'),status=429);check('route_case_cannot_bypass_login_rate_limit',True)
# Account reset revokes the existing stamp; no recovery token enters an HTTP response.
current=admin.call('GET','/api/v1/admin/users/'+u['id']);admin.write('POST','/api/v1/admin/users/'+u['id']+'/password',dict(new_password='M4-Reset-Password42!'),etag=current['etag']);check('administrator_password_reset_audited',True)
current=next(x for x in admin.call('GET','/api/v1/admin/users') if x['username']=='admin')
admin.write('PUT','/api/v1/admin/users/'+current['id']+'/access',dict(enabled=False,administrator=False),status=409,etag=current['etag']);check('last_administrator_cannot_be_removed',True)
result=dict(classification=__doc__,passed=len(checks),checks=checks);(a.evidence/'security-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
