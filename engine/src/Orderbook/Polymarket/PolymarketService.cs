using System.Globalization;
using Core;
using Orderbook.Polymarket.JSON;

namespace Orderbook.Polymarket;

public class PolymarketService
{
    public PolymarketService()
    {
    }

    public OrderbookSnapshot PolymarketOrderbookSnapshotMap(PolymarketOrderbookResponseJson snapshot, DateTimeOffset receivedTime)
    {
        var unwrapped = snapshot.MarketData
                        ?? throw new ArgumentNullException(nameof(snapshot.MarketData), "MarketData is null");

        var bids = new List<Order>();
        if (unwrapped.Bids is not null)
        {
            foreach (var pmOrder in unwrapped.Bids)
            {
                var order = PolymarketOrderToOrder(pmOrder);
                if (order.ShareQuantity > 0)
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
                var order = PolymarketOrderToOrder(pmOrder);
                if (order.ShareQuantity > 0)
                {
                    asks.Add(order);
                }
            }
        }

        return new OrderbookSnapshot(Platform.POLYMARKET, unwrapped.MarketSlug)
        {
            IsTrading = unwrapped.State == "MARKET_STATE_OPEN", // Anything else, or no state, is not tradable
            Bids = bids,
            Asks = asks,
            VenueTime = unwrapped.TransactTime,
            ReceivedTime = receivedTime
        };
    }

    // Throws on a bad level, since skipping it would leave a hole in the book
    public Order PolymarketOrderToOrder(PolymarketOrder pmOrder)
    {
        if (!decimal.TryParse(pmOrder?.Px?.Value, NumberStyles.Number, CultureInfo.InvariantCulture, out var price) ||
            !decimal.TryParse(pmOrder?.Qty, NumberStyles.Number, CultureInfo.InvariantCulture, out var shares) ||
            shares < 0)
        {
            throw new FormatException($"Invalid Polymarket level: price='{pmOrder?.Px?.Value}', qty='{pmOrder?.Qty}'");
        }

        return new Order(price, shares);
    }
}
