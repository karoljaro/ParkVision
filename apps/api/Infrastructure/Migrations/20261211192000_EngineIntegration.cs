using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;

namespace ParkVision.Api.Infrastructure.Migrations;

[DbContext(typeof(CatalogDb))]
[Migration("20261211192000_EngineIntegration")]
public sealed class EngineIntegration : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        using var stream = typeof(EngineIntegration).Assembly.GetManifestResourceStream("ParkVision.Api.Modules.EngineIntegration.schema.sql")!;
        using var reader = new StreamReader(stream);
        migrationBuilder.Sql(reader.ReadToEnd());
    }
    protected override void Down(MigrationBuilder migrationBuilder) => migrationBuilder.Sql("DROP SCHEMA engine_integration CASCADE;");
}
