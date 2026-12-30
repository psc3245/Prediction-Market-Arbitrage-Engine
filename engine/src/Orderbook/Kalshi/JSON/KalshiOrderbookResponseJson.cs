using System.Text.Json.Serialization;

namespace Orderbook.Kalshi.WebSockets;

public class KalshiOrderbookResponseJson<T>
{
    [JsonPropertyName("type")]
    public string Type { get; set; }
    
    [JsonPropertyName("sid")]
    public long SubscriptionId { get; set; }
    
    [JsonPropertyName("seq")]
    public long? Sequence { get; set; }
    
    [JsonPropertyName("msg")]
    public T Message { get; set; }
    
    [JsonPropertyName("sending_ts_ms")]
    public long? SendingTimestampMs { get; set; }
}

public class KalshiOrderbookSnapshotMsg
{
    [JsonPropertyName("market_ticker")]
    public string Ticker { get; set; }
    
    [JsonPropertyName("market_id")]
    public string MarketId { get; set; }
    
    [JsonPropertyName("clock")]
    public long Clock { get; set; }
    
    [JsonPropertyName("yes_dollars_fp")]
    public List<List<String>> YesDollars { get; set; }
    
    [JsonPropertyName("no_dollars_fp")]
    public List<List<String>> NoDollars { get; set; }
}

public class KalshiOrderbookDeltaMsg
{
    [JsonPropertyName("market_ticker")]
    public string Ticker { get; set; }
    
    [JsonPropertyName("market_id")]
    public string MarketId { get; set; }
    
    [JsonPropertyName("clock")]
    public long Clock { get; set; }
    
    [JsonPropertyName("price_dollars")]
    public string Price { get; set; }
    
    [JsonPropertyName("delta_fp")]
    public string FpDelta { get; set; }
    
    [JsonPropertyName("side")]
    public string Side { get; set; }
    
    [JsonPropertyName("ts")]
    public string Timestamp { get; set; }
    
    [JsonPropertyName("ts_ms")]
    public long? TimestampMS { get; set; }
    
}