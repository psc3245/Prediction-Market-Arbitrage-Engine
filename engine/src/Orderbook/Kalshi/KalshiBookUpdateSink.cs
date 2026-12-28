using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiBookUpdateSink
{
    public KalshiBookUpdateSink()
    {
        
    }


    public void ProcessSnapshot(KalshiOrderbookSnapshotMsg? dataA)
    {
        Console.WriteLine("Received snapshot for ticker: " +  dataA.Ticker);
    }

    public void ProcessDelta(KalshiOrderbookDeltaMsg? dataA)
    {
        Console.WriteLine("Received update for ticker: " +  dataA.Ticker);

    }
}