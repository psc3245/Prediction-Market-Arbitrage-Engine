namespace Core.Entities;

public class Market
{
    // Internal ID
    public Guid Id { get; init; }
    public Platform Platform { get; init; }
    // ID from Polymarket / Kalshi
    public Guid MarketId { get; init; }
    public string Question { get; init; }
    public string MatchKey { get; init; }
    public DateTime CreatedTime { get; init; }
    public DateTime CloseTime { get; init; }
    public string Url { get; init; }
    

    private OrderbookBase _kalshi_orderbook;
    private OrderbookBase _polymarket_orderbook;
}