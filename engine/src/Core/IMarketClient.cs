namespace Core;

// Everything a new venue has to provide
public interface IMarketClient
{
    public Platform Platform { get; }

    public Task<List<string>> GetAllMarketsAsync();

    // Keeps the books for these tickers up to date until the token is cancelled
    public Task ConnectAndUpdateOrderbook(List<string> tickers, CancellationToken ct);
}
