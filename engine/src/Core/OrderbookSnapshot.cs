using System.Text.Json.Serialization;

namespace Core;

public class OrderbookSnapshot
{
    public string Ticker { get; set; }
    
    public string MarketId { get; set; }
    
    public long Clock { get; set; }
    
    public List<List<String>> YesDollars { get; set; }
    
    public List<List<String>> NoDollars { get; set; }

    public OrderbookSnapshot(string ticker = null, string marketId = null, long clock = default, List<List<string>> yesDollars = null, List<List<string>> noDollars = null)
    {
        Ticker = ticker;
        MarketId = marketId;
        Clock = clock;
        YesDollars = yesDollars;
        NoDollars = noDollars;
    }
}