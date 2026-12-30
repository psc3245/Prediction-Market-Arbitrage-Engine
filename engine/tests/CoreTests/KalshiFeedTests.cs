using Core;
using Orderbook;
using Orderbook.Kalshi;

namespace CoreTests;

public class KalshiFeedTests
{
    private Core.Orderbook _a = null!;
    private Core.Orderbook _b = null!;
    private BookUpdateSink _sink = null!;
    private KalshiMessageHandler _handler = null!;

    [SetUp]
    public void Setup()
    {
        _a = new Core.Orderbook(Platform.KALSHI, "A");
        _b = new Core.Orderbook(Platform.KALSHI, "B");
        _sink = new BookUpdateSink();
        _sink.RegisterBook(_a);
        _sink.RegisterBook(_b);
        _handler = new KalshiMessageHandler(new KalshiService(), _sink);
    }

    private static string Snapshot(string ticker, long seq) =>
        $$$"""{"type":"orderbook_snapshot","sid":1,"seq":{{{seq}}},"msg":{"market_ticker":"{{{ticker}}}","yes_dollars_fp":[["0.6000","10.00"]],"no_dollars_fp":[["0.6200","5.00"]]}}""";

    private static string Delta(string ticker, long seq, string side, string price, string size) =>
        $$$"""{"type":"orderbook_delta","sid":1,"seq":{{{seq}}},"msg":{"market_ticker":"{{{ticker}}}","side":"{{{side}}}","price_dollars":"{{{price}}}","delta_fp":"{{{size}}}"}}""";

    [Test]
    public void NoSidePricesAreUsedAsYesPrices()
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        Assert.That(_a.GetView().BestBid!.SharePrice, Is.EqualTo(0.60m));
        Assert.That(_a.GetView().BestAsk!.SharePrice, Is.EqualTo(0.62m));

