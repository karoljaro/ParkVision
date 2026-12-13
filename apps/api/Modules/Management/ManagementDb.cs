using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Identity.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Design;
namespace ParkVision.Api.Modules.Management;

public sealed class OperatorUser : IdentityUser
{
    public bool Enabled { get; set; } = true;
    public bool Administrator { get; set; }
}
public sealed class ParkingGrant
{
    public string UserId { get; set; } = "";
    public string ParkingId { get; set; } = "";
    public bool Configure { get; set; }
    public bool Approve { get; set; }
    public bool Operate { get; set; }
    public bool History { get; set; }
}
public sealed class ConfigurationDraft
{
    public Guid Id { get; set; }
    public string ParkingId { get; set; } = "";
    public long Version { get; set; } = 1;
    public string Sha256 { get; set; } = "";
    public byte[] Source { get; set; } = [];
    public byte[] Settings { get; set; } = [];
    public string CreatedBy { get; set; } = "";
    public DateTime CreatedAt { get; set; }
}
public sealed class DraftApproval
{
    public Guid DraftId { get; set; }
    public long Version { get; set; }
    public string Sha256 { get; set; } = "";
    public string ActorId { get; set; } = "";
    public DateTime At { get; set; }
    public string Comment { get; set; } = "";
    public string? RuntimePackageSha256 { get; set; }
}
public sealed class ConfigurationDeployment
{
    public Guid Id { get; set; }
    public Guid DraftId { get; set; }
    public string ParkingId { get; set; } = "";
    public int ConfigurationRevision { get; set; }
    public string ActorId { get; set; } = "";
    public DateTime At { get; set; }
}
public sealed class AuditEntry
{
    public long Id { get; set; }
    public string ActorId { get; set; } = "";
    public string? ParkingId { get; set; }
    public string Action { get; set; } = "";
    public string Target { get; set; } = "";
    public DateTime At { get; set; }
    public string Outcome { get; set; } = "";
}
public sealed class MutationReceipt
{
    public string ActorId { get; set; } = "";
    public string ParkingId { get; set; } = "";
    public string Operation { get; set; } = "";
    public string Key { get; set; } = "";
    public string Fingerprint { get; set; } = "";
    public string Response { get; set; } = "";
    public DateTime At { get; set; }
}
public sealed class ManagementDb(DbContextOptions<ManagementDb> options) : IdentityDbContext<OperatorUser>(options)
{
    public DbSet<ParkingGrant> Grants => Set<ParkingGrant>();
    public DbSet<ConfigurationDraft> Drafts => Set<ConfigurationDraft>();
    public DbSet<DraftApproval> Approvals => Set<DraftApproval>();
    public DbSet<ConfigurationDeployment> Deployments => Set<ConfigurationDeployment>();
    public DbSet<AuditEntry> Audit => Set<AuditEntry>();
    public DbSet<MutationReceipt> Receipts => Set<MutationReceipt>();
    protected override void OnModelCreating(ModelBuilder m)
    {
        base.OnModelCreating(m);
        m.HasDefaultSchema("management");
        m.Entity<ParkingGrant>(b => { b.HasKey(x => new { x.UserId, x.ParkingId }); b.HasOne<OperatorUser>().WithMany().HasForeignKey(x => x.UserId).OnDelete(DeleteBehavior.Restrict); });
        m.Entity<ConfigurationDraft>(b => { b.HasKey(x => x.Id); b.HasIndex(x => new { x.ParkingId, x.CreatedAt }); });
        m.Entity<DraftApproval>(b => { b.HasKey(x => x.DraftId); b.HasOne<ConfigurationDraft>().WithOne().HasForeignKey<DraftApproval>(x => x.DraftId).OnDelete(DeleteBehavior.Restrict); });
        m.Entity<ConfigurationDeployment>(b => { b.HasKey(x => x.Id); b.HasIndex(x => x.DraftId).IsUnique(); b.HasOne<DraftApproval>().WithMany().HasForeignKey(x => x.DraftId).OnDelete(DeleteBehavior.Restrict); });
        m.Entity<AuditEntry>(b => { b.HasKey(x => x.Id); b.HasIndex(x => new { x.ParkingId, x.Id }); });
        m.Entity<MutationReceipt>(b => b.HasKey(x => new { x.ActorId, x.ParkingId, x.Operation, x.Key }));
    }
}
public sealed class ManagementDbFactory : IDesignTimeDbContextFactory<ManagementDb>
{
    public ManagementDb CreateDbContext(string[] args) => new(new DbContextOptionsBuilder<ManagementDb>().UseNpgsql(Environment.GetEnvironmentVariable("ConnectionStrings__Management") ?? Environment.GetEnvironmentVariable("ConnectionStrings__Catalog") ?? throw new InvalidOperationException("Management connection required."),n=>n.UseNetTopologySuite()).Options);
}
