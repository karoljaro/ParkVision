using System.Text.Json.Serialization;
namespace ParkVision.Api.Modules.Catalog;

public sealed record MapRef(string Id, int Revision);
public sealed record Location(double Longitude, double Latitude);
public sealed record Coverage(int TotalSlots, int ConfiguredSlots, int FreshQualifiedSlots);
public sealed record Entrance(string Id, string Kind, string Status, string AreaId, Location? Location);
public sealed record ParkingDto(string Id, string Name, string TimeZone, string? Address, Location? Location, double? DistanceM, MapRef? Map, Coverage Coverage, Entrance[] Entrances, string ResourceVersion, string Quality, string? MapUrl, ParkVision.Api.Modules.Availability.AvailabilityCounts? Availability = null);
public sealed record ParkingPage(ParkingDto[] Items, string? NextCursor);
public sealed record PublicFrame(string Id, string Kind, string Units, string Axes);
public sealed record PublicArea(string Id, string ParkingId, string FrameId, string Name, string? LevelId, string? SectorId);
public sealed record PublicSlot(string ParkingId, string Id, string? Label);
public sealed record PublicProvenance(string Status, bool Extrapolated);
public sealed record PublicFeature(string Id, string ParkingId, string AreaId, string Kind, string Shape, double[][] Coordinates, string? SlotId, double? OrientationDeg, PublicProvenance Provenance);
public sealed record PublicMap(int SchemaVersion, string Kind, int SourceSchemaVersion, int RepresentationVersion, MapRef Map, string SourceSha256, string ParkingId, string Audience, PublicFrame[] Frames, PublicArea[] Areas, PublicSlot[] Slots, PublicFeature[] Features,
 [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? RepresentationSha256);
