using System.Text.Json.Nodes;
using Microsoft.OpenApi;
using Microsoft.AspNetCore.OpenApi;
using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Contracts;

public static class OpenApiContract
{
    public static void Configure(OpenApiOptions o)
    {
        o.OpenApiVersion = OpenApiSpecVersion.OpenApi3_1;
        o.AddDocumentTransformer((document, context, ct) => { document.Info.Title = "ParkVision Package 1 API"; document.Info.Version = "0.4-package1"; document.Info.Description = "Implemented M0–M1 read-only catalog. Future integration contract is a separate design document."; document.Servers = []; return Task.CompletedTask; });
        o.AddOperationTransformer((op, ctx, ct) =>
        {
            foreach (var parameter in op.Parameters ?? [])
            {
                if (parameter is not OpenApiParameter p) continue;
                if (p.Name is "parkingId" or "mapId") { p.Schema = new OpenApiSchema { Type = JsonSchemaType.String, Pattern = "^~[A-Za-z0-9_-]+$", MaxLength = 855 }; p.Description = "Canonical ~base64url(UTF-8 domain ID) without padding. Response DTOs preserve original IDs. ADR015."; }
                if (p.Schema is OpenApiSchema schema)
                {
                    if (p.Name == "limit") { schema.Minimum = "1"; schema.Maximum = "100"; }
                    if (p.Name == "revision") schema.Minimum = "1";
                    if (p.Name == "radius_m") { schema.Minimum = "1"; schema.Maximum = "50000"; }
                    if (p.Name == "q") { schema.MinLength = 1; schema.MaxLength = 200; }
                }
            }
            return Task.CompletedTask;
        });
        o.AddSchemaTransformer((schema, ctx, ct) =>
        {
            void Enum(string property, params string[] values) { if (schema.Properties?.TryGetValue(property, out var field) == true && field is OpenApiSchema p) p.Enum = values.Select(x => (JsonNode)JsonValue.Create(x)!).ToList(); }
            void Const(string property, string value) { if (schema.Properties?.TryGetValue(property, out var field) == true && field is OpenApiSchema p) p.Const = value; }
            if (ctx.JsonTypeInfo.Type == typeof(PublicFrame)) { Enum("kind", "image", "schematic", "metric", "geographic"); Enum("units", "pixel", "local_unit", "metre", "degree"); Enum("axes", "x_right_y_down", "x_right_y_up", "longitude_latitude"); }
            if (ctx.JsonTypeInfo.Type == typeof(PublicMap)) {
                Const("kind", "parkvision_public_spatial_map");Enum("audience", "live", "demonstration");schema.Required??=new HashSet<string>();schema.Required.Add("representation_sha256");
                if(schema.Properties?.TryGetValue("representation_sha256",out var hash)==true&&hash is OpenApiSchema h) {h.Type=JsonSchemaType.String;h.Pattern="^[a-f0-9]{64}$";}
                foreach(var field in new[]{"schema_version","source_schema_version","representation_version"})if(schema.Properties?.TryGetValue(field,out var version)==true&&version is OpenApiSchema v) {v.Minimum="1";v.Maximum="1";}
            }
            if (ctx.JsonTypeInfo.Type == typeof(PublicFeature)) { Enum("kind", "slot", "boundary", "driveable", "lane", "entrance", "exit", "obstacle", "connection"); Enum("shape", "Point", "LineString", "Polygon"); }
            if (ctx.JsonTypeInfo.Type == typeof(ParkingDto)) { Enum("quality", "demonstration", "unavailable"); if (schema.Properties?.TryGetValue("resource_version", out var field) == true && field is OpenApiSchema p) p.Pattern = "^(0|[1-9][0-9]*)$"; }
            if (ctx.JsonTypeInfo.Type == typeof(PublicProvenance)) Enum("status", "detected", "inferred", "operator_approved");
            if (ctx.JsonTypeInfo.Type == typeof(Microsoft.AspNetCore.Mvc.ProblemDetails))
            {
                schema.Properties ??= new Dictionary<string, IOpenApiSchema>(); schema.Required ??= new HashSet<string>();
                foreach (var field in new[] { "code", "trace_id" }) { schema.Properties[field] = new OpenApiSchema { Type = JsonSchemaType.String, MinLength = 1 }; schema.Required.Add(field); }
            }
            return Task.CompletedTask;
        });
    }
}
