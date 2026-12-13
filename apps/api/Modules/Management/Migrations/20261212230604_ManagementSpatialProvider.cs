using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace ParkVision.Api.Modules.Management.Migrations;

/// <inheritdoc />
public partial class _20261212230604_ManagementSpatialProvider : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AlterDatabase()
            .Annotation("Npgsql:PostgresExtension:postgis", ",,");
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.AlterDatabase()
            .OldAnnotation("Npgsql:PostgresExtension:postgis", ",,");
    }
}
