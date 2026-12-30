namespace Core;

public class OrderbookSnapshot
{
    public string Ticker { get; set; }
    public string? MarketId { get; set; }
    public long? Clock { get; set; } // Nullable since Polymarket doesn't use Kalshi's clock
    public List<Order> Bids { get; set; } = new();
    public List<Order> Asks { get; set; } = new();

    public OrderbookSnapshot(
        string ticker = "",
        string? marketId = null,
        long? clock = null,
        List<Order>? bids = null,
        List<Order>? asks = null)
    {
        Ticker = ticker;
        MarketId = marketId;
        Clock = clock;
        Bids = bids ?? new();
        Asks = asks ?? new();
    }
}