using System.Text;
using Google.Protobuf;
using Google.Protobuf.Reflection;
using Grpc.Core;

namespace ParkVision.Api.Modules.EngineIntegration;

// The transport parser must see the original bytes, before protobuf's last-wins merge.
public sealed record Incoming<T>(T Message, byte[] Bytes, RpcException? Error = null) where T : IMessage<T>
{
    public T Verified { get { if (Error is not null) throw Error; return Message; } }
}

public static class StrictWire
{
    static readonly UTF8Encoding Utf8 = new(false, true);
    public static Incoming<T> Receive<T>(byte[] bytes, MessageParser<T> parser, MessageDescriptor descriptor, int limit) where T : IMessage<T>
    {
        // ASP.NET maps deserializer exceptions to INTERNAL. Defer the explicit
        // syntax status to the handler, without ever parsing ambiguous bytes.
        try { return Parse(bytes, parser, descriptor, limit); }
        catch (RpcException error) { return new(parser.ParseFrom(Array.Empty<byte>()), bytes, error); }
    }
    public static Incoming<T> Parse<T>(byte[] bytes, MessageParser<T> parser, MessageDescriptor descriptor, int limit) where T : IMessage<T>
    {
        if (bytes.Length > limit) throw Error(StatusCode.ResourceExhausted, "wire_limit");
        try { Validate(bytes, descriptor); return new(parser.ParseFrom(bytes), bytes); }
        catch (Exception e) when (e is InvalidDataException or InvalidProtocolBufferException or DecoderFallbackException or OverflowException)
        { throw Error(StatusCode.InvalidArgument, "invalid_wire"); }
    }
    public static RpcException Error(StatusCode status, string code) => new(new Status(status, code));
    public static void Validate(ReadOnlySpan<byte> bytes, MessageDescriptor descriptor, int depth = 0)
    {
        if (depth > 16) throw new InvalidDataException("wire_depth");
        var seen = new HashSet<int>(); var oneofs = new HashSet<OneofDescriptor>(); int pos = 0;
        while (pos < bytes.Length)
        {
            var tag = Varint(bytes, ref pos);
            if (tag > uint.MaxValue) throw new InvalidDataException();
            var number = (int)(tag >> 3); var kind = (int)(tag & 7);
            var field = descriptor.FindFieldByNumber(number) ?? throw new InvalidDataException("unknown_wire_field");
            int expected = field.FieldType switch { FieldType.String or FieldType.Bytes or FieldType.Message => 2, FieldType.Double or FieldType.Fixed64 or FieldType.SFixed64 => 1, FieldType.Float or FieldType.Fixed32 or FieldType.SFixed32 => 5, _ => 0 };
            if (kind != expected || (!field.IsRepeated && !seen.Add(number)) || field.ContainingOneof is { } oneof && !oneofs.Add(oneof)) throw new InvalidDataException("duplicate_or_type");
            if (kind == 0)
            {
                var value = Varint(bytes, ref pos);
                if (field.FieldType is FieldType.UInt32 && value > uint.MaxValue || field.FieldType is FieldType.Enum && (value > int.MaxValue || field.EnumType.FindValueByNumber((int)value) is null) || field.FieldType is FieldType.Bool && value > 1) throw new InvalidDataException("invalid_scalar");
            }
            else if (kind is 1 or 5) { pos = checked(pos + (kind == 1 ? 8 : 4)); }
            else
            {
                var size = Varint(bytes, ref pos);
                if (size > (ulong)(bytes.Length - pos)) throw new InvalidDataException("truncated_wire");
                var slice = bytes.Slice(pos, (int)size);
                if (field.FieldType == FieldType.Message) Validate(slice, field.MessageType, depth + 1);
                if (field.FieldType == FieldType.String) _ = Utf8.GetString(slice);
                pos += (int)size;
            }
            if (pos > bytes.Length) throw new InvalidDataException("truncated_wire");
        }
    }
    static ulong Varint(ReadOnlySpan<byte> bytes, ref int pos)
    {
        ulong value = 0;
        for (int n = 0; n < 10; n++)
        {
            if (pos == bytes.Length) throw new InvalidDataException();
            var b = bytes[pos++];
            if (n == 9 && b > 1) throw new InvalidDataException();
            value |= (ulong)(b & 127) << (7 * n);
            if ((b & 128) == 0) { if (n > 0 && b == 0) throw new InvalidDataException("noncanonical_varint"); return value; }
        }
        throw new InvalidDataException();
    }
}
