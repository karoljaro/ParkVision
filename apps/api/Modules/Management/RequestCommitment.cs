using System.Security.Cryptography;
using System.Text;
using Microsoft.AspNetCore.DataProtection;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Modules.Management;

// The database alone must not contain a cheap password verifier. A separate,
// certificate-protected key survives restarts with the existing DP key volume.
public sealed class RequestCommitment
{
    readonly byte[] key;
    public RequestCommitment(IConfiguration config,IDataProtectionProvider provider)
    {
        var root=config["Catalog:DataProtectionPath"]??throw new InvalidOperationException("Persistent management key directory required.");
        Directory.CreateDirectory(root);
        var path=Path.Combine(root,"receipt-commitment.v2");
        var protector=provider.CreateProtector("ParkVision.Management.ReceiptCommitment.v2");
        if(!File.Exists(path))
        {
            var candidate=protector.Protect(RandomNumberGenerator.GetBytes(32));
            // Publish a fully flushed file; competing API processes never read a partial key.
            var temporary=path+"."+Guid.NewGuid().ToString("N");
            try
            {
                using(var f=new FileStream(temporary,FileMode.CreateNew,FileAccess.Write,FileShare.None)){if(!OperatingSystem.IsWindows())File.SetUnixFileMode(temporary,UnixFileMode.UserRead|UnixFileMode.UserWrite);f.Write(candidate);f.Flush(true);}
                try{File.Move(temporary,path,false);}catch(IOException) when(File.Exists(path)){}
            }
            finally{File.Delete(temporary);}
        }
        key=protector.Unprotect(File.ReadAllBytes(path));
        if(key.Length!=32)throw new CryptographicException("Invalid receipt commitment key.");
    }
    public string Compute(string actor,string parking,string operation,byte[] body)
    {
        using var mac=IncrementalHash.CreateHMAC(HashAlgorithmName.SHA256,key);
        mac.AppendData(WireJson.Bytes(new[]{actor,parking,operation}));mac.AppendData(body);
        return "hmac-v2:"+Convert.ToHexStringLower(mac.GetHashAndReset());
    }
    public bool Matches(string stored,string actor,string parking,string operation,byte[] body)
    {
        var expected=stored.StartsWith("hmac-v2:",StringComparison.Ordinal)?Compute(actor,parking,operation,body)
            :operation=="create_user"||operation.StartsWith("reset_password/",StringComparison.Ordinal)?"invalid_legacy_credential_receipt":WireJson.Hash(body);
        return CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(stored),Encoding.UTF8.GetBytes(expected));
    }
}
