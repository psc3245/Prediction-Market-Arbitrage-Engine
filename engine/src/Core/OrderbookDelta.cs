using System.Text.Json.Serialization;

namespace Core;

public class OrderbookDelta
{
    public string Ticker { get; set; }
    
    public string MarketId { get; set; }
    
    public long Clock { get; set; }
    
    public string Price { get; set; }
    
    public string FpDelta { get; set; }
    
    public string Side { get; set; }
    
    public string Timestamp { get; set; }
    
    public long TimestampMS { get; set; }

    public OrderbookDelta(string ticker = null, string marketId = null, long clock = default, string price = null, string fpDelta = null, string side = null, string timestamp = null, long timestampMs = default)
    {
        Ticker = ticker;
        MarketId = marketId;
        Clock = clock;
        Price = price;
        FpDelta = fpDelta;
        Side = side;
        Timestamp = timestamp;
        TimestampMS = timestampMs;
    }
}