using System.Text.Json.Serialization;

namespace Orderbook.Kalshi;

public class KalshiGetMarketsResponse
{
    [JsonPropertyName("markets")]
    public List<KalshiMarket> Markets { get; set; }
}

public class KalshiMarket
{
    [JsonPropertyName("ticker")]
    public string Ticker { get; set; }
}