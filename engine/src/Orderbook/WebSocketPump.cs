using System.Net.WebSockets;
using System.Text;

namespace Orderbook;

// Reads messages off a connected socket until it closes, a message is bad, or the token is cancelled
public class WebSocketPump
{
    // Ping the server when it goes quiet, and drop the connection if it doesn't answer in time.
    // Without this, a connection that dies without closing looks the same as a quiet market.
    public static readonly TimeSpan PingInterval = TimeSpan.FromSeconds(10);
    public static readonly TimeSpan PingTimeout = TimeSpan.FromSeconds(10);

    private static readonly TimeSpan CloseTimeout = TimeSpan.FromSeconds(2);

    private WebSocket _ws;
    private Action<string> _onMessage;

    public WebSocketPump(WebSocket ws, Action<string> onMessage)
    {
        this._ws = ws;
        this._onMessage = onMessage;
    }

    public async Task RunAsync(CancellationToken ct)
    {
        // Cancelling a pending ReceiveAsync aborts the socket, so it can't be closed cleanly afterwards.
        // The receive loop gets its own token, which is only cancelled if the close takes too long.
        using var abortCts = new CancellationTokenSource();

        // 1. Listen until the socket closes or we are asked to stop
        Task receiveTask = ReceiveLoopAsync(abortCts.Token);
        Task stopTask = Task.Delay(Timeout.Infinite, ct);
        Task finished = await Task.WhenAny(receiveTask, stopTask);

        if (finished == receiveTask)
        {
            await receiveTask;
            await AnswerServerCloseAsync();
            throw new WebSocketException($"Server closed the connection ({_ws.CloseStatus}: {_ws.CloseStatusDescription})");
        }

        // 2. Send our close, then keep reading until the server's close arrives
        abortCts.CancelAfter(CloseTimeout);
        try
        {
            await _ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "Client closing", abortCts.Token);
            await receiveTask;
        }
        catch (Exception e)
        {
            Console.WriteLine($"WebSocket did not close cleanly: {e.Message}");
        }

        ct.ThrowIfCancellationRequested();
    }

    private async Task ReceiveLoopAsync(CancellationToken token)
    {
        var buffer = new byte[4096];

        while (true)
        {
            using var ms = new MemoryStream();
            ValueWebSocketReceiveResult result;

            // Read all frames until the full JSON message has arrived
            do
            {
                result = await _ws.ReceiveAsync(buffer.AsMemory(), token);

                if (result.MessageType == WebSocketMessageType.Close) return;

                ms.Write(buffer, 0, result.Count);
            } while (!result.EndOfMessage);

            if (result.MessageType != WebSocketMessageType.Text) continue;

            string message = Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length);
            _onMessage(message);
        }
    }

    private async Task AnswerServerCloseAsync()
    {
        using var closeCts = new CancellationTokenSource(CloseTimeout);

        try
        {
            await _ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "Client closing", closeCts.Token);
        }
        catch (WebSocketException) { }
        catch (OperationCanceledException) { }
    }
}
