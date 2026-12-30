using Orderbook;
using Orderbook.Kalshi;
using Orderbook.Polymarket;

namespace CoreTests;

public class ClientKeyTests
{
    [TestCase(null, "key")]
    [TestCase("id", null)]
    [TestCase("id", "not a pem")]
    public void KalshiThrowsOnBadKeys(string? id, string? key)
    {
        Assert.Catch(() => new KalshiClient(id, key, new BookUpdateSink()));
    }

    [TestCase(null, "key")]
    [TestCase("id", null)]
    [TestCase("id", "c2hvcnQ=")]
    public void PolymarketThrowsOnBadKeys(string? id, string? key)
    {
        Assert.Catch(() => new PolymarketClient(id, key, new BookUpdateSink()));
    }
}
