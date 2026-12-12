CREATE SCHEMA engine_integration;
REVOKE ALL ON SCHEMA engine_integration FROM PUBLIC;
CREATE DOMAIN engine_integration.uint64 AS numeric(20,0) CHECK (VALUE BETWEEN 0 AND 18446744073709551615);
CREATE TABLE engine_integration.installation (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton), epoch uuid NOT NULL,
 instance uuid, started_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE engine_integration.enrollments (
 certificate_sha256 text COLLATE "C" PRIMARY KEY CHECK (certificate_sha256 ~ '^[0-9a-f]{64}$'),
 agent_id text COLLATE "C" NOT NULL, lock_token boolean NOT NULL DEFAULT false, enabled boolean NOT NULL DEFAULT true,
 certificate_not_after timestamptz NOT NULL);
CREATE TABLE engine_integration.grants (
 agent_id text COLLATE "C" NOT NULL, parking_id text COLLATE "C" NOT NULL REFERENCES public.parkings("Id"),
 policy jsonb NOT NULL, lock_token boolean NOT NULL DEFAULT false, enabled boolean NOT NULL DEFAULT true, PRIMARY KEY(agent_id, parking_id));
CREATE TABLE engine_integration.authority (
 parking_id text COLLATE "C" PRIMARY KEY REFERENCES public.parkings("Id"),
 epoch uuid NOT NULL, instance uuid NOT NULL, generation engine_integration.uint64 NOT NULL DEFAULT 0,
 agent_id text COLLATE "C" NOT NULL DEFAULT '', lease_id text NOT NULL DEFAULT '', session_id text NOT NULL DEFAULT '',
 run_id text COLLATE "C" NOT NULL DEFAULT '', status text NOT NULL CHECK(status IN ('starting','active','stopping','fenced')),
 lease_until timestamptz NOT NULL, source_until timestamptz, heartbeat_sequence engine_integration.uint64 NOT NULL DEFAULT 0,
 granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 last_index engine_integration.uint64, last_effective timestamptz, history_sequence bigint NOT NULL DEFAULT 0 CHECK(history_sequence >= 0),
 policy jsonb, updated_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE engine_integration.runs (
 epoch uuid NOT NULL, parking_id text COLLATE "C" NOT NULL, run_id text COLLATE "C" NOT NULL,
 generation engine_integration.uint64 NOT NULL, PRIMARY KEY(epoch, parking_id, run_id));
CREATE UNIQUE INDEX runs_never_reuse ON engine_integration.runs(parking_id,run_id);
CREATE TABLE engine_integration.inbox (
 epoch uuid NOT NULL, agent_id text COLLATE "C" NOT NULL, parking_id text COLLATE "C" NOT NULL,
 generation engine_integration.uint64 NOT NULL, run_id text COLLATE "C" NOT NULL, event_index engine_integration.uint64 NOT NULL,
 fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32), envelope_wire bytea,
 commit_sequence bigint NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(epoch,agent_id,parking_id,generation,run_id,event_index),
 CHECK(envelope_wire IS NULL OR sha256(envelope_wire)=fingerprint));
CREATE INDEX inbox_retention ON engine_integration.inbox(recorded_at);
CREATE TABLE engine_integration.current_state (
 parking_id text COLLATE "C" PRIMARY KEY REFERENCES engine_integration.authority,
 generation engine_integration.uint64 NOT NULL, run_id text NOT NULL, context jsonb NOT NULL,
 effective_at timestamptz NOT NULL, rows jsonb NOT NULL, commit_sequence bigint NOT NULL);
CREATE TABLE engine_integration.withdrawals (
 agent_id text COLLATE "C" NOT NULL, request_id text COLLATE "C" NOT NULL,
 fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32), request_wire bytea NOT NULL,
 receipt bytea NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(agent_id,request_id), CHECK(sha256(request_wire)=fingerprint));
