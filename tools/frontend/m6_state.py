"""Explicit synthetic state injection ONLY for the disposable M6 browser fixture."""
import argparse,hashlib,json,subprocess
from datetime import datetime,timezone
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',type=Path,required=True);p.add_argument('--state',choices=['free','occupied','held','unknown','stale'],default='free');p.add_argument('--seconds',type=float,default=120);a=p.parse_args();W=a.work
private=json.loads((W/'private.json').read_text())
if private['database']!='parkvision_m6' or private['container']!='parkvision-m6-db':raise SystemExit('Owned M6 test database required')
def encode(v):return json.dumps(v,separators=(',',':'),ensure_ascii=False)
def lit(v):return "'"+v.replace("'","''")+"'"
def sql(query):return subprocess.run(['podman','exec','-i','parkvision-m6-db','psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d','parkvision_m6'],input=query,text=True,capture_output=True,check=True).stdout.strip()
parking='m6-road-fixture';mp=json.loads((W/'road-map.json').read_text());revision=mp['revision'];until=datetime.fromtimestamp(datetime.now(timezone.utc).timestamp()+a.seconds,timezone.utc).isoformat()
policy=dict(parking_id=parking,map_id=mp['id'],map_revision=revision,map_sha256=hashlib.sha256((W/'road-map.json').read_bytes()).hexdigest(),configuration_revision=1,mode='paced',source_class='demonstration',cameras=[],slots=[dict(slot_id='s',authority_camera_id=None)])
context=json.loads(sql('SELECT context FROM engine_integration.history_facts WHERE parking_id='+lit(parking)+' ORDER BY recorded_at DESC LIMIT 1'))
context.update(installation_epoch=private['epoch'],backend_instance=sql('SELECT instance FROM engine_integration.installation'),agent_id='m6-agent',parking_id=parking,generation='1',session_id='synthetic-m6-session',run_id='synthetic-m6-run',policy=policy,source_class='demonstration',clock_domain='host_utc',time_zone='Europe/Monaco',camera_sessions=[])
row=dict(slot_id='s',state='stale' if a.state=='stale' else 'unknown',deadline=None,camera_id=None,quality='explicit_synthetic_fixture',estimate_state=a.state if a.state in ['free','occupied'] else 'free' if a.state=='held' else None,estimate_deadline=until if a.state in ['free','occupied','held'] else None,estimate_status='held' if a.state=='held' else 'confirmed' if a.state in ['free','occupied'] else None)
query=f'''INSERT INTO engine_integration.grants(agent_id,parking_id,policy)VALUES('m6-agent',{lit(parking)},{lit(encode(policy))}::jsonb)ON CONFLICT(agent_id,parking_id)DO UPDATE SET policy=EXCLUDED.policy,enabled=true;
INSERT INTO engine_integration.authority(parking_id,epoch,instance,generation,agent_id,lease_id,session_id,run_id,status,lease_until,source_until,policy)
SELECT {lit(parking)},epoch,instance,1,'m6-agent','synthetic-m6-lease','synthetic-m6-session','synthetic-m6-run','active',clock_timestamp()+interval '10 minutes',clock_timestamp()+interval '10 minutes',{lit(encode(policy))}::jsonb FROM engine_integration.installation
ON CONFLICT(parking_id)DO UPDATE SET epoch=EXCLUDED.epoch,instance=EXCLUDED.instance,generation=1,agent_id=EXCLUDED.agent_id,lease_id=EXCLUDED.lease_id,session_id=EXCLUDED.session_id,run_id=EXCLUDED.run_id,status='active',lease_until=EXCLUDED.lease_until,source_until=EXCLUDED.source_until,policy=EXCLUDED.policy;
INSERT INTO engine_integration.current_state(parking_id,generation,run_id,context,effective_at,rows,commit_sequence)VALUES({lit(parking)},1,'synthetic-m6-run',{lit(encode(context))}::jsonb,clock_timestamp(),{lit(encode([row]))}::jsonb,1)
ON CONFLICT(parking_id)DO UPDATE SET generation=1,run_id=EXCLUDED.run_id,context=EXCLUDED.context,effective_at=EXCLUDED.effective_at,rows=EXCLUDED.rows;'''
sql(query);print('Synthetic M6 fixture state set: '+a.state)
