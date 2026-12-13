using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
namespace ParkVision.Api.Modules.Management;

public static partial class ManagementEndpoints
{
    static void MapAccountSecurity(RouteGroupBuilder auth,WebApplication app)
    {
        auth.MapPost("/password",async(PasswordChangeRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,SignInManager<OperatorUser> sign,CancellationToken ct)=>
        {
            var actor=await s.User(h,ct);if(body.CurrentPassword.Length>256||body.NewPassword.Length>256)throw new ManagementProblem(422,"identity_policy_rejected");
            await using var tx=await s.Db.Database.BeginTransactionAsync(ct);await s.SetActor(actor.Id,ct);
            var user=await users.FindByIdAsync(actor.Id)??throw new ManagementProblem(401,"session_revoked");CheckIdentity(await users.ChangePasswordAsync(user,body.CurrentPassword,body.NewPassword));s.Audit(h,null,"password_changed",user.Id);await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);await sign.SignOutAsync();return Results.Ok(new SessionStatus("password_changed_sign_in_required"));
        }).RequireAuthorization().RequireRateLimiting("identity-login").Contract<SessionStatus>("changePassword");
        auth.MapPost("/mfa/setup",async(MfaSetupRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,SignInManager<OperatorUser> sign,CancellationToken ct)=>
        {
            var actor=await s.User(h,ct);if(body.Password.Length>256)throw new ManagementProblem(400,"invalid_request");
            await using var tx=await s.Db.Database.BeginTransactionAsync(ct);await s.SetActor(actor.Id,ct);
            var user=await users.FindByIdAsync(actor.Id)??throw new ManagementProblem(401,"session_revoked");
            if(user.TwoFactorEnabled)throw new ManagementProblem(409,"mfa_already_enabled");
            if(!(await sign.CheckPasswordSignInAsync(user,body.Password,true)).Succeeded)
            {s.Audit(h,null,"mfa_setup",user.Id,"denied");await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);throw new ManagementProblem(401,"invalid_credentials");}
            var key=await users.GetAuthenticatorKeyAsync(user);if(key is null){CheckIdentity(await users.ResetAuthenticatorKeyAsync(user));key=(await users.GetAuthenticatorKeyAsync(user))!;}
            s.Audit(h,null,"mfa_setup",user.Id);await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);await sign.RefreshSignInAsync(user);
            return Results.Ok(new MfaSetupDto(key,$"otpauth://totp/ParkVision:{Uri.EscapeDataString(user.UserName!)}?secret={key}&issuer=ParkVision&digits=6"));
        }).RequireAuthorization().RequireRateLimiting("identity-login").Contract<MfaSetupDto>("setupAuthenticator");
        auth.MapPost("/mfa/enable",async(MfaEnableRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,SignInManager<OperatorUser> sign,CancellationToken ct)=>
        {
            var actor=await s.User(h,ct);if(body.Code.Length!=6||body.Code.Any(c=>c<'0'||c>'9'))throw new ManagementProblem(422,"invalid_authenticator_code");
            await using var tx=await s.Db.Database.BeginTransactionAsync(ct);await s.SetActor(actor.Id,ct);var user=await users.FindByIdAsync(actor.Id)??throw new ManagementProblem(401,"session_revoked");
            if(await users.IsLockedOutAsync(user))throw new ManagementProblem(401,"invalid_credentials");
            if(!await users.VerifyTwoFactorTokenAsync(user,TokenOptions.DefaultAuthenticatorProvider,body.Code))
            {CheckIdentity(await users.AccessFailedAsync(user));s.Audit(h,null,"mfa_enable",user.Id,"denied");await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);throw new ManagementProblem(422,"invalid_authenticator_code");}
            CheckIdentity(await users.SetTwoFactorEnabledAsync(user,true));CheckIdentity(await users.UpdateSecurityStampAsync(user));s.Audit(h,null,"mfa_enabled",user.Id);await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);await sign.RefreshSignInAsync(user);return Results.Ok(new SessionStatus("mfa_enabled"));
        }).RequireAuthorization().RequireRateLimiting("identity-login").Contract<SessionStatus>("enableAuthenticator");
    }
}
