-- Run after catalog + management migrations and other role scripts, as owner.
-- This single-installation academic deployment has parking scopes, not tenants.
REVOKE ALL ON SCHEMA management FROM PUBLIC;
SELECT format('CREATE ROLE parkvision_operator LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS', :'operator_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='parkvision_operator') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO parkvision_operator',current_database()) \gexec
GRANT USAGE ON SCHEMA public,management,engine_integration TO parkvision_operator;
GRANT SELECT ON public."__EFMigrationsHistory" TO parkvision_operator;
GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA management TO parkvision_operator;
GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA management TO parkvision_operator;
GRANT SELECT,INSERT ON parkings,slots,cameras,map_revisions,map_parkings,catalog_revisions,map_frames,levels,sectors,areas,slot_memberships,map_features,camera_configurations,access_points,map_projections TO parkvision_operator;
GRANT UPDATE ON parkings TO parkvision_operator;
GRANT SELECT ON ALL TABLES IN SCHEMA engine_integration TO parkvision_operator;
GRANT UPDATE(instance) ON engine_integration.installation TO parkvision_operator;
GRANT INSERT ON engine_integration.grants TO parkvision_operator;
GRANT UPDATE(lock_token) ON engine_integration.enrollments TO parkvision_operator;
GRANT UPDATE(policy,enabled,lock_token) ON engine_integration.grants TO parkvision_operator;
GRANT INSERT,UPDATE ON engine_integration.authority,engine_integration.history_checkpoint,engine_integration.history_timelines,engine_integration.history_dirty TO parkvision_operator;
GRANT INSERT ON engine_integration.history_timezones,engine_integration.history_facts,engine_integration.outbox,engine_integration.catalog_history,engine_integration.control_commands TO parkvision_operator;
GRANT DELETE ON engine_integration.current_state TO parkvision_operator;
GRANT EXECUTE ON FUNCTION engine_integration.ensure_partition(date) TO parkvision_operator;
-- Scope is always SET LOCAL inside a transaction by the authenticated service.
-- No default scope: a pooled connection outside a request cannot read/write catalog.
DO $$ DECLARE t text; predicate text; r text; BEGIN
 FOREACH t IN ARRAY ARRAY['parkings','slots','cameras','catalog_revisions','levels','sectors','areas','slot_memberships','camera_configurations','access_points','map_features','map_parkings','map_projections','map_revisions','map_frames'] LOOP
  IF t='parkings' THEN predicate := '"Id"=current_setting(''parkvision.parking'',true)';
  ELSIF t='map_revisions' THEN predicate := '"Id"=current_setting(''parkvision.map'',true)';
  ELSIF t='map_frames' THEN predicate := '"MapId"=current_setting(''parkvision.map'',true)';
  ELSE predicate := '"ParkingId"=current_setting(''parkvision.parking'',true)'; END IF;
  EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('DROP POLICY IF EXISTS operator_scope ON public.%I',t);
  EXECUTE format('CREATE POLICY operator_scope ON public.%I TO parkvision_operator USING (current_setting(''parkvision.parking'',true)=''*'' OR (%s)) WITH CHECK (current_setting(''parkvision.parking'',true)=''*'' OR (%s))',t,predicate,predicate);
  -- Existing machine/history roles retain their accepted independent boundary.
  FOREACH r IN ARRAY ARRAY['parkvision_ingest','parkvision_history'] LOOP
   IF EXISTS(SELECT FROM pg_roles WHERE rolname=r) THEN
    EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I',r||'_read',t);
    EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT TO %I USING (true)',r||'_read',t,r);
   END IF;
  END LOOP;
  IF t=ANY(ARRAY['parkings','map_projections','slot_memberships','access_points','areas']) AND EXISTS(SELECT FROM pg_roles WHERE rolname='parkvision_public') THEN
   EXECUTE format('DROP POLICY IF EXISTS public_visibility ON public.%I',t);
   IF t='parkings' THEN predicate := '"Published"'; ELSE predicate := format('EXISTS(SELECT FROM public.parkings p WHERE p."Id"=%I."ParkingId" AND p."Published")',t); END IF;
   EXECUTE format('CREATE POLICY public_visibility ON public.%I FOR SELECT TO parkvision_public USING (%s)',t,predicate);
  END IF;
 END LOOP;
