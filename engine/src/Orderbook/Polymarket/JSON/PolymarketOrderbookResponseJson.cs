using System.Text.Json.Serialization;

namespace Orderbook.Polymarket.JSON;

public class PolymarketOrderbookResponseJson
{
    [JsonPropertyName("requestId")]
    public string RequestId { get; set; }

    [JsonPropertyName("subscriptionType")]
    public string SubscriptionType { get; set; }

    [JsonPropertyName("marketData")]
    public MarketData MarketData { get; set; }
}

public class MarketData
{
    [JsonPropertyName("marketSlug")]
    public string MarketSlug { get; set; }

    [JsonPropertyName("bids")]
    public List<PolymarketOrder> Bids { get; set; }

    [JsonPropertyName("offers")]
    public List<PolymarketOrder> Asks { get; set; }

    [JsonPropertyName("state")]
    public string State { get; set; }

    [JsonPropertyName("transactTime")]
    public DateTimeOffset? TransactTime { get; set; }
}

public class PolymarketOrder
{
    [JsonPropertyName("px")]
    public Px Px { get; set; }

    [JsonPropertyName("qty")]
    public string Qty { get; set; }
}

public class Px
{
    [JsonPropertyName("value")]
    public string Value { get; set; }

    [JsonPropertyName("currency")]
    public string Currency { get; set; }
}