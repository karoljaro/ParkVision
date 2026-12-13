using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
namespace ParkVision.Api.Infrastructure.Migrations;

[DbContext(typeof(CatalogDb))]
[Migration("20261212220000_CatalogSealing")]
public sealed class CatalogSealing : Migration
{
    protected override void Up(MigrationBuilder m) => m.Sql("""
        ALTER TABLE catalog_revisions ADD CONSTRAINT catalog_full_pin UNIQUE ("ParkingId","Revision","MapId","MapRevision");
        ALTER TABLE parkings ADD CONSTRAINT parking_full_pin FOREIGN KEY ("Id","ConfigurationRevision","MapId","MapRevision") REFERENCES catalog_revisions("ParkingId","Revision","MapId","MapRevision");
        ALTER TABLE parkings ADD CONSTRAINT parking_pin_nulls CHECK (("ConfigurationRevision" IS NULL AND "MapId" IS NULL AND "MapRevision" IS NULL) OR ("ConfigurationRevision" IS NOT NULL AND "MapId" IS NOT NULL AND "MapRevision" IS NOT NULL));
        ALTER TABLE catalog_revisions ADD CONSTRAINT configuration_map_unique UNIQUE ("ParkingId","MapId","MapRevision");
        ALTER TABLE areas ADD CONSTRAINT area_full_pin FOREIGN KEY ("ParkingId","ConfigurationRevision","MapId","MapRevision") REFERENCES catalog_revisions("ParkingId","Revision","MapId","MapRevision");
        ALTER TABLE areas ADD CONSTRAINT area_full_scope UNIQUE ("ParkingId","ConfigurationRevision","MapId","MapRevision","Id");
        ALTER TABLE map_features ADD CONSTRAINT feature_full_area FOREIGN KEY ("ParkingId","ConfigurationRevision","MapId","Revision","AreaId") REFERENCES areas("ParkingId","ConfigurationRevision","MapId","MapRevision","Id");
        ALTER TABLE map_features ADD CONSTRAINT feature_full_scope UNIQUE ("ParkingId","ConfigurationRevision","MapId","Revision","AreaId","Id");
        ALTER TABLE map_features ADD CONSTRAINT feature_slot_member FOREIGN KEY ("ParkingId","ConfigurationRevision","SlotId") REFERENCES slot_memberships("ParkingId","ConfigurationRevision","SlotId") DEFERRABLE INITIALLY DEFERRED;
        ALTER TABLE access_points ADD CONSTRAINT access_full_feature FOREIGN KEY ("ParkingId","ConfigurationRevision","MapId","MapRevision","AreaId","FeatureId") REFERENCES map_features("ParkingId","ConfigurationRevision","MapId","Revision","AreaId","Id");
        -- No reusable 'building' flag: only the creating transaction can append.
        ALTER TABLE map_revisions ADD COLUMN build_transaction xid8 NOT NULL DEFAULT pg_current_xact_id();
        ALTER TABLE catalog_revisions ADD COLUMN build_transaction xid8 NOT NULL DEFAULT pg_current_xact_id();
        CREATE FUNCTION parkvision_build_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.build_transaction := pg_current_xact_id(); RETURN NEW; END $$;
        CREATE TRIGGER build_transaction BEFORE INSERT ON map_revisions FOR EACH ROW EXECUTE FUNCTION parkvision_build_transaction();
        CREATE FUNCTION parkvision_configuration_build() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NOT EXISTS(SELECT FROM map_revisions WHERE "Id"=NEW."MapId" AND "Revision"=NEW."MapRevision" AND build_transaction=pg_current_xact_id()) THEN RAISE EXCEPTION 'Map revision is sealed' USING ERRCODE='23000'; END IF;
          NEW.build_transaction := pg_current_xact_id(); RETURN NEW;
        END $$;
        CREATE TRIGGER build_transaction BEFORE INSERT ON catalog_revisions FOR EACH ROW EXECUTE FUNCTION parkvision_configuration_build();
        CREATE FUNCTION parkvision_sealed_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE owner_tx xid8;
        BEGIN
          IF TG_ARGV[0]='map' THEN
            SELECT build_transaction INTO owner_tx FROM map_revisions WHERE "Id"=NEW."MapId" AND "Revision"=NEW."Revision";
          ELSE
            SELECT build_transaction INTO owner_tx FROM catalog_revisions WHERE "ParkingId"=NEW."ParkingId" AND "Revision"=NEW."ConfigurationRevision";
          END IF;
          IF owner_tx IS DISTINCT FROM pg_current_xact_id() THEN RAISE EXCEPTION 'Revision is sealed' USING ERRCODE='23000'; END IF;
          RETURN NEW;
        END $$;
        DO $$ DECLARE t text; BEGIN
          FOREACH t IN ARRAY ARRAY['map_parkings','map_frames','map_features','map_projections'] LOOP
            EXECUTE format('CREATE TRIGGER sealed_insert BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION parkvision_sealed_insert(''map'')',t);
          END LOOP;
          FOREACH t IN ARRAY ARRAY['levels','sectors','areas','slot_memberships','camera_configurations','access_points'] LOOP
            EXECUTE format('CREATE TRIGGER sealed_insert BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION parkvision_sealed_insert(''configuration'')',t);
          END LOOP;
        END $$;
        """);
    protected override void Down(MigrationBuilder m) => throw new NotSupportedException("Restore backup to roll back sealed revisions.");
}
