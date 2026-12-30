using System.Net.WebSockets;
using System.Text.Json;
using Core;
using Org.BouncyCastle.Crypto.Parameters;
using Org.BouncyCastle.OpenSsl;

namespace Orderbook.Kalshi;

public class KalshiClient : IMarketClient
{
    private HttpClient _httpClient;
    private KalshiService _kalshiService;
    private IBookUpdateSink _bookUpdateSink;
    private string _kalshiApiKeyId;
    private RequestSigner _signer;

    public Platform Platform => Platform.KALSHI;

    // Throws if the keys are missing or bad, since reconnecting can't fix that
    public KalshiClient(string? kalshiApiKeyId, string? kalshiPrivateKey, IBookUpdateSink bookUpdateSink)
    {
        if (string.IsNullOrWhiteSpace(kalshiApiKeyId)) throw new Exception("User secret Kalshi:ApiKeyId is not set");
        if (string.IsNullOrWhiteSpace(kalshiPrivateKey)) throw new Exception("User secret Kalshi:ApiPrivateKey is not set");

        this._httpClient = new HttpClient();
        this._bookUpdateSink = bookUpdateSink;
        this._kalshiApiKeyId = kalshiApiKeyId;
        this._signer = new RequestSigner(ParsePrivateKey(kalshiPrivateKey));
        this._kalshiService = new KalshiService();
    }

    public async Task<List<string>> GetAllMarketsAsync()
    {
        var url = "https://external-api-read.kalshi.com/trade-api/v2/markets?limit=100&status=open&mve_filter=exclude";
        using var response = await this._httpClient.GetAsync(url);
        response.EnsureSuccessStatusCode();

        var json = await response.Content.ReadAsStringAsync();
        var result = JsonSerializer.Deserialize<KalshiGetMarketsResponse>(json);

        if (result?.Markets == null) return new List<string>();

        List<string> tickers = new List<string>();
        foreach (var market in result.Markets)
        {
            tickers.Add(market.Ticker);
        }
        return tickers;
    }

    public async Task ConnectAndUpdateOrderbook(List<string> tickers, CancellationToken ct)
    {
        var runner = new FeedRunner(
            "Kalshi",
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
        ws.Options.SetRequestHeader("KALSHI-ACCESS-KEY", _kalshiApiKeyId);
        ws.Options.SetRequestHeader("KALSHI-ACCESS-SIGNATURE", _signer.Sign(timestampMs, "GET", "/trade-api/ws/v2"));
        ws.Options.SetRequestHeader("KALSHI-ACCESS-TIMESTAMP", timestampMs.ToString());

        using var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        connectCts.CancelAfter(TimeSpan.FromSeconds(10));

        Uri serverUri = new Uri("wss://external-api-ws.kalshi.com/trade-api/ws/v2");
        await ws.ConnectAsync(serverUri, connectCts.Token);
        Console.WriteLine("Connected to Kalshi!");

        var message = new
        {
            id = 1,
            cmd = "subscribe",
            @params = new
            {
                channels = new[] { "orderbook_delta" },
                market_tickers = tickers.ToArray(),
                use_yes_price = true, // Kalshi's default will change, and KalshiService relies on this
            }
        };

        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(message);
        await ws.SendAsync(bytes, WebSocketMessageType.Text, endOfMessage: true, ct);

        var handler = new KalshiMessageHandler(_kalshiService, _bookUpdateSink);
        var pump = new WebSocketPump(ws, handler.ProcessMessage);
        await pump.RunAsync(ct);
    }

    private Ed25519PrivateKeyParameters ParsePrivateKey(string kalshiPrivateKey)
    {
        // Turn literal "\n" into real newlines so PemReader can parse the PKCS#8 container
        string pemKey = kalshiPrivateKey.Replace("\\n", "\n");
        using var reader = new StringReader(pemKey);
        var pemReader = new PemReader(reader);

        if (pemReader.ReadObject() is not Ed25519PrivateKeyParameters privateKey)
        {
            throw new Exception("User secret Kalshi:ApiPrivateKey is not an Ed25519 private key");
        }

        return privateKey;
    }
}
