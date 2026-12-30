namespace Core;

public enum BookSide
{
    Bid,
    Ask
}

public class OrderbookDelta
{
    public Platform Platform { get; }
    public string Ticker { get; }
    public string? MarketId { get; set; }
    public long? Clock { get; set; }
    public decimal Price { get; set; }
    public decimal Size { get; set; } // Shares added to the level, negative when removed
    public BookSide Side { get; set; }
    public DateTimeOffset? VenueTime { get; set; } // Null when the venue didn't send one
    public DateTimeOffset ReceivedTime { get; set; }

    public OrderbookDelta(Platform platform, string ticker)
    {
        Platform = platform;
        Ticker = ticker;
    }
}
