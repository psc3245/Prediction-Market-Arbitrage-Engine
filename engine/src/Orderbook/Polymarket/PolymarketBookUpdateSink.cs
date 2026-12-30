using Core;

namespace Orderbook.Polymarket;

public class PolymarketBookUpdateSink : IBookUpdateSink
{
    private readonly Dictionary<string, Core.Orderbook> _orderbooks = new();

    public void RegisterBook(string ticker)
    {
        _orderbooks.TryAdd(ticker, new Core.Orderbook(ticker));
    }

    public void RegisterBook(Core.Orderbook orderbook)
    {
        _orderbooks.TryAdd(orderbook.Ticker, orderbook);
    }

    public void ProcessSnapshot(OrderbookSnapshot snapshot)
    {
        if (!_orderbooks.TryGetValue(snapshot.Ticker, out var orderbook))
        {
            Console.WriteLine($"Warning: Received snapshot for unregistered ticker {snapshot.Ticker}");
            return;
        }

        orderbook.ProcessBookSnapshot(snapshot);
        var bidCount = snapshot.Bids?.Count ?? 0;
        var askCount = snapshot.Asks?.Count ?? 0;
        Console.WriteLine($"Received {snapshot.Ticker}: {bidCount} bids, {askCount} asks ({bidCount + askCount} total)");
    }

    public void ProcessDelta(OrderbookDelta delta)
    {
        if (!_orderbooks.TryGetValue(delta.Ticker, out var orderbook))
        {
            Console.WriteLine($"Warning: Received delta for unregistered ticker {delta.Ticker}");
            return;
        }

        orderbook.ProcessBookDelta(delta);
    }
}