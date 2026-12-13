using System;
using Microsoft.EntityFrameworkCore.Migrations;
using Npgsql.EntityFrameworkCore.PostgreSQL.Metadata;

#nullable disable

namespace ParkVision.Api.Modules.Management.Migrations;

/// <inheritdoc />
public partial class _20261212230324_IdentityConfiguration : Migration
{
    /// <inheritdoc />
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.EnsureSchema(
            name: "management");

        migrationBuilder.CreateTable(
            name: "AspNetRoles",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<string>(type: "text", nullable: false),
                Name = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                NormalizedName = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                ConcurrencyStamp = table.Column<string>(type: "text", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetRoles", x => x.Id);
            });

        migrationBuilder.CreateTable(
            name: "AspNetUsers",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<string>(type: "text", nullable: false),
                Enabled = table.Column<bool>(type: "boolean", nullable: false),
                Administrator = table.Column<bool>(type: "boolean", nullable: false),
                UserName = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                NormalizedUserName = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                Email = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                NormalizedEmail = table.Column<string>(type: "character varying(256)", maxLength: 256, nullable: true),
                EmailConfirmed = table.Column<bool>(type: "boolean", nullable: false),
                PasswordHash = table.Column<string>(type: "text", nullable: true),
                SecurityStamp = table.Column<string>(type: "text", nullable: true),
                ConcurrencyStamp = table.Column<string>(type: "text", nullable: true),
                PhoneNumber = table.Column<string>(type: "text", nullable: true),
                PhoneNumberConfirmed = table.Column<bool>(type: "boolean", nullable: false),
                TwoFactorEnabled = table.Column<bool>(type: "boolean", nullable: false),
                LockoutEnd = table.Column<DateTimeOffset>(type: "timestamp with time zone", nullable: true),
                LockoutEnabled = table.Column<bool>(type: "boolean", nullable: false),
                AccessFailedCount = table.Column<int>(type: "integer", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetUsers", x => x.Id);
            });

