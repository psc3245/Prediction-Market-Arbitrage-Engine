using System.Text.Json.Serialization;

namespace Core.Responses;

public class KalshiBookResponse
{
    [JsonPropertyName("orderbook_fp")] 
    public KalshiOrderList KalshiOrderList { get; set; }
}

public class KalshiOrderList
{
    [JsonPropertyName("yes_dollars")]
    public List<List<string>> YesDollars { get; set; }

    [JsonPropertyName("no_dollars")]
    public List<List<string>> NoDollars { get; set; }
}