using System.Text.Json;
using Core.Entities;

namespace Orderbook.Polymarket;

public class PolymarketClient
{
    private HttpClient _httpClient;
    public PolymarketClient()
    {
        this._httpClient = new HttpClient();
    }

    public async Task<List<string>> GetAllMarketsAsync()
    {
        var url = "https://gateway.polymarket.us/v1/markets?limit=10&closed=false";
        using var response = await this._httpClient.GetAsync(url);
        response.EnsureSuccessStatusCode();

        var json = await response.Content.ReadAsStringAsync();
        
        var allMarkets = JsonSerializer.Deserialize<PolymarketGetMarketsResponse>(json).Markets;
        List<string> tickers = new List<string>();
        foreach (var market in allMarkets)
        {
            tickers.Add(market.Slug);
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
            return JsonSerializer.Deserialize<PolymarketBookResponse>(json);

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
        return "https://gateway.polymarket.us/v1/markets/" + ticker + "/book";
    }
    
}