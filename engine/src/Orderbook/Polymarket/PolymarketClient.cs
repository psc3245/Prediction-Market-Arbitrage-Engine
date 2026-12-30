using System.Net.WebSockets;
using System.Text.Json;
using Core;
using Org.BouncyCastle.Crypto.Parameters;

namespace Orderbook.Polymarket;

public class PolymarketClient : IMarketClient
{
    private HttpClient _httpClient;
    private PolymarketService _pmService;
    private IBookUpdateSink _bookUpdateSink;
    private string _pmApiKeyId;
    private RequestSigner _signer;

    public Platform Platform => Platform.POLYMARKET;

    // Throws if the keys are missing or bad, since reconnecting can't fix that
    public PolymarketClient(string? pmApiKeyId, string? pmPrivateKey, IBookUpdateSink bookUpdateSink)
    {
        if (string.IsNullOrWhiteSpace(pmApiKeyId)) throw new Exception("User secret Polymarket:ApiKeyId is not set");
        if (string.IsNullOrWhiteSpace(pmPrivateKey)) throw new Exception("User secret Polymarket:ApiPrivateKey is not set");

        this._httpClient = new HttpClient();
        this._pmService = new PolymarketService();
        this._bookUpdateSink = bookUpdateSink;
        this._pmApiKeyId = pmApiKeyId;
        this._signer = new RequestSigner(ParsePrivateKey(pmPrivateKey));
    }

    public async Task<List<string>> GetAllMarketsAsync()
    {
        var url = "https://gateway.polymarket.us/v1/markets?limit=100&closed=false";
        using var response = await this._httpClient.GetAsync(url);
        response.EnsureSuccessStatusCode();

        var json = await response.Content.ReadAsStringAsync();
        var result = JsonSerializer.Deserialize<PolymarketGetMarketsResponse>(json);

        if (result?.Markets == null) return new List<string>();

        List<string> tickers = new List<string>();
        foreach (var market in result.Markets)
        {
            if (!string.IsNullOrWhiteSpace(market.Slug))
                tickers.Add(market.Slug);
        }

        return tickers;
    }

    public async Task ConnectAndUpdateOrderbook(List<string> tickers, CancellationToken ct)
    {
        var runner = new FeedRunner(
            "Polymarket",
            token => RunConnectionAsync(tickers, token),
            () => _bookUpdateSink.MarkAllStale(Platform),
            TimeSpan.FromSeconds(1));

        await runner.RunAsync(ct);
    }

    private async Task RunConnectionAsync(List<string> tickers, CancellationToken ct)
    {
        using var ws = new ClientWebSocket();

        long timestampMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();

        ws.Options.KeepAliveInterval = WebSocketPump.PingInterval;
        ws.Options.KeepAliveTimeout = WebSocketPump.PingTimeout;
        ws.Options.SetRequestHeader("X-PM-Access-Key", _pmApiKeyId);
        ws.Options.SetRequestHeader("X-PM-Timestamp", timestampMs.ToString());
        ws.Options.SetRequestHeader("X-PM-Signature", _signer.Sign(timestampMs, "GET", "/v1/ws/markets"));

        using var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        connectCts.CancelAfter(TimeSpan.FromSeconds(10));

        Uri serverUri = new Uri("wss://api.polymarket.us/v1/ws/markets");
        await ws.ConnectAsync(serverUri, connectCts.Token);
        Console.WriteLine("Connected to Polymarket!");

        // Polymarket allows 100 markets per subscription
        for (int i = 0; i < tickers.Count; i += 100)
        {
            var marketBatch = tickers.Skip(i).Take(100).ToArray();

            var message = new
            {
                subscribe = new
                {
                    requestId = Guid.NewGuid().ToString(),
                    subscriptionType = "SUBSCRIPTION_TYPE_MARKET_DATA",
                    marketSlugs = marketBatch
                }
            };

            byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(message);
            await ws.SendAsync(bytes, WebSocketMessageType.Text, true, ct);
        }

        var handler = new PolymarketMessageHandler(_pmService, _bookUpdateSink);
        var pump = new WebSocketPump(ws, handler.ProcessMessage);
        await pump.RunAsync(ct);
    }

    private Ed25519PrivateKeyParameters ParsePrivateKey(string pmPrivateKey)
    {
        byte[] decodedKey = Convert.FromBase64String(pmPrivateKey);

        if (decodedKey.Length != 64)
            throw new Exception($"User secret Polymarket:ApiPrivateKey should be 64 bytes, got {decodedKey.Length}");

        // The first half is the private key, the second half is the public key
        return new Ed25519PrivateKeyParameters(decodedKey, 0);
    }
}
