-- Run as database owner; supply runtime_password through psql, never in source control.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('CREATE ROLE parkvision_ingest LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS', :'runtime_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='parkvision_ingest') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO parkvision_ingest',current_database()) \gexec
GRANT USAGE ON SCHEMA public,engine_integration TO parkvision_ingest;
GRANT SELECT ON public.parkings,public.map_revisions,public.catalog_revisions,public.camera_configurations,public.slot_memberships TO parkvision_ingest;
GRANT SELECT ON ALL TABLES IN SCHEMA engine_integration TO parkvision_ingest;
-- SELECT FOR SHARE requires UPDATE on a column; grant a harmless explicit column.
GRANT UPDATE(instance,started_at) ON engine_integration.installation TO parkvision_ingest;
GRANT UPDATE(lock_token) ON engine_integration.enrollments,engine_integration.grants TO parkvision_ingest;
GRANT INSERT,UPDATE ON engine_integration.authority,engine_integration.history_checkpoint TO parkvision_ingest;
GRANT INSERT ON engine_integration.runs,engine_integration.inbox,engine_integration.withdrawals,engine_integration.outbox,engine_integration.history_facts TO parkvision_ingest;
GRANT INSERT ON engine_integration.catalog_history TO parkvision_ingest;
GRANT INSERT ON engine_integration.history_timezones,engine_integration.history_dimensions,engine_integration.history_contexts TO parkvision_ingest;
GRANT INSERT,UPDATE ON engine_integration.history_timelines TO parkvision_ingest;
GRANT INSERT,UPDATE,DELETE ON engine_integration.current_state,engine_integration.history_dirty,engine_integration.history_intervals,engine_integration.history_contributions,engine_integration.history_summaries,engine_integration.history_verifications TO parkvision_ingest;
GRANT SELECT,INSERT,UPDATE,DELETE ON engine_integration.history_work,engine_integration.history_stage_intervals,engine_integration.history_stage_contributions TO parkvision_ingest;
GRANT UPDATE(result_wire) ON engine_integration.control_commands TO parkvision_ingest;
GRANT EXECUTE ON FUNCTION engine_integration.ensure_partition(date) TO parkvision_ingest;
REVOKE ALL ON SCHEMA engine_integration FROM parkvision_public;

-- M3 public projection/replay, no new catalog writer privileges.
GRANT SELECT ON public.areas TO parkvision_ingest;
GRANT INSERT,UPDATE,DELETE ON engine_integration.availability_streams,engine_integration.availability_changes TO parkvision_ingest;
GRANT INSERT ON engine_integration.outbox_contexts,engine_integration.outbox_context_index TO parkvision_ingest;
GRANT DELETE ON engine_integration.outbox TO parkvision_ingest;
