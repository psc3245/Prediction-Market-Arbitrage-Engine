using System.Globalization;
using Core;
using Orderbook.Kalshi.WebSockets;
using Orderbook.Polymarket.JSON;

namespace Orderbook.Polymarket;

public class PolymarketService
{
    public PolymarketService()
    {
    }

    public OrderbookSnapshot PolymarketOrderbookSnapshotMap(PolymarketOrderbookResponseJson snapshot)
    {
        var unwrapped = snapshot.MarketData
                        ?? throw new ArgumentNullException(nameof(snapshot.MarketData), "MarketData is null");

        var bids = new List<Order>();
        if (unwrapped.Bids is not null)
        {
            foreach (var pmOrder in unwrapped.Bids)
            {
                if (PolymarketOrderToOrder(pmOrder) is { } order)
                {
                    bids.Add(order);
                }
            }
        }

        var asks = new List<Order>();
        if (unwrapped.Asks is not null)
        {
            foreach (var pmOrder in unwrapped.Asks)
            {
                if (PolymarketOrderToOrder(pmOrder) is { } order)
                {
                    asks.Add(order);
                }
            }
        }

        return new OrderbookSnapshot
        {
            Ticker = unwrapped.MarketSlug,
            MarketId = null,
            Clock = null,
            Bids = bids,
            Asks = asks
        };
    }

    public Order? PolymarketOrderToOrder(PolymarketOrder pmOrder)
    {
        if (pmOrder?.Px?.Value is null || pmOrder.Qty is null)
            return null;

        if (decimal.TryParse(pmOrder.Px.Value, NumberStyles.Number, CultureInfo.InvariantCulture, out var price) &&
            decimal.TryParse(pmOrder.Qty, NumberStyles.Number, CultureInfo.InvariantCulture, out var shares) &&
            shares > 0)
        {
            return new Order(price, shares);
        }

        return null;
    }
}