CREATE TABLE engine_integration.outbox (
 parking_id text COLLATE "C" NOT NULL, sequence bigint NOT NULL, kind text NOT NULL, payload jsonb NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(parking_id,sequence));
CREATE INDEX outbox_age ON engine_integration.outbox(recorded_at);
CREATE TABLE engine_integration.history_facts (
 parking_id text COLLATE "C" NOT NULL, sequence bigint NOT NULL, event_id uuid NOT NULL,
 event_version integer NOT NULL DEFAULT 1 CHECK(event_version>0), recorded_at timestamptz NOT NULL,
 effective_at timestamptz NOT NULL, kind text NOT NULL, context jsonb NOT NULL, rows jsonb NOT NULL,
 timeline text COLLATE "C" GENERATED ALWAYS AS (CASE WHEN context->>'source_class' NOT IN ('live','unassigned') THEN context->>'run_id' ELSE 'host_utc' END) STORED,
 is_terminal boolean NOT NULL DEFAULT false,
 correction_of bigint, reconstruction_limited boolean NOT NULL DEFAULT false, PRIMARY KEY(recorded_at,parking_id,sequence)) PARTITION BY RANGE(recorded_at);
CREATE INDEX facts_parking_sequence ON engine_integration.history_facts(parking_id,sequence);
CREATE INDEX facts_effective ON engine_integration.history_facts(parking_id,effective_at);
CREATE INDEX facts_corrections ON engine_integration.history_facts(parking_id,correction_of,sequence DESC) WHERE correction_of IS NOT NULL;
CREATE INDEX facts_timeline_time ON engine_integration.history_facts(parking_id,timeline,effective_at DESC,sequence DESC) WHERE correction_of IS NULL AND NOT reconstruction_limited;
CREATE TABLE engine_integration.history_timelines (
 parking_id text COLLATE "C" NOT NULL, timeline text COLLATE "C" NOT NULL,
 clock_domain text NOT NULL, first_effective timestamptz NOT NULL,last_effective timestamptz NOT NULL,
 dataset boolean NOT NULL DEFAULT false,
 closed boolean NOT NULL DEFAULT false,aggregate_until timestamptz,aggregated_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(parking_id,timeline));
CREATE TABLE engine_integration.history_partitions (
 day date PRIMARY KEY, relation_name text UNIQUE NOT NULL,
 state text NOT NULL DEFAULT 'open' CHECK(state IN ('open','sealed','detached','dropped')),
 verified_hash text, verified_count bigint, backup_id text, verified_at timestamptz);
CREATE FUNCTION engine_integration.ensure_partition(d date) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE n text := 'facts_' || to_char(d,'YYYYMMDD');
BEGIN
 IF d < (clock_timestamp() AT TIME ZONE 'UTC')::date - 7 OR d > (clock_timestamp() AT TIME ZONE 'UTC')::date + 7 THEN RAISE EXCEPTION 'partition date outside provisioning window'; END IF;
 PERFORM pg_advisory_xact_lock(421812,1);
 IF EXISTS(SELECT 1 FROM engine_integration.history_partitions WHERE day=d) THEN RETURN; END IF;
 EXECUTE format('CREATE TABLE engine_integration.%I PARTITION OF engine_integration.history_facts FOR VALUES FROM (%L) TO (%L)', n,d::text||' 00:00:00+00',(d+1)::text||' 00:00:00+00');
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='parkvision_history') THEN EXECUTE format('ALTER TABLE engine_integration.%I OWNER TO parkvision_history',n); END IF;
 INSERT INTO engine_integration.history_partitions(day,relation_name) VALUES(d,n);
