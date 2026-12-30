using System.Globalization;
using Core;
using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiService
{
    public KalshiService()
    {
    }

    public OrderbookSnapshot KalshiOrderbookSnapshotMap(KalshiOrderbookSnapshotMsg snapshot, long? sendingTimestampMs, DateTimeOffset receivedTime)
    {
        var bids = MapLevels(snapshot.Ticker, snapshot.YesDollars);

        // We subscribe with use_yes_price, so NO levels already arrive as YES prices
        var asks = MapLevels(snapshot.Ticker, snapshot.NoDollars);

        return new OrderbookSnapshot(Platform.KALSHI, snapshot.Ticker)
        {
            MarketId = snapshot.MarketId,
            Clock = snapshot.Clock,
            Bids = bids,
            Asks = asks,
            VenueTime = ToTime(sendingTimestampMs), // Snapshots only have the time Kalshi sent them
            ReceivedTime = receivedTime
        };
    }

    // Throws on a bad level, since skipping it would leave a hole in the book
    private List<Order> MapLevels(string ticker, List<List<string>>? levels)
    {
        var orders = new List<Order>();

        // Kalshi leaves the side out when it has no orders
        if (levels is null) return orders;

        foreach (var level in levels)
        {
            if (level.Count < 2 ||
                !decimal.TryParse(level[0], NumberStyles.Number, CultureInfo.InvariantCulture, out var price) ||
                !decimal.TryParse(level[1], NumberStyles.Number, CultureInfo.InvariantCulture, out var shares) ||
                shares < 0)
            {
                throw new FormatException($"Invalid Kalshi level for {ticker}: [{string.Join(", ", level)}]");
            }

            if (shares > 0)
            {
                orders.Add(new Order(price, shares));
            }
        }

        return orders;
    }

    public OrderbookDelta KalshiOrderbookDeltaMap(KalshiOrderbookDeltaMsg delta, DateTimeOffset receivedTime)
    {
        if (!decimal.TryParse(delta.Price, NumberStyles.Number, CultureInfo.InvariantCulture, out var price) ||
            !decimal.TryParse(delta.FpDelta, NumberStyles.Number, CultureInfo.InvariantCulture, out var sizeDelta))
        {
            throw new FormatException($"Invalid Kalshi delta for {delta.Ticker}: price='{delta.Price}', delta='{delta.FpDelta}'");
        }

        bool isYes = string.Equals(delta.Side, "yes", StringComparison.OrdinalIgnoreCase);
        bool isNo = string.Equals(delta.Side, "no", StringComparison.OrdinalIgnoreCase);

        if (!isYes && !isNo)
        {
            throw new FormatException($"Invalid Kalshi delta for {delta.Ticker}: side='{delta.Side}'");
        }

        return new OrderbookDelta(Platform.KALSHI, delta.Ticker)
        {
            MarketId = delta.MarketId,
            Clock = delta.Clock,
            Side = isYes ? BookSide.Bid : BookSide.Ask,
            Price = price, // Already a YES price for both sides
            Size = sizeDelta,
            VenueTime = ToTime(delta.TimestampMS),
            ReceivedTime = receivedTime
        };
    }

    private DateTimeOffset? ToTime(long? timestampMs)
    {
        if (timestampMs is null) return null;
        return DateTimeOffset.FromUnixTimeMilliseconds(timestampMs.Value);
    }
}