        migrationBuilder.CreateTable(
            name: "Audit",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<long>(type: "bigint", nullable: false)
                    .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                ActorId = table.Column<string>(type: "text", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: true),
                Action = table.Column<string>(type: "text", nullable: false),
                Target = table.Column<string>(type: "text", nullable: false),
                At = table.Column<DateTime>(type: "timestamp with time zone", nullable: false),
                Outcome = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Audit", x => x.Id);
            });

        migrationBuilder.CreateTable(
            name: "Drafts",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<Guid>(type: "uuid", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false),
                Version = table.Column<long>(type: "bigint", nullable: false),
                Sha256 = table.Column<string>(type: "text", nullable: false),
                Source = table.Column<byte[]>(type: "bytea", nullable: false),
                Settings = table.Column<byte[]>(type: "bytea", nullable: false),
                CreatedBy = table.Column<string>(type: "text", nullable: false),
                CreatedAt = table.Column<DateTime>(type: "timestamp with time zone", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Drafts", x => x.Id);
            });

        migrationBuilder.CreateTable(
            name: "Receipts",
            schema: "management",
            columns: table => new
            {
                ActorId = table.Column<string>(type: "text", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false),
                Operation = table.Column<string>(type: "text", nullable: false),
                Key = table.Column<string>(type: "text", nullable: false),
                Fingerprint = table.Column<string>(type: "text", nullable: false),
                Response = table.Column<string>(type: "text", nullable: false),
                At = table.Column<DateTime>(type: "timestamp with time zone", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Receipts", x => new { x.ActorId, x.ParkingId, x.Operation, x.Key });
            });

        migrationBuilder.CreateTable(
            name: "AspNetRoleClaims",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<int>(type: "integer", nullable: false)
                    .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                RoleId = table.Column<string>(type: "text", nullable: false),
                ClaimType = table.Column<string>(type: "text", nullable: true),
                ClaimValue = table.Column<string>(type: "text", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetRoleClaims", x => x.Id);
                table.ForeignKey(
                    name: "FK_AspNetRoleClaims_AspNetRoles_RoleId",
                    column: x => x.RoleId,
                    principalSchema: "management",
                    principalTable: "AspNetRoles",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "AspNetUserClaims",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<int>(type: "integer", nullable: false)
                    .Annotation("Npgsql:ValueGenerationStrategy", NpgsqlValueGenerationStrategy.IdentityByDefaultColumn),
                UserId = table.Column<string>(type: "text", nullable: false),
                ClaimType = table.Column<string>(type: "text", nullable: true),
                ClaimValue = table.Column<string>(type: "text", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetUserClaims", x => x.Id);
                table.ForeignKey(
                    name: "FK_AspNetUserClaims_AspNetUsers_UserId",
                    column: x => x.UserId,
                    principalSchema: "management",
                    principalTable: "AspNetUsers",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "AspNetUserLogins",
            schema: "management",
            columns: table => new
            {
                LoginProvider = table.Column<string>(type: "text", nullable: false),
                ProviderKey = table.Column<string>(type: "text", nullable: false),
                ProviderDisplayName = table.Column<string>(type: "text", nullable: true),
                UserId = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetUserLogins", x => new { x.LoginProvider, x.ProviderKey });
                table.ForeignKey(
                    name: "FK_AspNetUserLogins_AspNetUsers_UserId",
                    column: x => x.UserId,
                    principalSchema: "management",
                    principalTable: "AspNetUsers",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "AspNetUserRoles",
            schema: "management",
            columns: table => new
            {
                UserId = table.Column<string>(type: "text", nullable: false),
                RoleId = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetUserRoles", x => new { x.UserId, x.RoleId });
                table.ForeignKey(
                    name: "FK_AspNetUserRoles_AspNetRoles_RoleId",
                    column: x => x.RoleId,
                    principalSchema: "management",
                    principalTable: "AspNetRoles",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
                table.ForeignKey(
                    name: "FK_AspNetUserRoles_AspNetUsers_UserId",
                    column: x => x.UserId,
                    principalSchema: "management",
                    principalTable: "AspNetUsers",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "AspNetUserTokens",
            schema: "management",
            columns: table => new
            {
                UserId = table.Column<string>(type: "text", nullable: false),
                LoginProvider = table.Column<string>(type: "text", nullable: false),
                Name = table.Column<string>(type: "text", nullable: false),
                Value = table.Column<string>(type: "text", nullable: true)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_AspNetUserTokens", x => new { x.UserId, x.LoginProvider, x.Name });
                table.ForeignKey(
                    name: "FK_AspNetUserTokens_AspNetUsers_UserId",
                    column: x => x.UserId,
                    principalSchema: "management",
                    principalTable: "AspNetUsers",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Cascade);
            });

        migrationBuilder.CreateTable(
            name: "Grants",
            schema: "management",
            columns: table => new
            {
                UserId = table.Column<string>(type: "text", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false),
                Configure = table.Column<bool>(type: "boolean", nullable: false),
                Approve = table.Column<bool>(type: "boolean", nullable: false),
                Operate = table.Column<bool>(type: "boolean", nullable: false),
                History = table.Column<bool>(type: "boolean", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Grants", x => new { x.UserId, x.ParkingId });
                table.ForeignKey(
                    name: "FK_Grants_AspNetUsers_UserId",
                    column: x => x.UserId,
                    principalSchema: "management",
                    principalTable: "AspNetUsers",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "Approvals",
            schema: "management",
            columns: table => new
            {
                DraftId = table.Column<Guid>(type: "uuid", nullable: false),
                Version = table.Column<long>(type: "bigint", nullable: false),
                Sha256 = table.Column<string>(type: "text", nullable: false),
                ActorId = table.Column<string>(type: "text", nullable: false),
                At = table.Column<DateTime>(type: "timestamp with time zone", nullable: false),
                Comment = table.Column<string>(type: "text", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Approvals", x => x.DraftId);
                table.ForeignKey(
                    name: "FK_Approvals_Drafts_DraftId",
                    column: x => x.DraftId,
                    principalSchema: "management",
                    principalTable: "Drafts",
                    principalColumn: "Id",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateTable(
            name: "Deployments",
            schema: "management",
            columns: table => new
            {
                Id = table.Column<Guid>(type: "uuid", nullable: false),
                DraftId = table.Column<Guid>(type: "uuid", nullable: false),
                ParkingId = table.Column<string>(type: "text", nullable: false),
                ConfigurationRevision = table.Column<int>(type: "integer", nullable: false),
                ActorId = table.Column<string>(type: "text", nullable: false),
                At = table.Column<DateTime>(type: "timestamp with time zone", nullable: false)
            },
            constraints: table =>
            {
                table.PrimaryKey("PK_Deployments", x => x.Id);
                table.ForeignKey(
                    name: "FK_Deployments_Approvals_DraftId",
                    column: x => x.DraftId,
                    principalSchema: "management",
                    principalTable: "Approvals",
                    principalColumn: "DraftId",
                    onDelete: ReferentialAction.Restrict);
            });

        migrationBuilder.CreateIndex(
            name: "IX_AspNetRoleClaims_RoleId",
            schema: "management",
            table: "AspNetRoleClaims",
            column: "RoleId");

        migrationBuilder.CreateIndex(
            name: "RoleNameIndex",
            schema: "management",
            table: "AspNetRoles",
            column: "NormalizedName",
            unique: true);

        migrationBuilder.CreateIndex(
            name: "IX_AspNetUserClaims_UserId",
            schema: "management",
            table: "AspNetUserClaims",
            column: "UserId");

        migrationBuilder.CreateIndex(
            name: "IX_AspNetUserLogins_UserId",
            schema: "management",
            table: "AspNetUserLogins",
            column: "UserId");

        migrationBuilder.CreateIndex(
            name: "IX_AspNetUserRoles_RoleId",
            schema: "management",
            table: "AspNetUserRoles",
            column: "RoleId");

        migrationBuilder.CreateIndex(
            name: "EmailIndex",
            schema: "management",
            table: "AspNetUsers",
            column: "NormalizedEmail");

        migrationBuilder.CreateIndex(
            name: "UserNameIndex",
            schema: "management",
            table: "AspNetUsers",
            column: "NormalizedUserName",
            unique: true);

        migrationBuilder.CreateIndex(
            name: "IX_Audit_ParkingId_Id",
            schema: "management",
            table: "Audit",
            columns: new[] { "ParkingId", "Id" });

        migrationBuilder.CreateIndex(
            name: "IX_Deployments_DraftId",
            schema: "management",
            table: "Deployments",
            column: "DraftId",
            unique: true);

        migrationBuilder.CreateIndex(
            name: "IX_Drafts_ParkingId_CreatedAt",
            schema: "management",
            table: "Drafts",
            columns: new[] { "ParkingId", "CreatedAt" });
    }

    /// <inheritdoc />
    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropTable(
            name: "AspNetRoleClaims",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetUserClaims",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetUserLogins",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetUserRoles",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetUserTokens",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Audit",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Deployments",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Grants",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Receipts",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetRoles",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Approvals",
            schema: "management");

        migrationBuilder.DropTable(
            name: "AspNetUsers",
            schema: "management");

        migrationBuilder.DropTable(
            name: "Drafts",
            schema: "management");
    }
}
