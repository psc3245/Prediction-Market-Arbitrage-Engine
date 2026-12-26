using System.Text.Json.Serialization;
using Core.Entities;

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