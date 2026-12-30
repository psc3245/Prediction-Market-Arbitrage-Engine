using System.Text.Json;
using Core;
using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

// Make a new one for every connection, since Kalshi restarts sequence numbers.
// Throws when the books can't be trusted anymore, which makes the client reconnect.
public class KalshiMessageHandler
{
    private KalshiService _kalshiService;
    private IBookUpdateSink _bookUpdateSink;
    private Dictionary<long, long> _lastSequences; // subscription id -> last seq seen

    public KalshiMessageHandler(KalshiService kalshiService, IBookUpdateSink bookUpdateSink)
    {
        this._kalshiService = kalshiService;
        this._bookUpdateSink = bookUpdateSink;
        this._lastSequences = new Dictionary<long, long>();
    }

    public void ProcessMessage(string message)
    {
        DateTimeOffset receivedTime = DateTimeOffset.UtcNow;

        var parsed = JsonSerializer.Deserialize<KalshiOrderbookResponseJson<JsonElement>>(message);

        if (parsed is null) return;

        // Not every message type has a seq
        if (parsed.Sequence is not null)
        {
            CheckSequence(parsed.SubscriptionId, parsed.Sequence.Value);
        }

        switch (parsed.Type)
        {
            case "orderbook_snapshot":
                var dataA = parsed.Message.Deserialize<KalshiOrderbookSnapshotMsg>();
                if (dataA is not null)
                {
                    var snapshot = _kalshiService.KalshiOrderbookSnapshotMap(dataA, parsed.SendingTimestampMs, receivedTime);
                    _bookUpdateSink.ProcessSnapshot(snapshot);
                }
                break;

            case "orderbook_delta":
                var dataB = parsed.Message.Deserialize<KalshiOrderbookDeltaMsg>();
                if (dataB is not null)
                {
                    var delta = _kalshiService.KalshiOrderbookDeltaMap(dataB, receivedTime);
                    _bookUpdateSink.ProcessDelta(delta);
                }
                break;

            // We only send one subscribe, so either of these means we aren't getting data
            case "error":
            case "unsubscribed":
                throw new InvalidDataException($"Kalshi sent '{parsed.Type}': {parsed.Message}");
        }
    }

    // seq is shared by every market in the subscription, so a gap could affect any book
    private void CheckSequence(long subscriptionId, long sequence)
    {
        if (_lastSequences.TryGetValue(subscriptionId, out var last) && sequence != last + 1)
        {
            throw new InvalidDataException($"Kalshi sequence gap: expected {last + 1}, got {sequence}");
        }

        _lastSequences[subscriptionId] = sequence;
    }
}
