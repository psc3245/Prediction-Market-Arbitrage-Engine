using System.Text.Json;
using Core;
using Orderbook.Polymarket.JSON;

namespace Orderbook.Polymarket;

// Throws when the books can't be trusted anymore, which makes the client reconnect
public class PolymarketMessageHandler
{
    private PolymarketService _pmService;
    private IBookUpdateSink _bookUpdateSink;

    public PolymarketMessageHandler(PolymarketService pmService, IBookUpdateSink bookUpdateSink)
    {
        this._pmService = pmService;
        this._bookUpdateSink = bookUpdateSink;
    }

    public void ProcessMessage(string message)
    {
        DateTimeOffset receivedTime = DateTimeOffset.UtcNow;

        using var document = JsonDocument.Parse(message);
        var root = document.RootElement;

        if (root.TryGetProperty("heartbeat", out _)) return;

        // We only send subscribes, so an error means we aren't getting some of the data
        if (root.TryGetProperty("error", out var error))
        {
            throw new InvalidDataException($"Polymarket sent an error: {error}");
        }

        var data = root.Deserialize<PolymarketOrderbookResponseJson>();

        if (data?.MarketData == null) return;

        var snapshot = _pmService.PolymarketOrderbookSnapshotMap(data, receivedTime);
        _bookUpdateSink.ProcessSnapshot(snapshot);
    }
}
