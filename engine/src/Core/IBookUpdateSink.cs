namespace Core;

public interface IBookUpdateSink
{
    public void RegisterBook(string ticker);
    
    public void RegisterBook(Orderbook orderbook);

    public void ProcessSnapshot(OrderbookSnapshot BookSnapshot);
    
    public void ProcessDelta(OrderbookDelta BookDelta);
}