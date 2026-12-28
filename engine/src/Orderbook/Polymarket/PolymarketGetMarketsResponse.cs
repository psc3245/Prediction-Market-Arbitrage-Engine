using System.Text.Json.Serialization;

namespace Orderbook.Polymarket;

public class PolymarketGetMarketsResponse
{
    [JsonPropertyName("markets")]
    public List<PMMarket> Markets { get; set; }
}

public class PMMarket
{
    [JsonPropertyName("slug")]
    public string Slug { get; set; }
}