namespace Core;

public enum BookSide
{
    Bid,
    Ask
}

public class OrderbookDelta
{
    public string Ticker { get; set; }
    public string? MarketId { get; set; }
    public long? Clock { get; set; }
    public decimal Price { get; set; }
    public decimal Size { get; set; }        // Relative delta (Kalshi) or new total size (Polymarket)
    public bool IsAbsoluteSize { get; set; } // false = Kalshi, true = Polymarket
    public BookSide Side { get; set; }
    public long TimestampMs { get; set; }

    public OrderbookDelta(
        string ticker = "",
        decimal price = 0m,
        decimal size = 0m,
        BookSide side = BookSide.Bid,
        bool isAbsoluteSize = false,
        string? marketId = null,
        long? clock = null,
        long timestampMs = 0)
    {
        Ticker = ticker;
        Price = price;
        Size = size;
        Side = side;
        IsAbsoluteSize = isAbsoluteSize;
        MarketId = marketId;
        Clock = clock;
        TimestampMs = timestampMs;
    }
}