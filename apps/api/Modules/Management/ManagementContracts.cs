using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Modules.Management;

public sealed record CsrfToken(string Token, string HeaderName);
public sealed record LoginRequest(string Username, string Password, string? TwoFactorCode = null);
public sealed record UserSession(string UserId, string Username, string Role, bool MfaEnabled);
public sealed record CreateUserRequest(string Username, string Password, bool Administrator);
public sealed record UserAccessRequest(bool Enabled, bool Administrator);
public sealed record GrantRequest(bool Configure, bool Approve, bool Operate, bool History);
public sealed record GrantDto(string UserId, string ParkingId, bool Configure, bool Approve, bool Operate, bool History);
public sealed record ParkingWrite(string Name, string TimeZone, string? Address, Location? Location, bool Published);
public sealed record OperatorParking(string Id, string Name, string TimeZone, string? Address, Location? Location, bool Published, string Audience, MapRef? Map, int? ConfigurationRevision, string Etag);
// Strings preserve exact UTF-8 source/settings documents; no URL/path dereferencing.
public sealed record DraftWrite(string SourceUtf8, string SettingsUtf8);
public sealed record DraftDto(Guid Id, string ParkingId, long Version, string Sha256, string State, string SourceUtf8, string SettingsUtf8, string CreatedBy, DateTime CreatedAt, ApprovalDto? Approval, string Etag, RuntimePackageSummary? RuntimePackage = null);
public sealed record ApprovalRequest(string Sha256, string Comment, string? RuntimePackageSha256 = null);
public sealed record ApprovalDto(string ActorId, DateTime At, string Comment, string Sha256, long Version, string? RuntimePackageSha256 = null);
public sealed record DeploymentRequest(Guid DraftId, string Sha256);
public sealed record DeploymentDto(Guid Id, Guid DraftId, string ParkingId, int ConfigurationRevision, string Status, string ActorId, DateTime At, string CatalogStatus = "active", DesiredConfigurationDto? Desired = null, ObservedConfigurationDto? Observed = null, string? FailureCode = null);
public sealed record CommandRequest(string Kind, string AgentId, string ManifestSha256);
public sealed record CommandDto(string Id, string ParkingId, string Status, DateTime Deadline);
public sealed record AuditDto(long Id, string ActorId, string? ParkingId, string Action, string Target, DateTime At, string Outcome);
public sealed record AuditPage(AuditDto[] Items, long? NextAfter);
public sealed record CameraDto(string ParkingId, string CameraId, int ConfigurationRevision, int SourceRevision, string SourceSha256);
public sealed record ValidationDto(bool Valid, string Sha256, int Slots, int Cameras, string Audience, string[] Warnings);
public sealed class ManagementProblem(int status, string code) : Exception(code)
{
    public int Status { get; } = status;
    public string Code { get; } = code;
}
public sealed record CreateParkingRequest(string Id, string Name, string TimeZone, string? Address, Location? Location, string Audience);
public sealed record UserDto(string Id, string Username, bool Enabled, string Role, string Etag);

public sealed record RuntimeBindingRequest(string AgentId, string ManifestSha256, ParkVision.Api.Modules.EngineIntegration.IntegrationPolicy Policy);
public sealed record RuntimeBindingDto(string ParkingId, string AgentId, string ManifestSha256, string PolicySha256, int ConfigurationRevision, string ActorId, DateTime At);

public sealed record SessionStatus(string Status);

public sealed record PasswordChangeRequest(string CurrentPassword, string NewPassword);
public sealed record PasswordResetRequest(string NewPassword);
public sealed record MfaSetupRequest(string Password);
public sealed record MfaSetupDto(string SharedKey, string AuthenticatorUri);
public sealed record MfaEnableRequest(string Code);

public sealed record DraftSummary(Guid Id, string ParkingId, long Version, string Sha256, string State, string CreatedBy, DateTime CreatedAt, string Etag);

public sealed record RuntimeCameraArtifact(string CameraId, string ConfigurationKind, string TrustMode, string ConfigurationUtf8);
public sealed record RuntimePackageRequest(string AgentId, string SourceProfileSha256, string Mode, string SourceClass, RuntimeCameraArtifact[] Cameras, ParkVision.Api.Modules.EngineIntegration.SlotGrant[] Slots);
public sealed record RuntimePackageSummary(string AgentId, string Sha256, string SourceProfileSha256, int Bytes);
public sealed record DesiredConfigurationDto(string AgentId, string PackageSha256, string Generation, string CommandId, DateTime Deadline);
public sealed record ObservedConfigurationDto(string PackageSha256, string ManifestSha256, string Generation, string AgentSessionId, string RunId, string CommitSequence);

public sealed record RuntimePackageDetails(RuntimePackageSummary Summary,RuntimePackageRequest Package);
