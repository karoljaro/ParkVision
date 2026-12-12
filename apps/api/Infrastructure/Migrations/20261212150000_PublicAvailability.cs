using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
namespace ParkVision.Api.Infrastructure.Migrations;

[DbContext(typeof(CatalogDb))]
[Migration("20261212150000_PublicAvailability")]
public sealed class PublicAvailability : Migration
{
    protected override void Up(MigrationBuilder m) => m.Sql("""
        ALTER TABLE engine_integration.current_state ADD COLUMN diagnostics jsonb NOT NULL DEFAULT '[]';
        CREATE TABLE engine_integration.availability_streams(
         parking_id text COLLATE "C" PRIMARY KEY REFERENCES public.parkings("Id"),
         epoch uuid NOT NULL, sequence bigint NOT NULL DEFAULT 0, floor bigint NOT NULL DEFAULT 0,
         outbox_checkpoint bigint NOT NULL DEFAULT 0, signature text NOT NULL DEFAULT '',
         updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
         CHECK(floor>=0 AND sequence>=floor AND outbox_checkpoint>=0));
        CREATE TABLE engine_integration.availability_changes(
         parking_id text COLLATE "C" NOT NULL REFERENCES engine_integration.availability_streams ON DELETE CASCADE,
         epoch uuid NOT NULL, sequence bigint NOT NULL, payload bytea NOT NULL CHECK(octet_length(payload)<=8388608),
         safety_key text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
         PRIMARY KEY(parking_id,sequence));
        CREATE INDEX availability_changes_age ON engine_integration.availability_changes(parking_id,recorded_at);
        CREATE TABLE engine_integration.outbox_contexts(
         context_hash text PRIMARY KEY, context jsonb NOT NULL);
        CREATE TABLE engine_integration.outbox_context_index(
         parking_id text COLLATE "C" NOT NULL, sequence bigint NOT NULL,
         context_hash text NOT NULL REFERENCES engine_integration.outbox_contexts,
         PRIMARY KEY(parking_id,sequence));
        CREATE OR REPLACE VIEW engine_integration.history_source_context AS
         SELECT parking_id,sequence,payload->'context' AS context FROM engine_integration.outbox
         UNION ALL SELECT i.parking_id,i.sequence,c.context FROM engine_integration.outbox_context_index i
          JOIN engine_integration.outbox_contexts c USING(context_hash);
        -- No time-only deletion of retry identities. Old fenced envelopes/withdrawal wire
        -- can be compacted; fingerprints, receipts, run and generation fences survive.
        ALTER TABLE engine_integration.withdrawals ALTER COLUMN request_wire DROP NOT NULL;
        """);
    protected override void Down(MigrationBuilder m) => throw new NotSupportedException("Restore backup to roll back M3; compacted wire cannot be reconstructed.");
}
