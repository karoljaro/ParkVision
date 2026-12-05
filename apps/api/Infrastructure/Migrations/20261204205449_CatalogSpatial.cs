using System;
using Microsoft.EntityFrameworkCore.Migrations;
using NetTopologySuite.Geometries;

#nullable disable

namespace ParkVision.Api.Infrastructure.Migrations;

/// <inheritdoc />
public partial class _20261204205449_CatalogSpatial : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.CreateTable(
            name: "map_revisions",
            columns: table => new
            {
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                SourceSchemaVersion = table.Column<int>(type: "integer", nullable: false),
                SourceSha256 = table.Column<string>(type: "text", nullable: false),
                SourceBytes = table.Column<byte[]>(type: "bytea", nullable: false),
                Classification = table.Column<string>(type: "text", nullable: false),
                ImportedAt = table.Column<DateTime>(type: "timestamp with time zone", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_map_revisions", x => new { x.Id, x.Revision });
                table.CheckConstraint("map_revision_positive", "\"Revision\">0 AND \"SourceSchemaVersion\"=1");
                table.CheckConstraint("map_size", "octet_length(\"SourceBytes\") <= 8388608");
            });

        migrationBuilder.CreateTable(
            name: "map_frames",
            columns: table => new
            {
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Kind = table.Column<string>(type: "text", nullable: false),
                Units = table.Column<string>(type: "text", nullable: false),
                Axes = table.Column<string>(type: "text", nullable: false),
                PrivateReference = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_map_frames", x => new { x.MapId, x.Revision, x.Id });
                table.ForeignKey(
                    name: "FK_map_frames_map_revisions_MapId_Revision",
                    columns: x => new { x.MapId, x.Revision },
                    principalTable: "map_revisions",
                    principalColumns: new[] { "Id", "Revision" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "access_points",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                MapRevision = table.Column<int>(type: "integer", nullable: false),
                Kind = table.Column<string>(type: "text", nullable: false),
                AreaId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                FeatureId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Status = table.Column<string>(type: "text", nullable: false),
                Location = table.Column<Point>(type: "geography(Point,4326)", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_access_points", x => new { x.ParkingId, x.ConfigurationRevision, x.Id });
            });

        migrationBuilder.CreateTable(
            name: "areas",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Name = table.Column<string>(type: "text", nullable: false),
                LevelId = table.Column<string>(type: "text", nullable: true, collation: "C"),
                SectorId = table.Column<string>(type: "text", nullable: true, collation: "C"),
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                MapRevision = table.Column<int>(type: "integer", nullable: false),
                FrameId = table.Column<string>(type: "text", nullable: false, collation: "C")
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_areas", x => new { x.ParkingId, x.ConfigurationRevision, x.Id });
                table.UniqueConstraint("AK_areas_MapId_MapRevision_ParkingId_Id", x => new { x.MapId, x.MapRevision, x.ParkingId, x.Id });
                table.ForeignKey(
                    name: "FK_areas_map_frames_MapId_MapRevision_FrameId",
                    columns: x => new { x.MapId, x.MapRevision, x.FrameId },
                    principalTable: "map_frames",
                    principalColumns: new[] { "MapId", "Revision", "Id" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "camera_configurations",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                CameraId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                SourceRevision = table.Column<int>(type: "integer", nullable: false),
                SourceSha256 = table.Column<string>(type: "text", nullable: false),
                PrivateJson = table.Column<string>(type: "jsonb", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_camera_configurations", x => new { x.ParkingId, x.ConfigurationRevision, x.CameraId });
            });

        migrationBuilder.CreateTable(
            name: "cameras",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C")
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_cameras", x => new { x.ParkingId, x.Id });
            });

        migrationBuilder.CreateTable(
            name: "catalog_revisions",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                EffectiveFrom = table.Column<DateTime>(type: "timestamp with time zone", nullable: false),
                TimeZone = table.Column<string>(type: "text", nullable: false),
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                MapRevision = table.Column<int>(type: "integer", nullable: false),
                ConfigurationSha256 = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_catalog_revisions", x => new { x.ParkingId, x.Revision });
            });

        migrationBuilder.CreateTable(
            name: "levels",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Name = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_levels", x => new { x.ParkingId, x.ConfigurationRevision, x.Id });
                table.ForeignKey(
                    name: "FK_levels_catalog_revisions_ParkingId_ConfigurationRevision",
                    columns: x => new { x.ParkingId, x.ConfigurationRevision },
                    principalTable: "catalog_revisions",
                    principalColumns: new[] { "ParkingId", "Revision" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "parkings",
            columns: table => new
            {
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Name = table.Column<string>(type: "text", nullable: false, collation: "C"),
                TimeZone = table.Column<string>(type: "text", nullable: false),
                Address = table.Column<string>(type: "text", nullable: true),
                Location = table.Column<Point>(type: "geography(Point,4326)", nullable: true),
                Published = table.Column<bool>(type: "boolean", nullable: false),
                Audience = table.Column<string>(type: "text", nullable: false),
                MapId = table.Column<string>(type: "text", nullable: true, collation: "C"),
                MapRevision = table.Column<int>(type: "integer", nullable: true),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_parkings", x => x.Id);
                table.ForeignKey(
                    name: "FK_parkings_catalog_revisions_Id_ConfigurationRevision",
                    columns: x => new { x.Id, x.ConfigurationRevision },
                    principalTable: "catalog_revisions",
                    principalColumns: new[] { "ParkingId", "Revision" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "sectors",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Name = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_sectors", x => new { x.ParkingId, x.ConfigurationRevision, x.Id });
                table.ForeignKey(
                    name: "FK_sectors_catalog_revisions_ParkingId_ConfigurationRevision",
                    columns: x => new { x.ParkingId, x.ConfigurationRevision },
                    principalTable: "catalog_revisions",
                    principalColumns: new[] { "ParkingId", "Revision" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "map_parkings",
            columns: table => new
            {
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C")
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_map_parkings", x => new { x.MapId, x.Revision, x.ParkingId });
                table.ForeignKey(
                    name: "FK_map_parkings_map_revisions_MapId_Revision",
                    columns: x => new { x.MapId, x.Revision },
                    principalTable: "map_revisions",
                    principalColumns: new[] { "Id", "Revision" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_map_parkings_parkings_ParkingId",
                    column: x => x.ParkingId,
                    principalTable: "parkings",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "slots",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Label = table.Column<string>(type: "text", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_slots", x => new { x.ParkingId, x.Id });
                table.ForeignKey(
                    name: "FK_slots_parkings_ParkingId",
                    column: x => x.ParkingId,
                    principalTable: "parkings",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "map_projections",
            columns: table => new
            {
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Audience = table.Column<string>(type: "text", nullable: false),
                RepresentationVersion = table.Column<int>(type: "integer", nullable: false),
                RepresentationSha256 = table.Column<string>(type: "text", nullable: false),
                Bytes = table.Column<byte[]>(type: "bytea", nullable: false),
                GeoJsonBytes = table.Column<byte[]>(type: "bytea", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_map_projections", x => new { x.MapId, x.Revision, x.ParkingId, x.Audience });
                table.ForeignKey(
                    name: "FK_map_projections_map_parkings_MapId_Revision_ParkingId",
                    columns: x => new { x.MapId, x.Revision, x.ParkingId },
                    principalTable: "map_parkings",
                    principalColumns: new[] { "MapId", "Revision", "ParkingId" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "map_features",
            columns: table => new
            {
                MapId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Revision = table.Column<int>(type: "integer", nullable: false),
                Id = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                AreaId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                Kind = table.Column<string>(type: "text", nullable: false),
                SlotId = table.Column<string>(type: "text", nullable: true, collation: "C"),
                Shape = table.Column<string>(type: "text", nullable: false),
                CoordinatesJson = table.Column<string>(type: "jsonb", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_map_features", x => new { x.MapId, x.Revision, x.Id });
                table.ForeignKey(
                    name: "FK_map_features_areas_MapId_Revision_ParkingId_AreaId",
                    columns: x => new { x.MapId, x.Revision, x.ParkingId, x.AreaId },
                    principalTable: "areas",
                    principalColumns: new[] { "MapId", "MapRevision", "ParkingId", "Id" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_map_features_areas_ParkingId_ConfigurationRevision_AreaId",
                    columns: x => new { x.ParkingId, x.ConfigurationRevision, x.AreaId },
                    principalTable: "areas",
                    principalColumns: new[] { "ParkingId", "ConfigurationRevision", "Id" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_map_features_map_parkings_MapId_Revision_ParkingId",
                    columns: x => new { x.MapId, x.Revision, x.ParkingId },
                    principalTable: "map_parkings",
                    principalColumns: new[] { "MapId", "Revision", "ParkingId" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_map_features_slots_ParkingId_SlotId",
                    columns: x => new { x.ParkingId, x.SlotId },
                    principalTable: "slots",
                    principalColumns: new[] { "ParkingId", "Id" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "slot_memberships",
            columns: table => new
            {
                ParkingId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                SlotId = table.Column<string>(type: "text", nullable: false, collation: "C"),
                AreaId = table.Column<string>(type: "text", nullable: true, collation: "C")
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_slot_memberships", x => new { x.ParkingId, x.ConfigurationRevision, x.SlotId });
                table.ForeignKey(
                    name: "FK_slot_memberships_areas_ParkingId_ConfigurationRevision_Area~",
                    columns: x => new { x.ParkingId, x.ConfigurationRevision, x.AreaId },
                    principalTable: "areas",
                    principalColumns: new[] { "ParkingId", "ConfigurationRevision", "Id" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_slot_memberships_catalog_revisions_ParkingId_ConfigurationR~",
                    columns: x => new { x.ParkingId, x.ConfigurationRevision },
                    principalTable: "catalog_revisions",
                    principalColumns: new[] { "ParkingId", "Revision" },
                    onDelete: ReferentialAction.Restrict);
                table.ForeignKey(
                    name: "FK_slot_memberships_slots_ParkingId_SlotId",
                    columns: x => new { x.ParkingId, x.SlotId },
                    principalTable: "slots",
                    principalColumns: new[] { "ParkingId", "Id" },
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateIndex(
            name: "IX_access_points_MapId_MapRevision_FeatureId",
            table: "access_points",
            columns: new[] { "MapId", "MapRevision", "FeatureId" });

        migrationBuilder.CreateIndex(
            name: "IX_access_points_ParkingId_ConfigurationRevision_AreaId",
            table: "access_points",
            columns: new[] { "ParkingId", "ConfigurationRevision", "AreaId" });

        migrationBuilder.CreateIndex(
            name: "IX_areas_MapId_MapRevision_FrameId",
            table: "areas",
            columns: new[] { "MapId", "MapRevision", "FrameId" });

        migrationBuilder.CreateIndex(
            name: "IX_areas_ParkingId_ConfigurationRevision_LevelId",
            table: "areas",
            columns: new[] { "ParkingId", "ConfigurationRevision", "LevelId" });

        migrationBuilder.CreateIndex(
            name: "IX_areas_ParkingId_ConfigurationRevision_SectorId",
            table: "areas",
            columns: new[] { "ParkingId", "ConfigurationRevision", "SectorId" });

        migrationBuilder.CreateIndex(
            name: "IX_camera_configurations_ParkingId_CameraId",
            table: "camera_configurations",
            columns: new[] { "ParkingId", "CameraId" });

        migrationBuilder.CreateIndex(
            name: "IX_catalog_revisions_MapId_MapRevision_ParkingId",
            table: "catalog_revisions",
            columns: new[] { "MapId", "MapRevision", "ParkingId" });

        migrationBuilder.CreateIndex(
            name: "IX_catalog_revisions_ParkingId_EffectiveFrom",
            table: "catalog_revisions",
            columns: new[] { "ParkingId", "EffectiveFrom" },
            unique: true);

        migrationBuilder.CreateIndex(
            name: "IX_map_features_MapId_Revision_ParkingId_AreaId",
            table: "map_features",
            columns: new[] { "MapId", "Revision", "ParkingId", "AreaId" });

        migrationBuilder.CreateIndex(
            name: "IX_map_features_ParkingId_ConfigurationRevision_AreaId",
            table: "map_features",
            columns: new[] { "ParkingId", "ConfigurationRevision", "AreaId" });

        migrationBuilder.CreateIndex(
            name: "IX_map_features_ParkingId_SlotId",
            table: "map_features",
            columns: new[] { "ParkingId", "SlotId" });

        migrationBuilder.CreateIndex(
            name: "IX_map_parkings_ParkingId",
            table: "map_parkings",
            column: "ParkingId");

        migrationBuilder.CreateIndex(
            name: "IX_parkings_Audience_Published_Name_Id",
            table: "parkings",
            columns: new[] { "Audience", "Published", "Name", "Id" });

        migrationBuilder.CreateIndex(
            name: "IX_parkings_Id_ConfigurationRevision",
            table: "parkings",
            columns: new[] { "Id", "ConfigurationRevision" });

        migrationBuilder.CreateIndex(
            name: "IX_parkings_Location",
            table: "parkings",
            column: "Location")
            .Annotation("Npgsql:IndexMethod", "gist");

        migrationBuilder.CreateIndex(
            name: "IX_slot_memberships_ParkingId_ConfigurationRevision_AreaId",
            table: "slot_memberships",
            columns: new[] { "ParkingId", "ConfigurationRevision", "AreaId" });

        migrationBuilder.CreateIndex(
            name: "IX_slot_memberships_ParkingId_SlotId",
            table: "slot_memberships",
            columns: new[] { "ParkingId", "SlotId" });

        migrationBuilder.AddForeignKey(
            name: "FK_access_points_areas_ParkingId_ConfigurationRevision_AreaId",
            table: "access_points",
            columns: new[] { "ParkingId", "ConfigurationRevision", "AreaId" },
            principalTable: "areas",
            principalColumns: new[] { "ParkingId", "ConfigurationRevision", "Id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_access_points_map_features_MapId_MapRevision_FeatureId",
            table: "access_points",
            columns: new[] { "MapId", "MapRevision", "FeatureId" },
            principalTable: "map_features",
            principalColumns: new[] { "MapId", "Revision", "Id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_areas_catalog_revisions_ParkingId_ConfigurationRevision",
            table: "areas",
            columns: new[] { "ParkingId", "ConfigurationRevision" },
            principalTable: "catalog_revisions",
            principalColumns: new[] { "ParkingId", "Revision" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_areas_levels_ParkingId_ConfigurationRevision_LevelId",
            table: "areas",
            columns: new[] { "ParkingId", "ConfigurationRevision", "LevelId" },
            principalTable: "levels",
            principalColumns: new[] { "ParkingId", "ConfigurationRevision", "Id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_areas_sectors_ParkingId_ConfigurationRevision_SectorId",
            table: "areas",
            columns: new[] { "ParkingId", "ConfigurationRevision", "SectorId" },
            principalTable: "sectors",
            principalColumns: new[] { "ParkingId", "ConfigurationRevision", "Id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_camera_configurations_cameras_ParkingId_CameraId",
            table: "camera_configurations",
            columns: new[] { "ParkingId", "CameraId" },
            principalTable: "cameras",
            principalColumns: new[] { "ParkingId", "Id" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_camera_configurations_catalog_revisions_ParkingId_Configura~",
            table: "camera_configurations",
            columns: new[] { "ParkingId", "ConfigurationRevision" },
            principalTable: "catalog_revisions",
            principalColumns: new[] { "ParkingId", "Revision" },
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_cameras_parkings_ParkingId",
            table: "cameras",
            column: "ParkingId",
            principalTable: "parkings",
            principalColumn: "Id",
            onDelete: ReferentialAction.Restrict);

        migrationBuilder.AddForeignKey(
            name: "FK_catalog_revisions_map_parkings_MapId_MapRevision_ParkingId",
            table: "catalog_revisions",
            columns: new[] { "MapId", "MapRevision", "ParkingId" },
            principalTable: "map_parkings",
            principalColumns: new[] { "MapId", "Revision", "ParkingId" },
            onDelete: ReferentialAction.Restrict);
        migrationBuilder.Sql("""
            ALTER TABLE map_revisions ADD CONSTRAINT source_bytes_hash CHECK (encode(sha256("SourceBytes"),'hex')="SourceSha256");
            CREATE FUNCTION parkvision_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Immutable revision: create a new revision' USING ERRCODE='23000'; END $$;
            DO $$ DECLARE t text; BEGIN
              FOREACH t IN ARRAY ARRAY['map_revisions','map_parkings','map_frames','map_features','map_projections','catalog_revisions','levels','sectors','areas','slot_memberships','camera_configurations','access_points'] LOOP
                EXECUTE format('CREATE TRIGGER immutable_revision BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION parkvision_immutable()',t);
              END LOOP;
            END $$;
            """);

    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.Sql("DROP FUNCTION parkvision_immutable() CASCADE;");
        migrationBuilder.DropForeignKey(
            name: "FK_parkings_catalog_revisions_Id_ConfigurationRevision",
            table: "parkings");

        migrationBuilder.DropTable(
            name: "access_points");

        migrationBuilder.DropTable(
            name: "camera_configurations");

        migrationBuilder.DropTable(
            name: "map_projections");

        migrationBuilder.DropTable(
            name: "slot_memberships");

        migrationBuilder.DropTable(
            name: "map_features");

        migrationBuilder.DropTable(
            name: "cameras");

        migrationBuilder.DropTable(
            name: "areas");

        migrationBuilder.DropTable(
            name: "slots");

        migrationBuilder.DropTable(
            name: "levels");

        migrationBuilder.DropTable(
            name: "map_frames");

        migrationBuilder.DropTable(
            name: "sectors");

        migrationBuilder.DropTable(
            name: "catalog_revisions");

        migrationBuilder.DropTable(
            name: "map_parkings");

        migrationBuilder.DropTable(
            name: "map_revisions");

        migrationBuilder.DropTable(
            name: "parkings");
    }
}
