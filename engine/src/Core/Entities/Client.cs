namespace Core.Entities;

public abstract class Client
{
    public abstract Task<GenericBookResponse?> GetOrdersByTickerAsync(string ticker);
    internal abstract string ConstructOrderbookUrlFromTicker(string ticker);
}