END $$;
REVOKE ALL ON FUNCTION engine_integration.ensure_partition(date) FROM PUBLIC;
DO $$ BEGIN FOR i IN -1..7 LOOP PERFORM engine_integration.ensure_partition((clock_timestamp() AT TIME ZONE 'UTC')::date+i); END LOOP; END $$;
CREATE TABLE engine_integration.history_checkpoint (
 parking_id text COLLATE "C" PRIMARY KEY, sequence bigint NOT NULL DEFAULT 0,
 processed_until timestamptz, updated_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE engine_integration.catalog_history (
 parking_id text COLLATE "C" NOT NULL, revision integer NOT NULL, sequence bigint NOT NULL,
 PRIMARY KEY(parking_id,revision), FOREIGN KEY(parking_id,revision) REFERENCES public.catalog_revisions("ParkingId","Revision"));
CREATE TABLE engine_integration.history_dirty (
 parking_id text COLLATE "C" NOT NULL, window_start timestamptz NOT NULL,
 requested_sequence bigint NOT NULL DEFAULT 0, enqueued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(parking_id,window_start));
CREATE TABLE engine_integration.history_contributions (
 parking_id text COLLATE "C" NOT NULL, window_start timestamptz NOT NULL, key_hash text NOT NULL, key_json jsonb NOT NULL,
 free_us bigint NOT NULL, occupied_us bigint NOT NULL, unknown_us bigint NOT NULL, stale_us bigint NOT NULL, gap_us bigint NOT NULL, coverage_us bigint NOT NULL,
 high_water bigint NOT NULL, input_hash text NOT NULL, PRIMARY KEY(parking_id,window_start,key_hash));
CREATE INDEX history_contributions_keys ON engine_integration.history_contributions(parking_id,key_hash);
CREATE TABLE engine_integration.history_timezones (
 timezone text COLLATE "C" NOT NULL, tzdb text COLLATE "C" NOT NULL,
 serialized_rules text NOT NULL, rules_sha256 bytea NOT NULL CHECK(sha256(convert_to(serialized_rules,'UTF8'))=rules_sha256),
 PRIMARY KEY(timezone,tzdb));
CREATE TABLE engine_integration.history_dimensions (
 parking_id text COLLATE "C" NOT NULL, dimension text COLLATE "C" NOT NULL,
 map_id text COLLATE "C" NOT NULL, map_revision integer NOT NULL, map_sha256 text NOT NULL,
 configuration_revision integer NOT NULL, timezone text COLLATE "C" NOT NULL, tzdb text COLLATE "C" NOT NULL,
 clock_domain text NOT NULL, replay_run text NOT NULL, membership jsonb NOT NULL,
 PRIMARY KEY(parking_id,dimension),
 FOREIGN KEY(parking_id,configuration_revision) REFERENCES public.catalog_revisions("ParkingId","Revision"),
 FOREIGN KEY(map_id,map_revision,parking_id) REFERENCES public.map_parkings("MapId","Revision","ParkingId"),
 FOREIGN KEY(timezone,tzdb) REFERENCES engine_integration.history_timezones(timezone,tzdb));
CREATE TABLE engine_integration.history_contexts (
 context_hash text COLLATE "C" PRIMARY KEY, context jsonb NOT NULL);
CREATE TABLE engine_integration.history_intervals (
 parking_id text COLLATE "C" NOT NULL, slot_id text COLLATE "C" NOT NULL,
 run_id text COLLATE "C" NOT NULL,
 window_start timestamptz NOT NULL,
 start_at timestamptz NOT NULL, end_at timestamptz NOT NULL CHECK(end_at>start_at),
 state text NOT NULL CHECK(state IN ('free','occupied','unknown','stale','gap')),
 source_class text NOT NULL, quality text NOT NULL, context_hash text COLLATE "C" NOT NULL REFERENCES engine_integration.history_contexts,
 first_sequence bigint NOT NULL, last_sequence bigint NOT NULL,
 PRIMARY KEY(parking_id,window_start,slot_id,start_at,source_class,quality,run_id));
CREATE INDEX intervals_end ON engine_integration.history_intervals(end_at);
CREATE TABLE engine_integration.history_summaries (
 parking_id text COLLATE "C" NOT NULL, slot_id text COLLATE "C" NOT NULL DEFAULT '',
 bucket_kind text NOT NULL CHECK(bucket_kind IN ('parking_hour','slot_day','parking_day')),
 start_at timestamptz NOT NULL, end_at timestamptz NOT NULL CHECK(end_at>start_at),
 dimension text COLLATE "C" NOT NULL, source_class text NOT NULL, quality text NOT NULL,
 key_hash text NOT NULL,
 free_us bigint NOT NULL, occupied_us bigint NOT NULL, unknown_us bigint NOT NULL, stale_us bigint NOT NULL, gap_us bigint NOT NULL,
 coverage_us bigint NOT NULL, configured_us bigint NOT NULL,
 revision bigint NOT NULL, high_water bigint NOT NULL, input_hash text NOT NULL,
 algorithm text NOT NULL, timezone text NOT NULL, tzdb text NOT NULL,
 verified boolean NOT NULL DEFAULT false, correction_unresolved boolean NOT NULL DEFAULT false,
 PRIMARY KEY(parking_id,slot_id,bucket_kind,start_at,dimension,source_class,quality),
 FOREIGN KEY(parking_id,dimension) REFERENCES engine_integration.history_dimensions(parking_id,dimension),
 CHECK(free_us>=0 AND occupied_us>=0 AND unknown_us>=0 AND stale_us>=0 AND gap_us>=0),
 CHECK(free_us+occupied_us+unknown_us+stale_us+gap_us=configured_us),
 CHECK(coverage_us>=0 AND coverage_us<=configured_us));
CREATE INDEX summaries_end ON engine_integration.history_summaries(end_at);
CREATE TABLE engine_integration.history_verifications (
 parking_id text COLLATE "C" NOT NULL, high_water bigint NOT NULL, input_hash text NOT NULL,
 algorithm text NOT NULL, verified_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(parking_id,high_water));
CREATE TABLE engine_integration.restore_verifications (
 backup_id text PRIMARY KEY, manifest_hash text NOT NULL, restored_at timestamptz NOT NULL,
 verified_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE engine_integration.restore_partitions (
 backup_id text NOT NULL REFERENCES engine_integration.restore_verifications,
 day date NOT NULL, input_hash text NOT NULL, input_count bigint NOT NULL,
 summary_hash text NOT NULL, verified_before timestamptz NOT NULL,
 cleanup_before timestamptz NOT NULL, scope_runs jsonb NOT NULL DEFAULT '[]',
 verified_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(backup_id,day));
CREATE TABLE engine_integration.history_seeds (
 parking_id text COLLATE "C" NOT NULL, timeline text COLLATE "C" NOT NULL,
 sequence bigint NOT NULL, recorded_at timestamptz NOT NULL, effective_at timestamptz NOT NULL,
 kind text NOT NULL, context jsonb NOT NULL, rows jsonb NOT NULL,is_terminal boolean NOT NULL DEFAULT false,
 PRIMARY KEY(parking_id,timeline));
CREATE TABLE engine_integration.history_seals (
 parking_id text COLLATE "C" NOT NULL, timeline text COLLATE "C" NOT NULL,
 before_at timestamptz NOT NULL, processing_open boolean NOT NULL DEFAULT false, PRIMARY KEY(parking_id,timeline));
CREATE TABLE engine_integration.history_correction_audit (
 parking_id text COLLATE "C" NOT NULL, sequence bigint NOT NULL, correction_of bigint NOT NULL,
 request_id text COLLATE "C" NOT NULL, fingerprint bytea NOT NULL, UNIQUE(parking_id,request_id),
 source_ref text NOT NULL, source_sha256 text NOT NULL, unresolved boolean NOT NULL, dimension text,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(parking_id,sequence));
CREATE TABLE engine_integration.control_commands (
 command_id text PRIMARY KEY, agent_id text COLLATE "C" NOT NULL, parking_id text COLLATE "C" NOT NULL,
 command_wire bytea NOT NULL, result_wire bytea, deadline timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp());
