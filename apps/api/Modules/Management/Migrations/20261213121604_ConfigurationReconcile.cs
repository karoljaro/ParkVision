using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace ParkVision.Api.Modules.Management.Migrations;

/// <inheritdoc />
public partial class _20261213121604_ConfigurationReconcile : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AddColumn<string>(
            name: "RuntimePackageSha256",
            schema: "management",
            table: "Approvals",
            type: "text",
            nullable: true);
        migrationBuilder.Sql("""
-- Remove the historical cheap password verifiers, including expired rows.
DELETE FROM management."Receipts" WHERE "Operation"='create_user' OR "Operation" LIKE 'reset_password/%';
CREATE TABLE management.draft_packages(
 draft_id uuid PRIMARY KEY REFERENCES management."Drafts"("Id"),parking_id text COLLATE "C" NOT NULL REFERENCES public.parkings("Id"),
 agent_id text COLLATE "C" NOT NULL,sha256 text NOT NULL,profile_sha256 text NOT NULL CHECK(profile_sha256 ~ '^[0-9a-f]{64}$'),
 wire bytea NOT NULL CHECK(octet_length(wire) BETWEEN 1 AND 16777216),CHECK(sha256=encode(sha256(wire),'hex')));
CREATE FUNCTION management.guard_package() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE d record; BEGIN
 SELECT * INTO d FROM management."Drafts" WHERE "Id"=COALESCE(NEW.draft_id,OLD.draft_id) FOR UPDATE;
 IF EXISTS(SELECT FROM management."Approvals" WHERE "DraftId"=d."Id") THEN RAISE EXCEPTION 'Approved package is immutable' USING ERRCODE='23000'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF d."ParkingId" IS DISTINCT FROM NEW.parking_id OR (TG_OP='UPDATE' AND NEW.draft_id<>OLD.draft_id) THEN RAISE EXCEPTION 'Package scope mismatch' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_package BEFORE INSERT OR UPDATE OR DELETE ON management.draft_packages FOR EACH ROW EXECUTE FUNCTION management.guard_package();
CREATE OR REPLACE FUNCTION management.guard_approval() RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE d record; p text; BEGIN
 SELECT * INTO d FROM management."Drafts" WHERE "Id"=NEW."DraftId" FOR UPDATE;
 IF NOT FOUND OR d."Version"<>NEW."Version" OR d."Sha256"<>NEW."Sha256" OR length(NEW."Comment") NOT BETWEEN 1 AND 2000 THEN RAISE EXCEPTION 'Approval must bind exact draft' USING ERRCODE='23000'; END IF;
 SELECT sha256 INTO p FROM management.draft_packages WHERE draft_id=NEW."DraftId";
 IF p IS DISTINCT FROM NEW."RuntimePackageSha256" THEN RAISE EXCEPTION 'Approval must bind exact runtime package' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END $$;
CREATE TABLE management.deployment_runtime(
 deployment_id uuid PRIMARY KEY REFERENCES management."Deployments"("Id"),parking_id text COLLATE "C" NOT NULL REFERENCES public.parkings("Id"),
 agent_id text COLLATE "C" NOT NULL,sha256 text NOT NULL,wire bytea NOT NULL CHECK(octet_length(wire) BETWEEN 1 AND 16777216),
 epoch uuid NOT NULL,generation numeric(20,0) NOT NULL CHECK(generation BETWEEN 1 AND 18446744073709551615),command_id text NOT NULL,deadline timestamptz NOT NULL,
 status text NOT NULL CHECK(status IN ('reconciling','active','activation_failed')),desired_state text NOT NULL CHECK(desired_state IN ('running','stopped')),
 observed_wire bytea CHECK(octet_length(observed_wire)<=65536),failure_code text,CHECK(sha256=encode(sha256(wire),'hex')));
CREATE INDEX ON management.deployment_runtime(command_id);
CREATE FUNCTION management.guard_runtime_package() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
 IF TG_OP='UPDATE' AND (NEW.deployment_id,NEW.parking_id,NEW.agent_id,NEW.sha256,NEW.wire) IS DISTINCT FROM (OLD.deployment_id,OLD.parking_id,OLD.agent_id,OLD.sha256,OLD.wire) THEN RAISE EXCEPTION 'Immutable deployment package' USING ERRCODE='23000'; END IF;
 IF NOT EXISTS(SELECT FROM management."Deployments" d JOIN management.draft_packages p ON p.draft_id=d."DraftId" WHERE d."Id"=NEW.deployment_id AND p.parking_id=NEW.parking_id AND p.agent_id=NEW.agent_id AND p.sha256=NEW.sha256) THEN RAISE EXCEPTION 'Deployment package mismatch' USING ERRCODE='23000'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_runtime_package BEFORE INSERT OR UPDATE ON management.deployment_runtime FOR EACH ROW EXECUTE FUNCTION management.guard_runtime_package();
ALTER TABLE engine_integration.control_commands ADD COLUMN deployment_id uuid REFERENCES management."Deployments"("Id");
""");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        throw new NotSupportedException("Restore backup to roll back configuration packages.");
    }
}
