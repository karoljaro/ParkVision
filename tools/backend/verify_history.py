"""Real PostgreSQL history/correction/backup/restore/retention fault test.

Requires explicitly disposable source and restore databases, the accepted E2E
catalog, and external HistoryMaintenance/HistoryRestore connection settings.
"""
import argparse
import copy
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid

ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument("--age-days",type=int,default=5,choices=range(5,8))
ap.add_argument("--future-source-clock",action="store_true",help="2099 source timestamps with aged recorded_at; proves clock domains stay separate")
ap.add_argument("--work",type=Path,required=True)
ap.add_argument("--disposable-database",required=True)
ap.add_argument("--restore-database",required=True)
ap.add_argument("--container",required=True)
ap.add_argument("--repo",type=Path,default=Path(__file__).resolve().parents[2])
a=ap.parse_args();W=a.work;checks=[]
assert a.disposable_database!=a.restore_database


def sql(text,database=None):
    p=subprocess.run(["podman","exec","-i",a.container,"psql","-XAt","-v","ON_ERROR_STOP=1","-U","postgres","-d",database or a.disposable_database,"-c",text],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
    if p.returncode:raise RuntimeError(p.stderr)
    return p.stdout.strip()


def quote(s):return "'"+s.replace("'","''")+"'"
def check(name,value):
    if not value:raise AssertionError(name)
    checks.append(name)


def admin(action,*args):
    p=subprocess.run(["dotnet",str(a.repo/"apps/api/bin/Release/net11.0/ParkVision.Api.dll"),"--history-admin",action,*args],cwd=a.repo,env=os.environ,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    (W/"logs"/f"history-{action}-{len(list((W/'logs').iterdir()))}.log").write_text(p.stdout)
    if p.returncode:raise RuntimeError(p.stdout)
    return p.stdout


fixture=W/"history-fixture.json"
if fixture.exists():
    saved=json.loads(fixture.read_bytes());context=saved["context"];parking=context["parking_id"];run=context["run_id"];start=datetime.fromisoformat(saved["start"]);base=saved["base"]
else:
    context=json.loads(sql("SELECT context::text FROM engine_integration.history_facts WHERE context->>'source_class'='demonstration' AND context->>'clock_domain'='controlled_replay' ORDER BY recorded_at LIMIT 1"))
    parking=context["parking_id"];run=uuid.uuid4().hex;context["run_id"]=run;context["clock_domain"]="controlled_replay"
    start=(datetime.now(timezone.utc)-timedelta(days=a.age_days)).replace(hour=12,minute=0,second=0,microsecond=0)
    base=int(sql(f"SELECT history_sequence FROM engine_integration.authority WHERE parking_id={quote(parking)}"))
recorded_start=(datetime.now(timezone.utc)-timedelta(days=a.age_days)).replace(hour=12,minute=0,second=0,microsecond=0)
if a.future_source_clock:start=start.replace(year=2099)
day=recorded_start.date().isoformat()
sql(f"SELECT engine_integration.ensure_partition({quote(day)}::date)")
rows=[]
for slot in context["policy"]["slots"]:rows.append(dict(slot_id=slot["slot_id"],state="unknown",deadline=None,camera_id=slot["authority_camera_id"],quality="observed",estimate_state=None,estimate_deadline=None,estimate_status=None))
facts=[]
for n,second in enumerate([0,1,6,10],1):
    current=copy.deepcopy(rows)
    if second in [1,6]:current[0].update(estimate_state="free" if second==1 else "occupied",estimate_deadline=(start+timedelta(seconds=5 if second==1 else 10)).isoformat(),estimate_status="confirmed")
    effective=start+timedelta(seconds=second)
    facts.append((base+n,effective,current))
    if not fixture.exists():sql(f"INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows) VALUES({quote(parking)},{base+n},{quote(str(uuid.uuid4()))},{quote((recorded_start+timedelta(seconds=second)).isoformat())},{quote(effective.isoformat())},'observation',{quote(json.dumps(context))}::jsonb,{quote(json.dumps(current))}::jsonb)")
if not fixture.exists():fixture.write_text(json.dumps(dict(context=context,start=start.isoformat(),base=base)))
sql(f"UPDATE engine_integration.authority SET history_sequence=GREATEST(history_sequence,{base+4}) WHERE parking_id={quote(parking)}; INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence) VALUES({quote(parking)},date_bin('5 minutes',{quote(start.isoformat())}::timestamptz,'2000-01-01'::timestamptz),{base+4}) ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=EXCLUDED.requested_sequence")
sql(f"INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset,closed) VALUES({quote(parking)},{quote(run)},'controlled_replay',{quote(start.isoformat())},{quote((start+timedelta(seconds=10)).isoformat())},true,true) ON CONFLICT DO NOTHING")
admin("aggregate")


def duration():
    return sql(f"SELECT free_us,occupied_us,unknown_us,stale_us,gap_us,configured_us FROM engine_integration.history_summaries WHERE parking_id={quote(parking)} AND bucket_kind='parking_hour' AND quality='inferred' AND start_at<={quote(start.isoformat())} AND end_at>{quote(start.isoformat())}")


expected_unknown=len(rows)*10_000_000-9_000_000
prior_request=sql(f"SELECT request_id FROM engine_integration.history_correction_audit WHERE parking_id={quote(parking)} AND correction_of={base+2} AND NOT unresolved ORDER BY sequence LIMIT 1")
expected_initial=f"0|8000000|{expected_unknown}|1000000|0|{len(rows)*10000000}" if prior_request else f"4000000|4000000|{expected_unknown}|1000000|0|{len(rows)*10000000}"
check("hand_labelled_history_durations",duration()==expected_initial)
before=duration();admin("aggregate");check("aggregation_idempotent_restart",duration()==before)
# This is an explicitly synthetic archived estimate correction. It changes no current projection.
corrected=copy.deepcopy(facts[1][2]);corrected[0]["estimate_state"]="occupied"
path=W/"correction-rows.json";path.write_text(json.dumps(corrected,indent=2));request=prior_request or uuid.uuid4().hex
arguments=["--parking",parking,"--sequence",str(base+2),"--request-id",request,"--effective-at",facts[1][1].isoformat(),"--source-ref","synthetic hand-labelled archived estimate correction","--rows",str(path)]
current_before=sql(f"SELECT context::text,rows::text FROM engine_integration.current_state WHERE parking_id={quote(parking)}")
admin("correct",*arguments);admin("aggregate")
check("late_correction_replaces_without_double_count",duration()==f"0|8000000|{expected_unknown}|1000000|0|{len(rows)*10000000}")
sequence=sql(f"SELECT history_sequence FROM engine_integration.authority WHERE parking_id={quote(parking)}")
check("correction_exact_retry", "Duplicate correction" in admin("correct",*arguments) and sequence==sql(f"SELECT history_sequence FROM engine_integration.authority WHERE parking_id={quote(parking)}"))
check("historical_correction_does_not_change_current",current_before==sql(f"SELECT context::text,rows::text FROM engine_integration.current_state WHERE parking_id={quote(parking)}"))
count=sql(f"SELECT count(*) FROM engine_integration.history_facts WHERE recorded_at>={quote(day)}::date AND recorded_at<{quote(day)}::date+1")
admin("cleanup");check("no_cleanup_without_verified_restore",count==sql(f"SELECT count(*) FROM engine_integration.history_facts WHERE recorded_at>={quote(day)}::date AND recorded_at<{quote(day)}::date+1"))
backup=W/"history-test-backup.dump"
with backup.open("wb") as out:subprocess.run(["podman","exec",a.container,"pg_dump","-U","postgres","-Fc","-d",a.disposable_database],stdout=out,check=True)
subprocess.run(["podman","exec",a.container,"createdb","-U","postgres",a.restore_database],check=True)
with backup.open("rb") as inp:subprocess.run(["podman","exec","-i",a.container,"pg_restore","-U","postgres","-d",a.restore_database],stdin=inp,check=True)
backup_hash=hashlib.sha256(backup.read_bytes()).hexdigest()
# An entirely missing contribution must fail source reproduction before sealing.
contribution=sql(f"SELECT row_to_json(c)::text FROM engine_integration.history_contributions c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' WHERE d.replay_run={quote(run)} LIMIT 1")
assert contribution
saved_contribution=json.loads(contribution)
sql(f"DELETE FROM engine_integration.history_contributions WHERE parking_id={quote(parking)} AND key_hash={quote(saved_contribution['key_hash'])} AND window_start={quote(saved_contribution['window_start'])}")
try:
    admin("verify-restore","--backup-id",backup_hash)
    raise AssertionError("missing contribution unexpectedly verified")
except RuntimeError as error:
    check("missing_aggregate_blocks_restore_proof","restored_source_reproduction_failed" in str(error))
finally:
    sql(f"INSERT INTO engine_integration.history_contributions SELECT * FROM json_populate_record(NULL::engine_integration.history_contributions,{quote(contribution)}::json)")
admin("verify-restore","--backup-id",backup_hash)
check("restore_independent_reproduction_recorded",sql(f"SELECT count(*) FROM engine_integration.restore_partitions WHERE backup_id={quote(backup_hash)} AND day={quote(day)}::date")=="1")
summary_before=duration()
admin("cleanup")
check("cleanup_initial_seal",sql(f"SELECT state FROM engine_integration.history_partitions WHERE day={quote(day)}::date")=="sealed")
# A retained source can still be corrected after seal. Reopen, recompute, renew proof.
arguments[arguments.index("--request-id")+1]=uuid.uuid4().hex
admin("correct",*arguments);admin("aggregate")
check("late_correction_reopens_sealed_source",sql(f"SELECT state FROM engine_integration.history_partitions WHERE day={quote(day)}::date")=="open" and duration()==summary_before)
admin("cleanup")
check("old_proof_cannot_seal_new_correction",sql(f"SELECT state FROM engine_integration.history_partitions WHERE day={quote(day)}::date")=="open")
# Renew the actual backup and restore, including the new correction.
with backup.open("wb") as out:subprocess.run(["podman","exec",a.container,"pg_dump","-U","postgres","-Fc","-d",a.disposable_database],stdout=out,check=True)
subprocess.run(["podman","exec",a.container,"dropdb","-U","postgres",a.restore_database],check=True)
subprocess.run(["podman","exec",a.container,"createdb","-U","postgres",a.restore_database],check=True)
with backup.open("rb") as inp:subprocess.run(["podman","exec","-i",a.container,"pg_restore","-U","postgres","-d",a.restore_database],stdin=inp,check=True)
backup_hash=hashlib.sha256(backup.read_bytes()).hexdigest();admin("verify-restore","--backup-id",backup_hash)
for expected in ["sealed","detached","dropped"]:
    admin("cleanup")
    check("cleanup_phase_"+expected,sql(f"SELECT state FROM engine_integration.history_partitions WHERE day={quote(day)}::date")==expected)
    # Each invocation is a new process: durable continuation, including after DETACH.
check("summaries_survive_cleanup",duration()==summary_before)
check("detail_partition_removed",sql(f"SELECT to_regclass('engine_integration.facts_{recorded_start.strftime('%Y%m%d')}') IS NULL")=="t")
arguments[arguments.index("--request-id")+1]=uuid.uuid4().hex
admin("correct",*arguments)
check("correction_after_cleanup_explicitly_unresolved",sql(f"SELECT bool_and(s.correction_unresolved) FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE s.parking_id={quote(parking)} AND d.replay_run={quote(run)}")=="t")
check("unresolved_correction_keeps_durations",duration()==summary_before)
result=dict(classification="Explicitly synthetic hand-labelled timeline, real PostgreSQL, actual backup/restore and resumable cleanup",checks=checks,passed=len(checks),parking_id=parking,source_run_id=run,source_sequences=[base+1,base+4],backup_sha256=backup_hash,source_start=start.isoformat(),recorded_day=day,final_durations=duration())
(W/"history-result.json").write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
