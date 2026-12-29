using Core;
using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiBookUpdateSink : IBookUpdateSink
{
    private Dictionary<string, Core.Orderbook> _orderbooks;
    public KalshiBookUpdateSink()
    {
        _orderbooks = new Dictionary<string, Core.Orderbook>();
    }

    public void RegisterBook(string ticker)
    {
        Core.Orderbook orderbook = new Core.Orderbook(ticker);
        _orderbooks.Add(ticker, orderbook);
    }

    public void RegisterBook(Core.Orderbook orderbook)
    {
        _orderbooks.Add(orderbook.Ticker, orderbook);
    }

    public void ProcessSnapshot(OrderbookSnapshot dataA)
    {
        Core.Orderbook orderbook = _orderbooks[dataA.Ticker];
        orderbook.ProcessBookSnapshot(dataA);
        var totalCount = dataA.YesDollars?.Count +  dataA.NoDollars?.Count;
        Console.WriteLine($"Received {dataA.Ticker}: {totalCount} orders");
    }

    public void ProcessDelta(OrderbookDelta dataA)
    {
        Core.Orderbook orderbook = _orderbooks[dataA.Ticker];
        orderbook.ProcessBookDelta(dataA);
    }
}