        _handler.ProcessMessage(Delta("A", 2, "no", "0.6100", "3.00"));
        Assert.That(_a.GetView().BestAsk!.SharePrice, Is.EqualTo(0.61m));
    }

    [Test]
    public void SequenceIsSharedAcrossMarketsAndIgnoresMessagesWithoutOne()
    {
        _handler.ProcessMessage("""{"id":1,"type":"subscribed","msg":{"channel":"orderbook_delta","sid":1}}""");
        _handler.ProcessMessage(Snapshot("A", 2));
        _handler.ProcessMessage(Snapshot("B", 3));
        _handler.ProcessMessage(Delta("A", 4, "yes", "0.6000", "-4.00"));

        Assert.That(_a.GetView().BestBid!.ShareQuantity, Is.EqualTo(6m));
        Assert.That(_b.GetView().Status, Is.EqualTo(BookStatus.Live));
    }

    [TestCase(4)] // skipped 3
    [TestCase(2)] // repeated
    public void SequenceBreakThrowsWithoutApplyingTheDelta(long seq)
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        _handler.ProcessMessage(Snapshot("B", 2));

        Assert.Throws<InvalidDataException>(() => _handler.ProcessMessage(Delta("A", seq, "yes", "0.6000", "7.00")));
        Assert.That(_a.GetView().BestBid!.ShareQuantity, Is.EqualTo(10m));
    }

    [Test]
    public void ErrorMessageThrows()
    {
        Assert.Throws<InvalidDataException>(() =>
            _handler.ProcessMessage("""{"type":"error","sid":1,"msg":{"code":10,"msg":"channel error"}}"""));
    }

    [Test]
    public void StaleBookIsEmptyAndIgnoresDeltasUntilTheNextSnapshot()
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        _sink.MarkAllStale(Platform.KALSHI);

        Assert.That(_a.GetView().Status, Is.EqualTo(BookStatus.Stale));
        Assert.That(_a.GetView().BestBid, Is.Null);
        Assert.That(_a.GetView().Asks, Is.Empty);

        _handler.ProcessMessage(Delta("A", 2, "yes", "0.5000", "7.00"));
        Assert.That(_a.GetView().BestBid, Is.Null);

        new KalshiMessageHandler(new KalshiService(), _sink).ProcessMessage(Snapshot("A", 1));
        Assert.That(_a.GetView().Status, Is.EqualTo(BookStatus.Live));
        Assert.That(_a.GetView().BestBid!.SharePrice, Is.EqualTo(0.60m));
    }

    [TestCase("0.5000", "-1.00")] // level doesn't exist
    [TestCase("0.6000", "-11.00")] // level only has 10
    public void ImpossibleNegativeDeltaThrows(string price, string size)
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        Assert.Throws<InvalidDataException>(() => _handler.ProcessMessage(Delta("A", 2, "yes", price, size)));
    }

    [Test]
    public void DeltaToZeroRemovesTheLevel()
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        _handler.ProcessMessage(Delta("A", 2, "yes", "0.6000", "-10.00"));
        Assert.That(_a.GetView().Bids, Is.Empty);
    }

    [TestCase("""["junk","10.00"]""")]
    [TestCase("""["0.6000","junk"]""")]
    [TestCase("""["0.6000","-1.00"]""")]
    [TestCase("""["0.6000"]""")]
    public void BadSnapshotLevelThrows(string level)
    {
        string message = """{"type":"orderbook_snapshot","sid":1,"seq":1,"msg":{"market_ticker":"A","yes_dollars_fp":[LEVEL]}}""";
        Assert.Throws<FormatException>(() => _handler.ProcessMessage(message.Replace("LEVEL", level)));
        Assert.That(_a.GetView().Status, Is.EqualTo(BookStatus.AwaitingSnapshot));
    }

    [Test]
    public void UnknownDeltaSideThrows()
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        Assert.Throws<FormatException>(() => _handler.ProcessMessage(Delta("A", 2, "maybe", "0.6000", "1.00")));
    }

    [Test]
    public void BookKeepsVenueAndReceivedTimes()
    {
        Assert.That(_a.GetView().LastReceivedTime, Is.Null);

        var before = DateTimeOffset.UtcNow;
        _handler.ProcessMessage("""{"type":"orderbook_snapshot","sid":1,"seq":1,"sending_ts_ms":1000,"msg":{"market_ticker":"A"}}""");
        Assert.That(_a.GetView().LastVenueTime, Is.EqualTo(DateTimeOffset.FromUnixTimeMilliseconds(1000)));
        Assert.That(_a.GetView().LastReceivedTime, Is.InRange(before, DateTimeOffset.UtcNow));

        _handler.ProcessMessage("""{"type":"orderbook_delta","sid":1,"seq":2,"msg":{"market_ticker":"A","side":"yes","price_dollars":"0.5","delta_fp":"1","ts_ms":2000}}""");
        Assert.That(_a.GetView().LastVenueTime, Is.EqualTo(DateTimeOffset.FromUnixTimeMilliseconds(2000)));

        // Without ts_ms the venue time is unknown, not 1970
        _handler.ProcessMessage(Delta("A", 3, "yes", "0.5", "1"));
        Assert.That(_a.GetView().LastVenueTime, Is.Null);
    }

    [Test]
    public void ViewDoesNotChangeWhenTheBookDoes()
    {
        _handler.ProcessMessage(Snapshot("A", 1));
        var view = _a.GetView();
        _handler.ProcessMessage(Delta("A", 2, "yes", "0.6000", "-4.00"));

        Assert.That(view.BestBid!.ShareQuantity, Is.EqualTo(10m));
        Assert.That(_a.GetView().BestBid!.ShareQuantity, Is.EqualTo(6m));
    }

    [Test]
    public void SameTickerOnTwoPlatformsStaysSeparate()
    {
        var pm = new Core.Orderbook(Platform.POLYMARKET, "A");
        _sink.RegisterBook(pm);

        _handler.ProcessMessage(Snapshot("A", 1));
        Assert.That(pm.GetView().Status, Is.EqualTo(BookStatus.AwaitingSnapshot));

        _sink.MarkAllStale(Platform.POLYMARKET);
        Assert.That(pm.GetView().Status, Is.EqualTo(BookStatus.Stale));
        Assert.That(_a.GetView().Status, Is.EqualTo(BookStatus.Live));
    }
}
