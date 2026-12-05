using System.Diagnostics;
using Microsoft.Extensions.Options;
using HttpJsonOptions = Microsoft.AspNetCore.Http.Json.JsonOptions;

namespace ParkVision.Api.Infrastructure;

// Every API problem uses the documented JSON representation, regardless of Accept.
public sealed class ApiProblemDetailsWriter(
    IOptions<ProblemDetailsOptions> problemOptions,
    IOptions<HttpJsonOptions> jsonOptions) : IProblemDetailsWriter
{
    public bool CanWrite(ProblemDetailsContext context) => true;

    public ValueTask WriteAsync(ProblemDetailsContext context)
    {
        var http = context.HttpContext;
        // Preserve the framework trace extension as well as the public trace_id contract.
        context.ProblemDetails.Extensions["traceId"] = Activity.Current?.Id ?? http.TraceIdentifier;
        problemOptions.Value.CustomizeProblemDetails?.Invoke(context);
        return new ValueTask(http.Response.WriteAsJsonAsync(
            context.ProblemDetails,
            context.ProblemDetails.GetType(),
            jsonOptions.Value.SerializerOptions,
            "application/problem+json",
            http.RequestAborted));
    }
}
