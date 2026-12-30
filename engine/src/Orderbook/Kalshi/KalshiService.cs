using System.Globalization;
using Core;
using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiService
{
    public KalshiService()
    {
    }

    public OrderbookSnapshot KalshiOrderbookSnapshotMap(KalshiOrderbookSnapshotMsg snapshot)
    {
        var bids = new List<Order>();
        if (snapshot.YesDollars is not null)
        {
            foreach (var level in snapshot.YesDollars)
            {
                if (level.Count >= 2 &&
                    decimal.TryParse(level[0], NumberStyles.Number, CultureInfo.InvariantCulture, out var price) &&
                    decimal.TryParse(level[1], NumberStyles.Number, CultureInfo.InvariantCulture, out var shares) &&
                    shares > 0)
                {
                    bids.Add(new Order(price, shares));
                }
            }
        }

        var asks = new List<Order>();
        if (snapshot.NoDollars is not null)
        {
            foreach (var level in snapshot.NoDollars)
            {
                if (level.Count >= 2 &&
                    decimal.TryParse(level[0], NumberStyles.Number, CultureInfo.InvariantCulture, out var noPrice) &&
                    decimal.TryParse(level[1], NumberStyles.Number, CultureInfo.InvariantCulture, out var shares) &&
                    shares > 0)
                {
                    // NO bid at $0.30 == YES ask at $0.70
                    asks.Add(new Order(1.0m - noPrice, shares));
                }
            }
        }

        return new OrderbookSnapshot
        {
            Ticker = snapshot.Ticker,
            MarketId = snapshot.MarketId,
            Clock = snapshot.Clock,
            Bids = bids,
            Asks = asks
        };
    }

    public OrderbookDelta KalshiOrderbookDeltaMap(KalshiOrderbookDeltaMsg delta)
    {
        if (!decimal.TryParse(delta.Price, NumberStyles.Number, CultureInfo.InvariantCulture, out var rawPrice) ||
            !decimal.TryParse(delta.FpDelta, NumberStyles.Number, CultureInfo.InvariantCulture, out var sizeDelta))
        {
            throw new FormatException($"Invalid Kalshi delta for {delta.Ticker}: price='{delta.Price}', delta='{delta.FpDelta}'");
        }

        bool isYes = string.Equals(delta.Side, "yes", StringComparison.OrdinalIgnoreCase);

        return new OrderbookDelta
        {
            Ticker = delta.Ticker,
            MarketId = delta.MarketId,
            Clock = delta.Clock,
            Side = isYes ? BookSide.Bid : BookSide.Ask,
            Price = isYes ? rawPrice : 1.0m - rawPrice,
            Size = sizeDelta,
            IsAbsoluteSize = false,
            TimestampMs = delta.TimestampMS
        };
    }
}