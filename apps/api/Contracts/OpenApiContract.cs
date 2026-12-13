using System.Text.Json.Nodes;
using Microsoft.OpenApi;
using Microsoft.AspNetCore.OpenApi;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Modules.Management;
using ParkVision.Api.Modules.Routing;
namespace ParkVision.Api.Contracts;

public static class OpenApiContract
{
    public static void Configure(OpenApiOptions o)
    {
        o.OpenApiVersion = OpenApiSpecVersion.OpenApi3_1;
        o.AddDocumentTransformer((document, context, ct) => { document.Info.Title = "ParkVision API"; document.Info.Version = "0.4-m5"; document.Info.Description = "Implemented catalog, availability, Identity/configuration and M5 road/internal routing. Routes are travel plans, never reservations. Original artifacts are restricted to assigned operators."; document.Components ??= new OpenApiComponents(); document.Components.SecuritySchemes ??= new Dictionary<string, IOpenApiSecurityScheme>(); document.Components.SecuritySchemes["OperatorSession"] = new OpenApiSecurityScheme { Type = SecuritySchemeType.ApiKey, In = ParameterLocation.Cookie, Name = "__Host-ParkVision.Session", Description = "ASP.NET Core Identity Secure HttpOnly SameSite=Strict cookie. No public registration. Mutations also require exact Origin and X-CSRF-TOKEN." }; document.Servers = []; return Task.CompletedTask; });
        o.AddOperationTransformer(async (op, ctx, ct) =>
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
            var path=ctx.Description.RelativePath??"";
            if(path.StartsWith("api/v1/operator/",StringComparison.Ordinal)||path.StartsWith("api/v1/admin/",StringComparison.Ordinal)||path.StartsWith("api/v1/auth/",StringComparison.Ordinal)&&path is not ("api/v1/auth/login" or "api/v1/auth/csrf"))
                op.Security=[new OpenApiSecurityRequirement{[new OpenApiSecuritySchemeReference("OperatorSession",ctx.Document)]=[]}];
            if(path.StartsWith("api/v1/operator/",StringComparison.Ordinal)||path.StartsWith("api/v1/admin/",StringComparison.Ordinal)||path.StartsWith("api/v1/auth/",StringComparison.Ordinal))
            {
                op.Parameters??=new List<IOpenApiParameter>();
                if(ctx.Description.HttpMethod is "POST" or "PUT" or "PATCH" or "DELETE")
                {
                    op.Parameters.Add(new OpenApiParameter{Name="Origin",In=ParameterLocation.Header,Required=true,Schema=new OpenApiSchema{Type=JsonSchemaType.String},Description="Exact configured HTTPS origin."});
                    op.Parameters.Add(new OpenApiParameter{Name="X-CSRF-TOKEN",In=ParameterLocation.Header,Required=true,Schema=new OpenApiSchema{Type=JsonSchemaType.String},Description="Obtain /auth/csrf before login, refresh after login/logout."});
                    if(!path.StartsWith("api/v1/auth/",StringComparison.Ordinal)&&!path.EndsWith("/validate",StringComparison.Ordinal))
                    {
                        op.Parameters.Add(new OpenApiParameter{Name="Idempotency-Key",In=ParameterLocation.Header,Required=true,Schema=new OpenApiSchema{Type=JsonSchemaType.String,MinLength=1,MaxLength=128},Description="Scoped by authenticated actor, parking and operation; 24h. Exact retry returns committed response; changed body gives 409."});
                        if(!(ctx.Description.HttpMethod=="POST"&&path is "api/v1/admin/users" or "api/v1/admin/parkings"))
                            op.Parameters.Add(new OpenApiParameter{Name="If-Match",In=ParameterLocation.Header,Required=true,Schema=new OpenApiSchema{Type=JsonSchemaType.String},Description=path.Contains("/drafts/{",StringComparison.Ordinal)?"Exact draft ETag; approval also binds version/hash and a comment.":path.StartsWith("api/v1/admin/users/",StringComparison.Ordinal)?"Exact user ETag from GET /admin/users/{userId}.":"Exact private parking ETag. Missing=428; stale=412."});
                    }
                }
            }
            if(ctx.Description.RelativePath?.EndsWith("/availability/stream",StringComparison.Ordinal)==true)
            {
                foreach(var type in new[]{typeof(AvailabilityReset),typeof(AvailabilityHeartbeat)})
                    ctx.Document!.AddComponent(type.Name,await ctx.GetOrCreateSchemaAsync(type,cancellationToken:ct));
                op.Parameters??=new List<IOpenApiParameter>();
                op.Parameters.Add(new OpenApiParameter{Name="Last-Event-ID",In=ParameterLocation.Header,Required=false,Description="Opaque cursor; nonempty header overrides after. Invalid or foreign cursor emits reset and closes stream.",Schema=new OpenApiSchema{Type=JsonSchemaType.String,MaxLength=4096}});
                op.Responses!["200"].Content!["text/event-stream"]=new OpenApiMediaType{Schema=new OpenApiSchema{OneOf=new List<IOpenApiSchema>{new OpenApiSchemaReference(nameof(AvailabilitySnapshot),ctx.Document),new OpenApiSchemaReference(nameof(AvailabilityReset),ctx.Document),new OpenApiSchemaReference(nameof(AvailabilityHeartbeat),ctx.Document)},Description="JSON data payload inside SSE framing. event=snapshot uses AvailabilitySnapshot; reset/map_changed use AvailabilityReset; heartbeat uses AvailabilityHeartbeat. State event id is the opaque stream cursor."}};
            }
        });
        o.AddSchemaTransformer((schema, ctx, ct) =>
        {
            void Enum(string property, params string[] values) { if (schema.Properties?.TryGetValue(property, out var field) == true && field is OpenApiSchema p) p.Enum = values.Select(x => (JsonNode)JsonValue.Create(x)!).ToList(); }
            void Const(string property, string value) { if (schema.Properties?.TryGetValue(property, out var field) == true && field is OpenApiSchema p) p.Const = value; }
            if(ctx.JsonTypeInfo.Type==typeof(RouteResponse)){Enum("status","route","entrance_only","no_approved_entrance","outside_region","no_route","no_snap","osrm_unavailable");Const("guidance","travel_plan_demonstration");}
            if(ctx.JsonTypeInfo.Type==typeof(RouteResponse)||ctx.JsonTypeInfo.Type==typeof(RevalidationResponse))
            {
                schema.Required??=new HashSet<string>();schema.Required.Add("reservation");
                if(schema.Properties?["reservation"] is OpenApiSchema reservation)reservation.Enum=[JsonValue.Create(false)!];
                if(ctx.JsonTypeInfo.Type==typeof(RouteResponse))schema.Required.Add("guidance");
            }
            if(ctx.JsonTypeInfo.Type==typeof(RoadPlan))Enum("status","route","outside_region","no_route","no_snap","osrm_unavailable");
            if(ctx.JsonTypeInfo.Type==typeof(InternalPlan)){Enum("status","route","no_route","no_available_slot","missing_calibration","unavailable_geometry","routing_unavailable","not_requested");Enum("trust_mode","qualified","demonstration");if(schema.Properties?["trust_mode"] is OpenApiSchema trust)trust.Enum!.Add(null!);}
            if(ctx.JsonTypeInfo.Type==typeof(RevalidationResponse))Enum("status","valid","expired","configuration_changed","availability_changed","target_unavailable");
            if(ctx.JsonTypeInfo.Type==typeof(PublicRouteEdge))Enum("status","detected","inferred","operator_approved");
            if(ctx.JsonTypeInfo.Type==typeof(RouteNode))Enum("kind","junction","entrance","exit","slot_access","connection");
            if(ctx.JsonTypeInfo.Type==typeof(RouteEntrance))Enum("approach","curb","unrestricted");
            if((ctx.JsonTypeInfo.Type==typeof(DraftDto)||ctx.JsonTypeInfo.Type==typeof(DraftSummary)))Enum("state","draft","approved","catalog_active","awaiting_configuration","reconciling","active","activation_failed","inactive","unavailable","superseded");
            if(ctx.JsonTypeInfo.Type==typeof(DeploymentDto)){Enum("status","awaiting_configuration","reconciling","active","activation_failed","inactive","unavailable","superseded");Enum("catalog_status","active","superseded");}
            if(ctx.JsonTypeInfo.Type==typeof(RuntimePackageRequest)){Enum("mode","offline","paced","rtsp");Enum("source_class","live","demonstration","replay");}
            if(ctx.JsonTypeInfo.Type==typeof(RuntimeCameraArtifact)){Enum("configuration_kind","approved","labelme");Enum("trust_mode","qualified","demonstration");}
            if(ctx.JsonTypeInfo.Type==typeof(UserSession)||ctx.JsonTypeInfo.Type==typeof(UserDto))Enum("role","operator","administrator");
            if(ctx.JsonTypeInfo.Type==typeof(CommandRequest))Enum("kind","start","stop","restart");
            if(ctx.JsonTypeInfo.Type==typeof(CommandDto))Enum("status","pending","applied","rejected","expired","indeterminate","failed","busy");
            foreach(var name in new[]{"password","current_password","new_password","two_factor_code","code"})
                if(schema.Properties?.TryGetValue(name,out var secret)==true&&secret is OpenApiSchema field){field.WriteOnly=true;field.MaxLength=name is "code" or "two_factor_code"?6:256;}
            if (ctx.JsonTypeInfo.Type == typeof(PublicFrame)) { Enum("kind", "image", "schematic", "metric", "geographic"); Enum("units", "pixel", "local_unit", "metre", "degree"); Enum("axes", "x_right_y_down", "x_right_y_up", "longitude_latitude"); }
            if (ctx.JsonTypeInfo.Type == typeof(PublicMap)) {
                Const("kind", "parkvision_public_spatial_map");Enum("audience", "live", "demonstration");schema.Required??=new HashSet<string>();schema.Required.Add("representation_sha256");
                if(schema.Properties?.TryGetValue("representation_sha256",out var hash)==true&&hash is OpenApiSchema h) {h.Type=JsonSchemaType.String;h.Pattern="^[a-f0-9]{64}$";}
                foreach(var field in new[]{"schema_version","source_schema_version","representation_version"})if(schema.Properties?.TryGetValue(field,out var version)==true&&version is OpenApiSchema v) {v.Minimum="1";v.Maximum="1";}
            }
            if (ctx.JsonTypeInfo.Type == typeof(PublicFeature)) { Enum("kind", "slot", "boundary", "driveable", "lane", "entrance", "exit", "obstacle", "connection"); Enum("shape", "Point", "LineString", "Polygon"); }
            if (ctx.JsonTypeInfo.Type == typeof(ParkingDto)) { Enum("quality", "demonstration", "unavailable", "live_qualified"); if (schema.Properties?.TryGetValue("resource_version", out var field) == true && field is OpenApiSchema p) p.Pattern = "^(0|[1-9][0-9]*)$"; }
            if(ctx.JsonTypeInfo.Type==typeof(AvailabilitySlot))Enum("state","free","occupied","unknown","stale");
            if(ctx.JsonTypeInfo.Type==typeof(AvailabilityEstimate)){Enum("state","free","occupied");Enum("status","confirmed","held");Const("trust_mode","demonstration");}
            if(ctx.JsonTypeInfo.Type==typeof(AvailabilitySnapshot)){Enum("quality","live_qualified","demonstration","unavailable");Enum("audience","live","demonstration");if(schema.Properties?.TryGetValue("schema_version",out var version)==true&&version is OpenApiSchema v){v.Minimum="1";v.Maximum="1";}}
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
