using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
namespace ParkVision.Api.Modules.Management;

[DbContext(typeof(ManagementDb))]
[Migration("20261213001500_ManagementIntegrity")]
public sealed class ManagementIntegrity : Migration
{
    protected override void Up(MigrationBuilder m)=>m.Sql("""
        REVOKE ALL ON SCHEMA management FROM PUBLIC;
        CREATE TABLE management.runtime_bindings(parking_id text COLLATE "C" PRIMARY KEY REFERENCES public.parkings("Id"),agent_id text COLLATE "C" NOT NULL,manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),policy_sha256 text NOT NULL,configuration_revision integer NOT NULL,actor_id text NOT NULL REFERENCES management."AspNetUsers"("Id"),at timestamptz NOT NULL);
        ALTER TABLE management."Grants" ADD FOREIGN KEY ("ParkingId") REFERENCES public.parkings("Id");
        ALTER TABLE management."Drafts" ADD FOREIGN KEY ("ParkingId") REFERENCES public.parkings("Id");
        ALTER TABLE management."Drafts" ADD FOREIGN KEY ("CreatedBy") REFERENCES management."AspNetUsers"("Id");
        ALTER TABLE management."Approvals" ADD FOREIGN KEY ("ActorId") REFERENCES management."AspNetUsers"("Id");
        ALTER TABLE management."Deployments" ADD FOREIGN KEY ("ActorId") REFERENCES management."AspNetUsers"("Id");
        ALTER TABLE management."Deployments" ADD FOREIGN KEY ("ParkingId","ConfigurationRevision") REFERENCES public.catalog_revisions("ParkingId","Revision");
        ALTER TABLE management."Drafts" ADD CHECK ("Version">0 AND octet_length("Source")<=8388608 AND octet_length("Settings")<=65536);
        ALTER TABLE management."Drafts" ADD CHECK ("Sha256"=encode(sha256(convert_to('{"source_sha256":"'||encode(sha256("Source"),'hex')||'","settings_sha256":"'||encode(sha256("Settings"),'hex')||'"}','UTF8')),'hex'));
        CREATE FUNCTION management.guard_draft() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
          IF EXISTS(SELECT FROM management."Approvals" WHERE "DraftId"=OLD."Id") THEN RAISE EXCEPTION 'Approved draft is immutable' USING ERRCODE='23000'; END IF;
          IF TG_OP='UPDATE' AND (NEW."Id"<>OLD."Id" OR NEW."ParkingId"<>OLD."ParkingId" OR NEW."CreatedBy"<>OLD."CreatedBy" OR NEW."CreatedAt"<>OLD."CreatedAt" OR NEW."Version"<>OLD."Version"+1) THEN RAISE EXCEPTION 'Invalid draft version' USING ERRCODE='23000'; END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
        END $$;
        CREATE TRIGGER guard_draft BEFORE UPDATE OR DELETE ON management."Drafts" FOR EACH ROW EXECUTE FUNCTION management.guard_draft();
        CREATE FUNCTION management.guard_approval() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE d record; BEGIN
          SELECT * INTO d FROM management."Drafts" WHERE "Id"=NEW."DraftId" FOR UPDATE;
          IF NOT FOUND OR d."Version"<>NEW."Version" OR d."Sha256"<>NEW."Sha256" OR length(NEW."Comment") NOT BETWEEN 1 AND 2000 THEN RAISE EXCEPTION 'Approval must bind exact draft' USING ERRCODE='23000'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER guard_approval BEFORE INSERT ON management."Approvals" FOR EACH ROW EXECUTE FUNCTION management.guard_approval();
        CREATE FUNCTION management.guard_deployment() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
          IF NOT EXISTS(SELECT FROM management."Approvals" a JOIN management."Drafts" d ON d."Id"=a."DraftId" WHERE a."DraftId"=NEW."DraftId" AND d."ParkingId"=NEW."ParkingId") THEN RAISE EXCEPTION 'Deployment scope mismatch' USING ERRCODE='23000'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER guard_deployment BEFORE INSERT ON management."Deployments" FOR EACH ROW EXECUTE FUNCTION management.guard_deployment();
        CREATE TRIGGER immutable_audit BEFORE UPDATE OR DELETE ON management."Audit" FOR EACH ROW EXECUTE FUNCTION public.parkvision_immutable();
        CREATE TRIGGER immutable_approval BEFORE UPDATE OR DELETE ON management."Approvals" FOR EACH ROW EXECUTE FUNCTION public.parkvision_immutable();
        CREATE TRIGGER immutable_deployment BEFORE UPDATE OR DELETE ON management."Deployments" FOR EACH ROW EXECUTE FUNCTION public.parkvision_immutable();
        """);
    protected override void Down(MigrationBuilder m)=>throw new NotSupportedException("Restore backup to roll back approvals.");
}
