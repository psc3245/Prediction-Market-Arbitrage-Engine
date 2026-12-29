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
        return new OrderbookSnapshot
        {
            Ticker = snapshot.Ticker,
            MarketId = snapshot.MarketId,
            Clock = snapshot.Clock,
            YesDollars = snapshot.YesDollars,
            NoDollars = snapshot.NoDollars,
        };
    }

    public OrderbookDelta KalshiOrderbookDeltaMap(KalshiOrderbookDeltaMsg delta)
    {
        return new OrderbookDelta
        {
            Ticker = delta.Ticker,
            MarketId = delta.MarketId,
            Clock = delta.Clock,
            Price = delta.Price,
            FpDelta = delta.FpDelta,
            Side = delta.Side,
            Timestamp = delta.Timestamp,
            TimestampMS = delta.TimestampMS,
        };
    }
}