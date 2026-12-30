namespace Core;

// A copy of a book at one moment. It doesn't change when the book does.
public class BookView
{
    public BookStatus Status { get; }
    public IReadOnlyList<Order> Bids { get; } // Highest price first
    public IReadOnlyList<Order> Asks { get; } // Lowest price first
    public DateTimeOffset? LastVenueTime { get; }    // When the venue says the last update happened
    public DateTimeOffset? LastReceivedTime { get; } // When we got the last update

    public BookView(
        BookStatus status,
        IReadOnlyList<Order> bids,
        IReadOnlyList<Order> asks,
        DateTimeOffset? lastVenueTime,
        DateTimeOffset? lastReceivedTime)
    {
        Status = status;
        Bids = bids;
        Asks = asks;
        LastVenueTime = lastVenueTime;
        LastReceivedTime = lastReceivedTime;
    }

    public Order? BestBid => Bids.Count > 0 ? Bids[0] : null;
    public Order? BestAsk => Asks.Count > 0 ? Asks[0] : null;
}
