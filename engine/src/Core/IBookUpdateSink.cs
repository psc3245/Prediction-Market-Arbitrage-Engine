namespace Core;

public interface IBookUpdateSink
{
    public void RegisterBook(Orderbook orderbook);

    public void ProcessSnapshot(OrderbookSnapshot snapshot);
    
    public void ProcessDelta(OrderbookDelta delta);
    
    public void MarkAllStale(Platform platform);
}
