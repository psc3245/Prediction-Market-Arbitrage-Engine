namespace Core;

public class OrderbookSnapshot
{
    public Platform Platform { get; }
    public string Ticker { get; }
    public string? MarketId { get; set; }
    public long? Clock { get; set; } // Nullable since not every venue has one
    public bool IsTrading { get; set; } = true; // false when the venue has halted, suspended or closed the market
    public List<Order> Bids { get; set; } = new();
    public List<Order> Asks { get; set; } = new();
    public DateTimeOffset? VenueTime { get; set; } // Null when the venue didn't send one
    public DateTimeOffset ReceivedTime { get; set; }

    public OrderbookSnapshot(Platform platform, string ticker)
    {
        Platform = platform;
        Ticker = ticker;
    }
}
