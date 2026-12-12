using System.Diagnostics.Metrics;
namespace ParkVision.Api.Modules.EngineIntegration;
public static class IntegrationMetrics
{
    static readonly Histogram<double> Commit=Operations.OperationalState.Meter.CreateHistogram<double>("parkvision.ingest.commit_ms","ms");
    static readonly Counter<long> Receipts=Operations.OperationalState.Meter.CreateCounter<long>("parkvision.ingest.receipts");
    public static void Record(string disposition,double ms){var tag=new KeyValuePair<string,object?>("disposition",disposition);Commit.Record(ms,tag);Receipts.Add(1,tag);}
}
