using NetTopologySuite.Geometries;
namespace ParkVision.Api.Modules.Catalog;

public sealed class Parking
{
    public string Id { get; set; } = ""; public string Name { get; set; } = ""; public string TimeZone { get; set; } = ""; public string? Address { get; set; }
    public Point? Location { get; set; }
    public bool Published { get; set; }
    public string Audience { get; set; } = "live"; public string? MapId { get; set; }
    public int? MapRevision { get; set; }
    public int? ConfigurationRevision { get; set; }
}
public sealed class Slot { public string ParkingId { get; set; } = ""; public string Id { get; set; } = ""; public string? Label { get; set; } }
public sealed class Camera { public string ParkingId { get; set; } = ""; public string Id { get; set; } = ""; }
public sealed class CatalogRevision
{
    public string ParkingId { get; set; } = ""; public int Revision { get; set; }
    public DateTime EffectiveFrom { get; set; }
    public string TimeZone { get; set; } = ""; public string MapId { get; set; } = ""; public int MapRevision { get; set; }
    public string ConfigurationSha256 { get; set; } = "";
}
public sealed class Level { public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; } public string Id { get; set; } = ""; public string Name { get; set; } = ""; }
public sealed class Sector { public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; } public string Id { get; set; } = ""; public string Name { get; set; } = ""; }
public sealed class Area
{
    public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; }
    public string Id { get; set; } = ""; public string Name { get; set; } = ""; public string? LevelId { get; set; }
    public string? SectorId { get; set; }
    public string MapId { get; set; } = ""; public int MapRevision { get; set; }
    public string FrameId { get; set; } = "";
}
public sealed class SlotMembership
{
    public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; }
    public string SlotId { get; set; } = ""; public string? AreaId { get; set; }
}
public sealed class AccessPoint
{
    public string MapId { get; set; } = ""; public int MapRevision { get; set; }
    public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; }
    public string Id { get; set; } = ""; public string Kind { get; set; } = ""; public string AreaId { get; set; } = ""; public string FeatureId { get; set; } = ""; public string Status { get; set; } = "proposed"; public Point? Location { get; set; }
}
public sealed class MapRevision
{
    public string Id { get; set; } = ""; public int Revision { get; set; }
    public int SourceSchemaVersion { get; set; }
    public string SourceSha256 { get; set; } = ""; public byte[] SourceBytes { get; set; } = []; public string Classification { get; set; } = ""; public DateTime ImportedAt { get; set; }
}
public sealed class MapParking
{
    public string MapId { get; set; } = ""; public int Revision { get; set; }
    public string ParkingId { get; set; } = "";
}
public sealed class MapFrame
{
    public string MapId { get; set; } = ""; public int Revision { get; set; }
    public string Id { get; set; } = ""; public string Kind { get; set; } = ""; public string Units { get; set; } = ""; public string Axes { get; set; } = ""; public string PrivateReference { get; set; } = "";
}
public sealed class MapFeature
{
    public string MapId { get; set; } = ""; public int Revision { get; set; }
    public string Id { get; set; } = ""; public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; }
    public string AreaId { get; set; } = ""; public string Kind { get; set; } = ""; public string? SlotId { get; set; }
    public string Shape { get; set; } = ""; public string CoordinatesJson { get; set; } = "";
}
public sealed class CameraConfiguration
{
    public string ParkingId { get; set; } = ""; public int ConfigurationRevision { get; set; }
    public string CameraId { get; set; } = ""; public int SourceRevision { get; set; }
    public string SourceSha256 { get; set; } = ""; public string PrivateJson { get; set; } = "";
}
public sealed class MapProjection
{
    public string MapId { get; set; } = ""; public int Revision { get; set; }
    public string ParkingId { get; set; } = ""; public string Audience { get; set; } = ""; public int RepresentationVersion { get; set; }
    public string RepresentationSha256 { get; set; } = ""; public byte[] Bytes { get; set; } = []; public byte[]? GeoJsonBytes { get; set; }
}
