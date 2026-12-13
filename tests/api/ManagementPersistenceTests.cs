using Microsoft.EntityFrameworkCore;
using Npgsql;
using ParkVision.Api.Infrastructure;
using Xunit;
namespace ParkVision.Api.Tests;

public sealed class ManagementPersistenceTests
{
    [Fact]
    public async Task TransactionScopeCannotLeakAcrossTheSamePooledConnection()
    {
        var cs=Environment.GetEnvironmentVariable("PARKVISION_MANAGEMENT_TEST_CONNECTION")??throw new InvalidOperationException("Real restricted M4 PostgreSQL connection required.");
        var b=new NpgsqlConnectionStringBuilder(cs){MaxPoolSize=1,MinPoolSize=1};await using var pool=NpgsqlDataSource.Create(b.ConnectionString);
        int pid;
        await using(var first=await pool.OpenConnectionAsync())
        {
            await using var tx=await first.BeginTransactionAsync();
            await using(var command=new NpgsqlCommand("SELECT set_config('parkvision.parking','*',true); SELECT pg_backend_pid()",first,tx))
            {await using var reader=await command.ExecuteReaderAsync();await reader.NextResultAsync();Assert.True(await reader.ReadAsync());pid=reader.GetInt32(0);}
            await using(var command=new NpgsqlCommand("SELECT count(*) FROM public.parkings",first,tx))Assert.True((long)(await command.ExecuteScalarAsync())!>0);
            await tx.CommitAsync();
        }
        await using(var second=await pool.OpenConnectionAsync())
        {
            await using(var command=new NpgsqlCommand("SELECT pg_backend_pid()",second))Assert.Equal(pid,(int)(await command.ExecuteScalarAsync())!);
            await using(var command=new NpgsqlCommand("SELECT count(*) FROM public.parkings",second))Assert.Equal(0L,await command.ExecuteScalarAsync());
            await using(var command=new NpgsqlCommand("SELECT count(*) FROM management.\"Drafts\"",second))Assert.Equal(0L,await command.ExecuteScalarAsync());
            await using(var command=new NpgsqlCommand("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user",second))Assert.False((bool)(await command.ExecuteScalarAsync())!);
        }
    }
    [Fact]
    public async Task CompositeAreaMapPinRejectsIndividuallyExistingForeignReferences()
    {
        var cs=FoundationTests.Connection;await using var c=new NpgsqlConnection(cs);await c.OpenAsync();await using var tx=await c.BeginTransactionAsync();
        var parking="fk-"+Guid.NewGuid().ToString("N");var mapA="map-a-"+Guid.NewGuid().ToString("N");var mapB="map-b-"+Guid.NewGuid().ToString("N");
        var sql="""
            INSERT INTO public.parkings("Id","Name","TimeZone","Published","Audience") VALUES(@p,'Synthetic FK test','UTC',false,'demonstration');
            INSERT INTO public.map_revisions("Id","Revision","SourceSchemaVersion","SourceBytes","SourceSha256","Classification","ImportedAt")
             SELECT m,1,1,convert_to('{}','UTF8'),encode(sha256(convert_to('{}','UTF8')),'hex'),'synthetic_fixture',clock_timestamp() FROM unnest(ARRAY[@a,@b]) m;
            INSERT INTO public.map_parkings("MapId","Revision","ParkingId") VALUES(@a,1,@p),(@b,1,@p);
            INSERT INTO public.catalog_revisions("ParkingId","Revision","EffectiveFrom","TimeZone","MapId","MapRevision","ConfigurationSha256") VALUES(@p,1,clock_timestamp(),'UTC',@a,1,repeat('a',64));
            INSERT INTO public.map_frames("MapId","Revision","Id","Kind","Units","Axes","PrivateReference") VALUES(@b,1,'foreign-frame','image','pixel','x_right_y_down','synthetic');
            """;
        await using(var cmd=new NpgsqlCommand(sql,c,tx)){cmd.Parameters.AddWithValue("p",parking);cmd.Parameters.AddWithValue("a",mapA);cmd.Parameters.AddWithValue("b",mapB);await cmd.ExecuteNonQueryAsync();}
        await using(var cmd=new NpgsqlCommand("INSERT INTO public.areas(\"ParkingId\",\"ConfigurationRevision\",\"Id\",\"Name\",\"MapId\",\"MapRevision\",\"FrameId\") VALUES(@p,1,'area','Synthetic',@b,1,'foreign-frame')",c,tx))
        {cmd.Parameters.AddWithValue("p",parking);cmd.Parameters.AddWithValue("b",mapB);var error=await Assert.ThrowsAsync<PostgresException>(()=>cmd.ExecuteNonQueryAsync());Assert.Equal("23503",error.SqlState);Assert.Equal("area_full_pin",error.ConstraintName);}
        await tx.RollbackAsync();
    }
}
