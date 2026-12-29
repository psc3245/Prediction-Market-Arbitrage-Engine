using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Core.Responses;
using Orderbook.Kalshi.WebSockets;
using Org.BouncyCastle.Crypto.Parameters;
using Org.BouncyCastle.Crypto.Signers;
using Org.BouncyCastle.OpenSsl;

namespace Orderbook.Kalshi;

public class KalshiClient 
{
    private HttpClient _httpClient;
    private ClientWebSocket _clientWebSocket;
    private KalshiService _kalshiService;
    private KalshiBookUpdateSink _bookUpdateSink;
    private string _kalshiApiKeyId;
    private string _kalshiPrivateKey;
    public KalshiClient(string kalshiApiKeyId, string kalshiPrivateKey, KalshiBookUpdateSink bookUpdateSink)
    {
        this._httpClient = new HttpClient();
        this._bookUpdateSink =  bookUpdateSink;
        this._kalshiApiKeyId = kalshiApiKeyId;
        this._kalshiPrivateKey = kalshiPrivateKey;
        this._kalshiService = new KalshiService();
    }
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
    public async Task<KalshiBookResponse?> GetOrdersByTickerAsync(string ticker)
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

        var WSParameters = PrepareWSParameters();
        
        ws.Options.SetRequestHeader("KALSHI-ACCESS-KEY", (string) WSParameters.GetValueOrDefault("api_key_id"));
        ws.Options.SetRequestHeader("KALSHI-ACCESS-SIGNATURE", (string) WSParameters.GetValueOrDefault("signature"));
        ws.Options.SetRequestHeader("KALSHI-ACCESS-TIMESTAMP", WSParameters.GetValueOrDefault("timestamp").ToString());
        
        using var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        connectCts.CancelAfter(TimeSpan.FromSeconds(10));
        
        Uri serverUri = new Uri("wss://external-api-ws.kalshi.com/trade-api/ws/v2");
        
        try
        {
            
            // 1. Connect (aborts if timeout or externalToken triggers)
            await ws.ConnectAsync(serverUri, connectCts.Token);
            Console.WriteLine("Connected!");

            // 2. Start listening in the background using the main token
            var receiveTask = ReceiveLoopAsync(ws, ct);
            
            var message = new
            {
                id = 1,
                cmd = "subscribe",
                @params = new
                {
                    channels = new[] { "orderbook_delta" },
                    market_tickers = tickers.ToArray(),
                }
            };

            byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(message);
            await ws.SendAsync(bytes, WebSocketMessageType.Text, endOfMessage: true, ct);

            // Wait for the receive loop to finish (or cancel)
            await receiveTask;
        }
        catch (OperationCanceledException)
        {
            Console.WriteLine("WebSocket operation was canceled.");
        }
        finally
        {
            // 4. Cleanly close the socket if it's still open
            if (ws.State == WebSocketState.Open || ws.State == WebSocketState.CloseReceived)
            {
                // Use CancellationToken.None (or a short timeout) so the close handshake finishes
                using var closeCts = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "Client closing", closeCts.Token);
            }
        }
    }
    
    
    private async Task ReceiveLoopAsync(ClientWebSocket ws, CancellationToken token)
    {
        var buffer = new byte[4096];

        // Keep listening until the token is canceled or the server closes the connection
        while (!token.IsCancellationRequested && ws.State == WebSocketState.Open)
        {
            // This awaits until a message arrives OR 'token' is canceled
            ValueWebSocketReceiveResult result = await ws.ReceiveAsync(buffer.AsMemory(), token);

            if (result.MessageType == WebSocketMessageType.Close)
            {
                Console.WriteLine("Server requested close.");
                break;
            }

            string message = Encoding.UTF8.GetString(buffer, 0, result.Count);
            var parsed = JsonSerializer.Deserialize<KalshiOrderbookResponseJson<JsonElement>>(message);
            if (parsed != null)
            {
                switch (parsed.Type)
                {
                    case "orderbook_snapshot":
                        var dataA = parsed.Message.Deserialize<KalshiOrderbookSnapshotMsg>();
                        var snapshot = _kalshiService.KalshiOrderbookSnapshotMap(dataA);
                        _bookUpdateSink.ProcessSnapshot(snapshot);
                        break;
                    case "orderbook_delta":
                        var dataB = parsed.Message.Deserialize<KalshiOrderbookDeltaMsg>();
                        var delta = _kalshiService.KalshiOrderbookDeltaMap(dataB);
                        _bookUpdateSink.ProcessDelta(delta);
                        break;
                }
            }
        }
    }

    private Dictionary<string, object> PrepareWSParameters()
    {
        var returnValue = new Dictionary<string, object>();

        var api_key_id = _kalshiApiKeyId;
        if (api_key_id == null) throw new Exception("KALSHI_API_KEY_ID environment variable not set");
        returnValue.Add("api_key_id", api_key_id);

        var kalshi_private_key = _kalshiPrivateKey;
        if (kalshi_private_key == null) throw new Exception("KALSHI_PRIVATE_KEY environment variable not set");
        returnValue.Add("kalshi_private_key", kalshi_private_key);

        // 1. Normalize literal "\n" from .env into real newlines so PemReader can parse the PKCS#8 container
        string pemKey = kalshi_private_key.Replace("\\n", "\n");
        using var reader = new StringReader(pemKey);
        var pemReader = new PemReader(reader);
        var privateKey = (Ed25519PrivateKeyParameters)pemReader.ReadObject();

        var timestampMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        returnValue.Add("timestamp", timestampMs);

        // 2. Initialize the signer and feed the raw message bytes
        var message = timestampMs + "GET" + "/trade-api/ws/v2";
        byte[] messageBytes = Encoding.UTF8.GetBytes(message);
        var signer = new Ed25519Signer();
        signer.Init(true, privateKey);
        signer.BlockUpdate(messageBytes, 0, messageBytes.Length);

        // 3. Generate the 64-byte signature and convert to Base64 string for the HTTP header
        byte[] signatureBytes = signer.GenerateSignature();
        string signatureBase64 = Convert.ToBase64String(signatureBytes);
        returnValue.Add("signature", signatureBase64);

        return returnValue;
    }


    public string ConstructOrderbookUrlFromTicker(string ticker)
    {
        return "https://external-api.kalshi.com/trade-api/v2/markets/" + ticker + "/orderbook";
    }
}