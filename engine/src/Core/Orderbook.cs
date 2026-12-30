namespace Core;

public class Orderbook
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }

    // Bids: highest price first (best bid at .First())
    private readonly SortedDictionary<decimal, Order> _bids =
        new(Comparer<decimal>.Create((a, b) => b.CompareTo(a)));

    // Asks: lowest price first (best ask at .First())
    private readonly SortedDictionary<decimal, Order> _asks = new();

    public Orderbook(string ticker)
    {
        Ticker = ticker;
        Id = Guid.NewGuid();
    }

    public Order? BestBid => _bids.Count > 0 ? _bids.First().Value : null;
    public Order? BestAsk => _asks.Count > 0 ? _asks.First().Value : null;

    public void ProcessBookSnapshot(OrderbookSnapshot snapshot)
    {
        _bids.Clear();
        if (snapshot.Bids is not null)
        {
            foreach (var order in snapshot.Bids)
            {
                if (order.ShareQuantity > 0)
                    _bids[order.SharePrice] = order;
            }
        }

        _asks.Clear();
        if (snapshot.Asks is not null)
        {
            foreach (var order in snapshot.Asks)
            {
                if (order.ShareQuantity > 0)
                    _asks[order.SharePrice] = order;
            }
        }
    }

    public void ProcessBookDelta(OrderbookDelta delta)
    {
        var book = delta.Side == BookSide.Bid ? _bids : _asks;

        if (delta.IsAbsoluteSize)
        {
            // Polymarket: overwrite or remove level
            if (delta.Size <= 0)
                book.Remove(delta.Price);
            else
                book[delta.Price] = new Order(delta.Price, delta.Size);
        }
        else
        {
            // Kalshi: apply relative delta and remove if depleted
            if (book.TryGetValue(delta.Price, out var existing))
            {
                existing.ShareQuantity += delta.Size;
                if (existing.ShareQuantity <= 0)
                    book.Remove(delta.Price);
            }
            else if (delta.Size > 0)
            {
                book[delta.Price] = new Order(delta.Price, delta.Size);
            }
        }

        Console.WriteLine("Updated {0} {1} @ ${2:0.0000} (size: {3})",
            delta.Ticker, delta.Side, delta.Price, delta.Size);
    }

    public IReadOnlyDictionary<decimal, Order> GetBids() => _bids;
    public IReadOnlyDictionary<decimal, Order> GetAsks() => _asks;

    public void PrintBook()
    {
        Console.WriteLine($"=== {Ticker} (YES Book) ===");

        Console.WriteLine("-- ASKS (lowest first) --");
        if (_asks.Count == 0)
        {
            Console.WriteLine("No asks found for ticker " + Ticker);
        }
        else
        {
            foreach (var (_, order) in _asks)
            {
                Console.WriteLine($"{order.ShareQuantity} shares available at ${order.SharePrice:0.0000}");
            }
        }

        Console.WriteLine();
        Console.WriteLine("-- BIDS (highest first) --");
        if (_bids.Count == 0)
        {
            Console.WriteLine("No bids found for ticker " + Ticker);
        }
        else
        {
            foreach (var (_, order) in _bids)
            {
                Console.WriteLine($"{order.ShareQuantity} shares available at ${order.SharePrice:0.0000}");
            }
        }

        Console.WriteLine();
    }
}