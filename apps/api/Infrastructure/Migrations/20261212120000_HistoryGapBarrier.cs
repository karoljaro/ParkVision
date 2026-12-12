using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace ParkVision.Api.Infrastructure.Migrations;

[DbContext(typeof(CatalogDb))]
[Migration("20261212120000_HistoryGapBarrier")]
public sealed class HistoryGapBarrier:Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)=>migrationBuilder.Sql("""
        SELECT pg_advisory_xact_lock(421812,2);
        ALTER TABLE engine_integration.history_contributions ADD COLUMN algorithm text NOT NULL DEFAULT 'occupancy-duration-v1';
        ALTER TABLE engine_integration.history_final_totals ADD COLUMN algorithm text NOT NULL DEFAULT 'occupancy-duration-v1';
        ALTER TABLE engine_integration.history_work ADD COLUMN algorithm text NOT NULL DEFAULT 'occupancy-duration-v1';
        INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence)
         SELECT parking_id,window_start,requested_sequence FROM engine_integration.history_work
         ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=GREATEST(engine_integration.history_dirty.requested_sequence,EXCLUDED.requested_sequence);
        DELETE FROM engine_integration.history_work;
        UPDATE engine_integration.history_summaries SET verified=false;
        DELETE FROM engine_integration.restore_partitions;
        DELETE FROM engine_integration.restore_verifications;
        INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence)
         SELECT parking_id,window_start,max(sequence) FROM (
          SELECT parking_id,window_start,high_water sequence FROM engine_integration.history_contributions
          UNION ALL SELECT parking_id,date_bin('5 minutes',effective_at,'2000-01-01'::timestamptz),sequence FROM engine_integration.history_facts WHERE NOT reconstruction_limited) x
         GROUP BY parking_id,window_start
         ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=GREATEST(engine_integration.history_dirty.requested_sequence,EXCLUDED.requested_sequence),retry_after='-infinity',last_error=NULL;
        """);
    protected override void Down(MigrationBuilder migrationBuilder)=>migrationBuilder.Sql("""
        DELETE FROM engine_integration.history_work;
        UPDATE engine_integration.history_summaries SET verified=false;
        DELETE FROM engine_integration.restore_partitions;
        DELETE FROM engine_integration.restore_verifications;
        ALTER TABLE engine_integration.history_contributions DROP COLUMN algorithm;
        ALTER TABLE engine_integration.history_final_totals DROP COLUMN algorithm;
        ALTER TABLE engine_integration.history_work DROP COLUMN algorithm;
        """);
}
