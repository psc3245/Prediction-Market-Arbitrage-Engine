using System.Text.Json.Serialization;
using Core.Entities;

namespace Orderbook.Polymarket;

public class PolymarketBookResponse : GenericBookResponse
{
    [JsonPropertyName("marketData")] 
    public MarketData MarketData { get; set; }
}

public class MarketData
{
    [JsonPropertyName("bids")]
    public List<PolymarketOrder> Bids { get; set; }
    [JsonPropertyName("offers")]
    public List<PolymarketOrder> Asks { get; set; }
}

public class PolymarketOrder
{
    [JsonPropertyName("px")]
    public px px { get; set; }
    
    [JsonPropertyName("qty")]
    public string qty { get; set; }
}

public class px
{
    [JsonPropertyName("value")]
    public string Value { get; set; }
    
    [JsonPropertyName("currency")]
    public string Currency { get; set; }
}