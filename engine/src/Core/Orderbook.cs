namespace Core;

public class Orderbook
{
    public Guid Id { get; }
    public Platform Platform { get; }
    public string Ticker { get; }

    // The feed writes to the book while other threads read it
    private readonly object _lock = new object();

    // Bids: highest price first (best bid at .First())
    private readonly SortedDictionary<decimal, Order> _bids =
        new(Comparer<decimal>.Create((a, b) => b.CompareTo(a)));

    // Asks: lowest price first (best ask at .First())
    private readonly SortedDictionary<decimal, Order> _asks = new();

    private BookStatus _status = BookStatus.AwaitingSnapshot;
    private DateTimeOffset? _lastVenueTime;
    private DateTimeOffset? _lastReceivedTime;

    public Orderbook(Platform platform, string ticker)
    {
        Platform = platform;
        Ticker = ticker;
        Id = Guid.NewGuid();
    }

    // Returns everything in one go, so the prices, status and times all belong together
    public BookView GetView()
    {
        lock (_lock)
        {
            return new BookView(_status, _bids.Values.ToList(), _asks.Values.ToList(), _lastVenueTime, _lastReceivedTime);
        }
    }

    // Empties the book too, so nothing can read old prices as current ones
    public void MarkStale()
    {
        lock (_lock)
        {
            ClearBook();
            _status = BookStatus.Stale;
        }
    }

    public void ProcessBookSnapshot(OrderbookSnapshot snapshot)
    {
        lock (_lock)
        {
            ClearBook();
            _lastVenueTime = snapshot.VenueTime;
            _lastReceivedTime = snapshot.ReceivedTime;

            // Leave the book empty while the market can't be traded
            if (!snapshot.IsTrading)
            {
                _status = BookStatus.NotTrading;
                return;
            }

            foreach (var order in snapshot.Bids)
            {
                _bids[order.SharePrice] = order;
            }

            foreach (var order in snapshot.Asks)
            {
                _asks[order.SharePrice] = order;
            }

            _status = BookStatus.Live;
        }
    }

    public void ProcessBookDelta(OrderbookDelta delta)
    {
        lock (_lock)
        {
            // A delta only makes sense on top of a snapshot
            if (_status != BookStatus.Live) return;

            var book = delta.Side == BookSide.Bid ? _bids : _asks;

            decimal currentSize = book.TryGetValue(delta.Price, out var existing) ? existing.ShareQuantity : 0m;
            decimal newSize = currentSize + delta.Size;

            // Can't remove more shares than the level has, so our book must be wrong
            if (newSize < 0)
            {
                throw new InvalidDataException(
                    $"Impossible delta for {delta.Ticker}: {delta.Side} @ {delta.Price} has {currentSize}, delta is {delta.Size}");
            }

            if (newSize == 0)
                book.Remove(delta.Price);
            else
                book[delta.Price] = new Order(delta.Price, newSize);

            _lastVenueTime = delta.VenueTime;
            _lastReceivedTime = delta.ReceivedTime;
        }
    }

    private void ClearBook()
    {
        _bids.Clear();
        _asks.Clear();
    }
}
