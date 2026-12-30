using Core;
using Orderbook;
using Orderbook.Polymarket;
using Orderbook.Polymarket.JSON;

namespace CoreTests;

public class PolymarketServiceTests
{
    private PolymarketService _service = null!;

    [SetUp]
    public void Setup()
    {
        _service = new PolymarketService();
    }

    private static PolymarketOrderbookResponseJson Message(string? state, string? price = "0.60", string? qty = "10")
    {
        var level = new PolymarketOrder { Px = new Px { Value = price! }, Qty = qty! };
        return new PolymarketOrderbookResponseJson
        {
            MarketData = new MarketData { MarketSlug = "a", State = state!, Bids = new List<PolymarketOrder> { level } }
        };
    }

    [TestCase("MARKET_STATE_HALTED")]
    [TestCase("MARKET_STATE_SUSPENDED")]
    [TestCase("MARKET_STATE_SOMETHING_NEW")]
    [TestCase(null)]
    public void MarketThatIsNotOpenHasNoPricesUntilItReopens(string? state)
    {
        var book = new Core.Orderbook(Platform.POLYMARKET, "a");
        book.ProcessBookSnapshot(_service.PolymarketOrderbookSnapshotMap(Message("MARKET_STATE_OPEN"), DateTimeOffset.UtcNow));
        Assert.That(book.GetView().Status, Is.EqualTo(BookStatus.Live));

        book.ProcessBookSnapshot(_service.PolymarketOrderbookSnapshotMap(Message(state), DateTimeOffset.UtcNow));
        Assert.That(book.GetView().Status, Is.EqualTo(BookStatus.NotTrading));
        Assert.That(book.GetView().BestBid, Is.Null);

        book.ProcessBookSnapshot(_service.PolymarketOrderbookSnapshotMap(Message("MARKET_STATE_OPEN"), DateTimeOffset.UtcNow));
        Assert.That(book.GetView().BestBid!.SharePrice, Is.EqualTo(0.60m));
    }

    [TestCase("junk", "10")]
    [TestCase(null, "10")]
    [TestCase("0.60", null)]
    [TestCase("0.60", "-1")]
    public void BadLevelThrows(string? price, string? qty)
    {
        Assert.Throws<FormatException>(() =>
            _service.PolymarketOrderbookSnapshotMap(Message("MARKET_STATE_OPEN", price, qty), DateTimeOffset.UtcNow));
    }

    [Test]
    public void HandlerUpdatesTheBookAndThrowsOnErrors()
    {
        var book = new Core.Orderbook(Platform.POLYMARKET, "a");
        var sink = new BookUpdateSink();
        sink.RegisterBook(book);
        var handler = new PolymarketMessageHandler(_service, sink);

        handler.ProcessMessage("""{"heartbeat":{}}""");
        handler.ProcessMessage("""{"marketData":{"marketSlug":"a","state":"MARKET_STATE_OPEN","bids":[{"px":{"value":"0.10"},"qty":"5"}],"offers":[],"transactTime":"2026-12-29T00:00:00Z"}}""");

        Assert.That(book.GetView().BestBid!.SharePrice, Is.EqualTo(0.10m));
        Assert.That(book.GetView().LastVenueTime, Is.EqualTo(DateTimeOffset.Parse("2026-12-29T00:00:00Z")));
        Assert.Throws<InvalidDataException>(() => handler.ProcessMessage("""{"requestId":"1","error":"bad slug"}"""));
    }
}
