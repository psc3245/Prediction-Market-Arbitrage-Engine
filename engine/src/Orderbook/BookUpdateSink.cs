using System.Collections.Concurrent;
using Core;

namespace Orderbook;

// Holds the books for every platform. Both feeds write to it at the same time.
public class BookUpdateSink : IBookUpdateSink
{
    private readonly ConcurrentDictionary<(Platform, string), Core.Orderbook> _orderbooks = new();

    public void RegisterBook(Core.Orderbook orderbook)
    {
        _orderbooks.TryAdd((orderbook.Platform, orderbook.Ticker), orderbook);
    }

    public void ProcessSnapshot(OrderbookSnapshot snapshot)
    {
        if (!_orderbooks.TryGetValue((snapshot.Platform, snapshot.Ticker), out var orderbook))
        {
            Console.WriteLine($"Warning: Received {snapshot.Platform} snapshot for unregistered ticker {snapshot.Ticker}");
            return;
        }

        orderbook.ProcessBookSnapshot(snapshot);
    }

    public void ProcessDelta(OrderbookDelta delta)
    {
        if (!_orderbooks.TryGetValue((delta.Platform, delta.Ticker), out var orderbook))
        {
            Console.WriteLine($"Warning: Received {delta.Platform} delta for unregistered ticker {delta.Ticker}");
            return;
        }

        orderbook.ProcessBookDelta(delta);
    }

    public void MarkAllStale(Platform platform)
    {
        foreach (var orderbook in _orderbooks.Values)
        {
            if (orderbook.Platform == platform)
            {
                orderbook.MarkStale();
            }
        }
    }
}
