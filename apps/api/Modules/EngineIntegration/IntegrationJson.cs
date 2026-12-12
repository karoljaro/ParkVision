using System.Text.Json;
using System.Text.Json.Serialization;
using ParkVision.Api.Contracts;

namespace ParkVision.Api.Modules.EngineIntegration;

public static class IntegrationJson
{
    public static readonly JsonSerializerOptions Options = Create();
    static JsonSerializerOptions Create()
    {
        var options = new JsonSerializerOptions(WireJson.Options);
        options.Converters.Add(new UtcDateTimeConverter());
        return options;
    }
    // PostgreSQL row_to_json emits explicit offsets. DateTime's default converter
    // converts those to the API host's local zone, which is invalid for fences.
    sealed class UtcDateTimeConverter : JsonConverter<DateTime>
    {
        public override DateTime Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) => PublicationValidator.Time(reader.GetString()!);
        public override void Write(Utf8JsonWriter writer, DateTime value, JsonSerializerOptions options)
        {
            if (value.Kind != DateTimeKind.Utc) throw new InvalidDataException("utc_required");
            writer.WriteStringValue(value);
        }
    }
}
