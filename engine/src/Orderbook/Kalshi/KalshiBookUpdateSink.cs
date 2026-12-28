using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiBookUpdateSink
{
    private Dictionary<string, KalshiOrderbook> _orderbooks;
    public KalshiBookUpdateSink()
    {
        _orderbooks = new Dictionary<string, KalshiOrderbook>();
    }

    public void RegisterBook(string ticker)
    {
        KalshiOrderbook orderbook = new KalshiOrderbook(ticker);
        _orderbooks.Add(ticker, orderbook);
    }

    public void RegisterBook(KalshiOrderbook orderbook)
    {
        _orderbooks.Add(orderbook.Ticker, orderbook);
    }

    public void ProcessSnapshot(KalshiOrderbookSnapshotMsg dataA)
    {
        KalshiOrderbook orderbook = _orderbooks[dataA.Ticker];
        orderbook.ProcessBookSnapshot(dataA);
        var totalCount = dataA.YesDollars?.Count +  dataA.NoDollars?.Count;
        Console.WriteLine($"Received {dataA.Ticker}: {totalCount} orders");
    }

    public void ProcessDelta(KalshiOrderbookDeltaMsg dataA)
    {
        KalshiOrderbook orderbook = _orderbooks[dataA.Ticker];
        orderbook.ProcessBookDelta(dataA);
    }
}