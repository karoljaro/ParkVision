-- Separate maintenance identity: ownership is restricted to history objects.
SELECT format('CREATE ROLE parkvision_history LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS', :'history_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='parkvision_history') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO parkvision_history',current_database()) \gexec
GRANT USAGE,CREATE ON SCHEMA engine_integration TO parkvision_history;
GRANT USAGE ON SCHEMA public TO parkvision_history;
GRANT SELECT ON public.map_revisions,public.catalog_revisions,public.slot_memberships,public.camera_configurations TO parkvision_history;
GRANT SELECT ON engine_integration.installation,engine_integration.authority,engine_integration.current_state,engine_integration.inbox TO parkvision_history;
GRANT UPDATE(instance) ON engine_integration.installation TO parkvision_history;
GRANT UPDATE(history_sequence) ON engine_integration.authority TO parkvision_history;
GRANT UPDATE(envelope_wire) ON engine_integration.inbox TO parkvision_history;
GRANT SELECT ON engine_integration.history_source_context TO parkvision_history;
GRANT INSERT ON engine_integration.outbox TO parkvision_history;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['history_facts','history_partitions','history_checkpoint','history_dirty','history_intervals','history_contributions','history_summaries','history_verifications','restore_verifications','restore_partitions','history_seeds','history_seals','history_correction_audit','history_dimensions','history_timezones','history_timelines','history_contexts','history_work','history_stage_intervals','history_stage_contributions','history_final_totals'] LOOP
  EXECUTE format('ALTER TABLE engine_integration.%I OWNER TO parkvision_history',t);
 END LOOP;
 FOR t IN SELECT relation_name FROM engine_integration.history_partitions WHERE state<>'dropped' LOOP
  EXECUTE format('ALTER TABLE engine_integration.%I OWNER TO parkvision_history',t);
 END LOOP;
END $$;
