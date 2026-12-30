using Core;

namespace CLI;

public class BookPrinter
{
    private List<Core.Orderbook> _orderbooks;
    private TimeSpan _interval;

    public BookPrinter(List<Core.Orderbook> orderbooks, TimeSpan interval)
    {
        this._orderbooks = orderbooks;
        this._interval = interval;
    }

    public async Task RunAsync(CancellationToken ct)
    {
        try
        {
            while (true)
            {
                await Task.Delay(_interval, ct);

                Console.WriteLine($"=== {DateTime.Now:HH:mm:ss} ===");
                foreach (var orderbook in _orderbooks)
                {
                    PrintTopOfBook(orderbook);
                }
            }
        }
        catch (OperationCanceledException) { }
    }

    private void PrintTopOfBook(Core.Orderbook orderbook)
    {
        BookView view = orderbook.GetView();

        string bid = view.BestBid is null ? "none" : $"{view.BestBid.ShareQuantity} @ ${view.BestBid.SharePrice:0.0000}";
        string ask = view.BestAsk is null ? "none" : $"{view.BestAsk.ShareQuantity} @ ${view.BestAsk.SharePrice:0.0000}";
        string age = view.LastReceivedTime is null
            ? "never"
            : $"{(DateTimeOffset.UtcNow - view.LastReceivedTime.Value).TotalSeconds:0}s ago";

        Console.WriteLine($"{orderbook.Platform} {orderbook.Ticker} [{view.Status}] bid {bid}, ask {ask}, updated {age}");
    }
}
