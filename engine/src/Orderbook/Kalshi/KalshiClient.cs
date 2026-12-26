using System.Net.Http.Json;
using System.Runtime.InteropServices;
using Core.Entities;
using System.Text.Json;
using System.Text.Json.Serialization;
using Core.Responses;

namespace Orderbook.Kalshi;

public class KalshiClient 
{
    private HttpClient _httpClient;
    public KalshiClient()
    {
        this._httpClient = new HttpClient();
    }

    public async Task<List<string>> GetAllMarketsAsync()
    {
        var url = "https://external-api-read.kalshi.com/trade-api/v2/markets?limit=10&status=open&mve_filter=exclude";
        using var response = await this._httpClient.GetAsync(url);
        response.EnsureSuccessStatusCode();

        var json = await response.Content.ReadAsStringAsync();
        
        var allMarkets = JsonSerializer.Deserialize<KalshiGetMarketsResponse>(json).Markets;
        List<string> tickers = new List<string>();
        foreach (var market in allMarkets)
        {
            tickers.Add(market.Ticker);
        }
        return tickers;
    }
    public async Task<GenericBookResponse?> GetOrdersByTickerAsync(string ticker)
    {
        var url = ConstructOrderbookUrlFromTicker(ticker);
        try
        {
            using HttpResponseMessage response = await _httpClient.GetAsync(url);
            response.EnsureSuccessStatusCode();

            var json = await response.Content.ReadAsStringAsync();
            Console.WriteLine(json);
            return JsonSerializer.Deserialize<KalshiBookResponse>(json);

        }
        catch (HttpRequestException e)
        {
            Console.WriteLine("\nException Caught!");
            Console.WriteLine("Message :{0} ", e.Message);
            return null;
        } 
    }
    

    public string ConstructOrderbookUrlFromTicker(string ticker)
    {
        return "https://external-api.kalshi.com/trade-api/v2/markets/" + ticker + "/orderbook";
    }
}