END $$;
REVOKE UPDATE,DELETE ON management."Audit",management."Approvals",management."Deployments" FROM parkvision_operator;

DO $$ DECLARE t text; predicate text; BEGIN
 FOREACH t IN ARRAY ARRAY['Drafts','Approvals','Deployments','runtime_bindings','draft_packages','deployment_runtime','Audit'] LOOP
  IF t='Approvals' THEN predicate:='EXISTS(SELECT FROM management."Drafts" d WHERE d."Id"="DraftId" AND d."ParkingId"=current_setting(''parkvision.parking'',true))';
  ELSIF t=ANY(ARRAY['runtime_bindings','draft_packages','deployment_runtime']) THEN predicate:='parking_id=current_setting(''parkvision.parking'',true)';
  ELSE predicate:='"ParkingId"=current_setting(''parkvision.parking'',true)'; END IF;
  EXECUTE format('ALTER TABLE management.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('DROP POLICY IF EXISTS operator_scope ON management.%I',t);
  EXECUTE format('CREATE POLICY operator_scope ON management.%I TO parkvision_operator USING (current_setting(''parkvision.parking'',true)=''*'' OR (%s)) WITH CHECK (current_setting(''parkvision.parking'',true)=''*'' OR (%s))',t,predicate,predicate);
 END LOOP;
END $$;
-- Authentication failures have no selected parking; audit remains append-only.
DROP POLICY IF EXISTS append_audit ON management."Audit";
CREATE POLICY append_audit ON management."Audit" FOR INSERT TO parkvision_operator WITH CHECK (true);

DROP POLICY IF EXISTS actor_audit ON management."Audit";
CREATE POLICY actor_audit ON management."Audit" FOR SELECT TO parkvision_operator USING ("ActorId"=current_setting('parkvision.actor',true));

-- Typed artifact/reconcile access for the existing mTLS ingest service. No Identity credentials.
GRANT USAGE ON SCHEMA management TO parkvision_ingest;
GRANT SELECT ON management."Deployments",management."Approvals",management.draft_packages,management.deployment_runtime TO parkvision_ingest;
GRANT INSERT,UPDATE ON management.deployment_runtime TO parkvision_ingest;
GRANT INSERT ON management."Audit",engine_integration.grants,engine_integration.control_commands TO parkvision_ingest;
GRANT UPDATE(policy,enabled) ON engine_integration.grants TO parkvision_ingest;
GRANT SELECT ON public.map_projections TO parkvision_ingest;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['Approvals','Deployments','draft_packages','deployment_runtime'] LOOP
  EXECUTE format('DROP POLICY IF EXISTS machine_configuration ON management.%I',t);
  EXECUTE format('CREATE POLICY machine_configuration ON management.%I TO parkvision_ingest USING (true) WITH CHECK (true)',t);
 END LOOP;
END $$;
DROP POLICY IF EXISTS machine_audit ON management."Audit";
CREATE POLICY machine_audit ON management."Audit" FOR INSERT TO parkvision_ingest WITH CHECK (true);

-- M5 facade reads only authenticated immutable drafts and approved entrances.
GRANT SELECT ON management."Drafts",public.access_points TO parkvision_ingest;
DROP POLICY IF EXISTS machine_routing ON management."Drafts";
CREATE POLICY machine_routing ON management."Drafts" FOR SELECT TO parkvision_ingest USING (true);
GRANT DELETE ON engine_integration.control_commands TO parkvision_ingest;

-- M2.3 read models. The worker runs as ingest or the owning history role.
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['history_intervals','history_summaries','history_dimensions'] LOOP
  EXECUTE format('ALTER TABLE engine_integration.%I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('DROP POLICY IF EXISTS worker_history ON engine_integration.%I',t);
  EXECUTE format('CREATE POLICY worker_history ON engine_integration.%I TO parkvision_ingest USING (true) WITH CHECK(true)',t);
  EXECUTE format('DROP POLICY IF EXISTS operator_history ON engine_integration.%I',t);
  EXECUTE format('CREATE POLICY operator_history ON engine_integration.%I FOR SELECT TO parkvision_operator USING (current_setting(''parkvision.parking'',true) IN (''*'',parking_id))',t);
 END LOOP;
END $$;
