using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace ParkVision.Api.Infrastructure.Migrations;

[DbContext(typeof(CatalogDb))]
[Migration("20261212013000_HistoryRepair")]
public sealed class HistoryRepair:Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)=>migrationBuilder.Sql("""
        ALTER TABLE engine_integration.history_dirty ADD COLUMN retry_after timestamptz NOT NULL DEFAULT '-infinity',ADD COLUMN attempts integer NOT NULL DEFAULT 0,ADD COLUMN last_error text;
        ALTER TABLE engine_integration.restore_partitions ADD COLUMN verification_version smallint NOT NULL DEFAULT 1;
        CREATE INDEX facts_terminal_owner ON engine_integration.history_facts(parking_id,(context->>'session_id'),sequence) WHERE is_terminal AND correction_of IS NULL;
        CREATE TABLE engine_integration.history_work(
         parking_id text COLLATE "C" NOT NULL,window_start timestamptz NOT NULL,high_water bigint NOT NULL,requested_sequence bigint NOT NULL,
         next_at timestamptz NOT NULL,horizon_at timestamptz NOT NULL,input_hash text NOT NULL DEFAULT '',updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(parking_id,window_start));
        CREATE TABLE engine_integration.history_stage_intervals(LIKE engine_integration.history_intervals INCLUDING DEFAULTS INCLUDING CONSTRAINTS);
        ALTER TABLE engine_integration.history_stage_intervals ADD PRIMARY KEY(parking_id,window_start,slot_id,start_at,source_class,quality,run_id),ADD FOREIGN KEY(parking_id,window_start) REFERENCES engine_integration.history_work ON DELETE CASCADE;
        CREATE TABLE engine_integration.history_stage_contributions(
         parking_id text COLLATE "C" NOT NULL,window_start timestamptz NOT NULL,slice_start timestamptz NOT NULL,key_hash text NOT NULL,key_json jsonb NOT NULL,
         free_us bigint NOT NULL,occupied_us bigint NOT NULL,unknown_us bigint NOT NULL,stale_us bigint NOT NULL,gap_us bigint NOT NULL,coverage_us bigint NOT NULL,
         PRIMARY KEY(parking_id,window_start,slice_start,key_hash),FOREIGN KEY(parking_id,window_start) REFERENCES engine_integration.history_work ON DELETE CASCADE);
        CREATE TABLE engine_integration.history_final_totals(
         parking_id text COLLATE "C" NOT NULL,key_hash text NOT NULL,key_json jsonb NOT NULL,
         free_us bigint NOT NULL,occupied_us bigint NOT NULL,unknown_us bigint NOT NULL,stale_us bigint NOT NULL,gap_us bigint NOT NULL,coverage_us bigint NOT NULL,
         PRIMARY KEY(parking_id,key_hash));
        CREATE VIEW engine_integration.history_source_context AS SELECT parking_id,sequence,payload->'context' AS context FROM engine_integration.outbox;
        REVOKE ALL ON engine_integration.history_source_context FROM PUBLIC;
        DO $$ BEGIN
         IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='parkvision_ingest') THEN
          GRANT SELECT,INSERT,UPDATE,DELETE ON engine_integration.history_work,engine_integration.history_stage_intervals,engine_integration.history_stage_contributions TO parkvision_ingest;
         END IF;
         IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='parkvision_history') THEN
          GRANT SELECT ON engine_integration.history_source_context TO parkvision_history;
          ALTER TABLE engine_integration.history_work OWNER TO parkvision_history;
          ALTER TABLE engine_integration.history_stage_intervals OWNER TO parkvision_history;
          ALTER TABLE engine_integration.history_stage_contributions OWNER TO parkvision_history;
          ALTER TABLE engine_integration.history_final_totals OWNER TO parkvision_history;
         END IF;
        END $$;
        """);
    protected override void Down(MigrationBuilder migrationBuilder)=>migrationBuilder.Sql("""
        DROP VIEW engine_integration.history_source_context;
        DROP TABLE engine_integration.history_stage_intervals,engine_integration.history_stage_contributions,engine_integration.history_work,engine_integration.history_final_totals;
        DROP INDEX engine_integration.facts_terminal_owner;
        ALTER TABLE engine_integration.history_dirty DROP COLUMN retry_after,DROP COLUMN attempts,DROP COLUMN last_error;
        ALTER TABLE engine_integration.restore_partitions DROP COLUMN verification_version;
        """);
}
