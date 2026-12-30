using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using Core;
using Orderbook.Polymarket.JSON;
using Org.BouncyCastle.Crypto.Parameters;
using Org.BouncyCastle.Crypto.Signers;

namespace Orderbook.Polymarket;

public class PolymarketClient
{
    private HttpClient _httpClient;
    private PolymarketService _pmService;
    private IBookUpdateSink _bookUpdateSink;
    private string _pmApiKeyId;
    private string _pmPrivateKey;

    public PolymarketClient(string pmApiKeyId, string pmPrivateKey, IBookUpdateSink bookUpdateSink)
    {
        this._httpClient = new HttpClient();
        this._pmService = new PolymarketService();
        this._bookUpdateSink = bookUpdateSink;
        this._pmApiKeyId = pmApiKeyId;
        this._pmPrivateKey = pmPrivateKey;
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

    public async Task<PolymarketOrderbookResponseJson?> GetOrdersByTickerAsync(string ticker)
    {
        var url = ConstructOrderbookUrlFromTicker(ticker);
        try
        {
            using HttpResponseMessage response = await _httpClient.GetAsync(url);
            response.EnsureSuccessStatusCode();

            var json = await response.Content.ReadAsStringAsync();
            return JsonSerializer.Deserialize<PolymarketOrderbookResponseJson>(json);
        }
        catch (HttpRequestException e)
        {
            Console.WriteLine("\nException Caught!");
            Console.WriteLine("Message :{0} ", e.Message);
            return null;
        }
    }

    public void RegisterBooks(List<string> tickers)
    {
        foreach (var ticker in tickers)
        {
            _bookUpdateSink.RegisterBook(ticker);
        }
    }

    public async Task ConnectAndUpdateOrderbook(List<string> tickers, CancellationToken ct)
    {
        RegisterBooks(tickers);

        using var ws = new ClientWebSocket();

        var wsParameters = PrepareWSParameters();

        ws.Options.SetRequestHeader("X-PM-Access-Key", wsParameters["api_key_id"]);
        ws.Options.SetRequestHeader("X-PM-Timestamp", wsParameters["timestamp"]);
        ws.Options.SetRequestHeader("X-PM-Signature", wsParameters["signature"]);

        using var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        connectCts.CancelAfter(TimeSpan.FromSeconds(10));

        Uri serverUri = new Uri("wss://api.polymarket.us/v1/ws/markets");

        try
        {
            await ws.ConnectAsync(serverUri, connectCts.Token);
            Console.WriteLine("Connected to Polymarket!");

            var receiveTask = ReceiveLoopAsync(ws, ct);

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

                Console.WriteLine($"Subscribed to {marketBatch.Length} Polymarket markets.");
            }

            await receiveTask;
        }
        catch (OperationCanceledException)
        {
            Console.WriteLine("WebSocket operation was canceled.");
        }
        catch (WebSocketException e)
        {
            Console.WriteLine($"WebSocket error: {e.Message}");
        }
        finally
        {
            if (ws.State == WebSocketState.Open || ws.State == WebSocketState.CloseReceived)
            {
                using var closeCts = new CancellationTokenSource(TimeSpan.FromSeconds(2));

                try
                {
                    await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "Client closing", closeCts.Token);
                }
                catch (WebSocketException) { }
                catch (OperationCanceledException) { }
            }
        }
    }

    private async Task ReceiveLoopAsync(ClientWebSocket ws, CancellationToken token)
    {
        var buffer = new byte[4096];

        while (!token.IsCancellationRequested && ws.State == WebSocketState.Open)
        {
            using var ms = new MemoryStream();
            ValueWebSocketReceiveResult result;

            do
            {
                result = await ws.ReceiveAsync(buffer.AsMemory(), token);

                if (result.MessageType == WebSocketMessageType.Close)
                {
                    Console.WriteLine("Server requested close.");
                    return;
                }

                if (result.MessageType != WebSocketMessageType.Text)
                    continue;

                ms.Write(buffer, 0, result.Count);
            } while (!result.EndOfMessage);

            if (result.MessageType != WebSocketMessageType.Text)
                continue;

            string message = Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length);

            try
            {
                using var document = JsonDocument.Parse(message);
                var root = document.RootElement;

                if (root.TryGetProperty("heartbeat", out _))
                {
                    continue;
                }

                if (root.TryGetProperty("error", out var error))
                {
                    Console.WriteLine($"Polymarket WebSocket error: {error}");
                    continue;
                }

                var data = root.Deserialize<PolymarketOrderbookResponseJson>();

                if (data?.MarketData == null)
                    continue;

                var snapshot = _pmService.PolymarketOrderbookSnapshotMap(data);
                _bookUpdateSink.ProcessSnapshot(snapshot);
            }
            catch (JsonException e)
            {
                Console.WriteLine($"Failed to parse Polymarket message: {e.Message}");
                Console.WriteLine(message);
            }
        }
    }

    public Dictionary<string, string> PrepareWSParameters()
    {
        var returnValue = new Dictionary<string, string>();

        var api_key_id = _pmApiKeyId;
        if (string.IsNullOrWhiteSpace(api_key_id))
            throw new Exception("POLYMARKET_API_KEY_ID environment variable not set");

        returnValue.Add("api_key_id", api_key_id);

        var pm_private_key = _pmPrivateKey;
        if (string.IsNullOrWhiteSpace(pm_private_key))
            throw new Exception("POLYMARKET_PRIVATE_KEY environment variable not set");

        byte[] decodedKey = Convert.FromBase64String(pm_private_key);

        if (decodedKey.Length != 64)
            throw new Exception($"Expected a 64-byte private key, got {decodedKey.Length} bytes.");

        byte[] privateKeyBytes = decodedKey.Take(32).ToArray();
        var privateKey = new Ed25519PrivateKeyParameters(privateKeyBytes, 0);

        var timestampMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        returnValue.Add("timestamp", timestampMs.ToString());

        var message = timestampMs + "GET" + "/v1/ws/markets";
        byte[] messageBytes = Encoding.UTF8.GetBytes(message);

        var signer = new Ed25519Signer();
        signer.Init(true, privateKey);
        signer.BlockUpdate(messageBytes, 0, messageBytes.Length);

        byte[] signatureBytes = signer.GenerateSignature();
        string signatureBase64 = Convert.ToBase64String(signatureBytes);

        returnValue.Add("signature", signatureBase64);

        return returnValue;
    }

    public string ConstructOrderbookUrlFromTicker(string ticker)
    {
        return "https://gateway.polymarket.us/v1/markets/" + Uri.EscapeDataString(ticker) + "/book";
    }
}