using System.Diagnostics;

namespace Orderbook;

// Keeps one platform's feed alive by reconnecting until the token is cancelled
public class FeedRunner
{
    private static readonly TimeSpan MaxDelay = TimeSpan.FromSeconds(30);

    private string _name;
    private Func<CancellationToken, Task> _runConnection;
    private Action _onDown;
    private TimeSpan _firstDelay;

    public FeedRunner(string name, Func<CancellationToken, Task> runConnection, Action onDown, TimeSpan firstDelay)
    {
        this._name = name;
        this._runConnection = runConnection;
        this._onDown = onDown;
        this._firstDelay = firstDelay;
    }

    public async Task RunAsync(CancellationToken ct)
    {
        TimeSpan delay = _firstDelay;

        while (!ct.IsCancellationRequested)
        {
            Stopwatch uptime = Stopwatch.StartNew();
            string reason = "connection ended";

            try
            {
                await _runConnection(ct);
            }
            catch (Exception e)
            {
                // Catches everything on purpose: whatever broke, the books can't be trusted until we reconnect
                reason = $"{e.GetType().Name}: {e.Message}";
            }

            _onDown();

            if (ct.IsCancellationRequested) break;

            // If the connection was up for a while, go back to retrying quickly
            if (uptime.Elapsed > MaxDelay)
            {
                delay = _firstDelay;
            }

            Console.WriteLine($"{_name} feed down ({reason}). Reconnecting in {delay.TotalSeconds}s.");

            try
            {
                await Task.Delay(delay, ct);
            }
            catch (OperationCanceledException)
            {
                break;
            }

            delay = delay * 2;
            if (delay > MaxDelay)
            {
                delay = MaxDelay;
            }
        }

        Console.WriteLine($"{_name} feed stopped.");
    }
}
