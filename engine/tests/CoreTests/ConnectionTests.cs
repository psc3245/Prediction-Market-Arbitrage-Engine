using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Text;
using Orderbook;

namespace CoreTests;

public class ConnectionTests
{
    private TcpClient _clientTcp = null!;
    private TcpClient _serverTcp = null!;
    private WebSocket _client = null!;
    private WebSocket _server = null!;

    [SetUp]
    public async Task Setup()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        _clientTcp = new TcpClient();
        var accept = listener.AcceptTcpClientAsync();
        await _clientTcp.ConnectAsync((IPEndPoint)listener.LocalEndpoint);
        _serverTcp = await accept;
        listener.Stop();

        _client = WebSocket.CreateFromStream(_clientTcp.GetStream(), new WebSocketCreationOptions { IsServer = false });
        _server = WebSocket.CreateFromStream(_serverTcp.GetStream(), new WebSocketCreationOptions { IsServer = true });
    }

    [TearDown]
    public void TearDown()
    {
        _client.Dispose();
        _server.Dispose();
        _clientTcp.Dispose();
        _serverTcp.Dispose();
    }

    private Task Send(string text, bool end = true) =>
        _server.SendAsync(Encoding.UTF8.GetBytes(text), WebSocketMessageType.Text, end, CancellationToken.None);

    [Test]
    public async Task CancellingCompletesTheCloseHandshake()
    {
        using var cts = new CancellationTokenSource();
        var pump = new WebSocketPump(_client, _ => { }).RunAsync(cts.Token);
        cts.Cancel();

        var received = await _server.ReceiveAsync(new byte[16], CancellationToken.None);
        Assert.That(received.MessageType, Is.EqualTo(WebSocketMessageType.Close));
        await _server.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "", CancellationToken.None);

        Assert.CatchAsync<OperationCanceledException>(() => pump);
        Assert.That(_client.State, Is.EqualTo(WebSocketState.Closed)); // not Aborted
    }

    [Test]
    public void CancellingStillFinishesWhenTheServerNeverAnswers()
    {
        using var cts = new CancellationTokenSource();
        var pump = new WebSocketPump(_client, _ => { }).RunAsync(cts.Token);
        cts.Cancel();
        Assert.CatchAsync<OperationCanceledException>(() => pump.WaitAsync(TimeSpan.FromSeconds(5)));
    }

    [Test]
    public async Task FragmentsAreJoinedAndServerCloseThrows()
    {
        var messages = new List<string>();
        var pump = new WebSocketPump(_client, messages.Add).RunAsync(CancellationToken.None);

        await Send("hel", end: false);
        await Send("lo");
        await _server.CloseOutputAsync(WebSocketCloseStatus.PolicyViolation, "too slow", CancellationToken.None);

        var error = Assert.ThrowsAsync<WebSocketException>(() => pump);
        Assert.That(error!.Message, Does.Contain("too slow"));
        Assert.That(messages, Is.EqualTo(new[] { "hello" }));
    }

    [Test]
    public async Task HandlerErrorEndsThePump()
    {
        var pump = new WebSocketPump(_client, _ => throw new FormatException("bad")).RunAsync(CancellationToken.None);
        await Send("x");
        Assert.ThrowsAsync<FormatException>(() => pump);
    }

    [Test]
    public async Task RunnerMarksDownAndReconnectsAfterAnyFailureThenStopsOnCancel()
    {
        using var cts = new CancellationTokenSource();
        var events = new List<string>();
        var attempts = 0;

        var runner = new FeedRunner("Test", token =>
        {
            events.Add("connect");
            switch (++attempts)
            {
                case 1: throw new WebSocketException("dropped");
                case 2: throw new OperationCanceledException("connect timeout");
                case 3: return Task.CompletedTask;
                default:
                    cts.Cancel();
                    token.ThrowIfCancellationRequested();
                    return Task.CompletedTask;
            }
        }, () => events.Add("down"), TimeSpan.FromMilliseconds(1));

        await runner.RunAsync(cts.Token);

        Assert.That(events, Is.EqualTo(Enumerable.Repeat(new[] { "connect", "down" }, 4).SelectMany(x => x)));
    }

    private WebSocket ClientWithShortPings()
    {
        return WebSocket.CreateFromStream(_clientTcp.GetStream(), new WebSocketCreationOptions
        {
            IsServer = false,
            KeepAliveInterval = TimeSpan.FromMilliseconds(200),
            KeepAliveTimeout = TimeSpan.FromMilliseconds(200)
        });
    }

    [Test]
    public void ServerThatStopsAnsweringPingsEndsThePump()
    {
        // The server never reads, so it never answers, but the connection stays open
        using var client = ClientWithShortPings();
        var pump = new WebSocketPump(client, _ => { }).RunAsync(CancellationToken.None);

        var error = Assert.CatchAsync(() => pump.WaitAsync(TimeSpan.FromSeconds(5)));
        Assert.That(error, Is.Not.InstanceOf<TimeoutException>());
    }

    [Test]
    public async Task QuietServerThatAnswersPingsStaysConnected()
    {
        using var client = ClientWithShortPings();
        using var cts = new CancellationTokenSource();
        var serverReceive = _server.ReceiveAsync(new byte[16], CancellationToken.None); // Reading is what answers pings
        var pump = new WebSocketPump(client, _ => { }).RunAsync(cts.Token);

        await Task.Delay(1500);
        Assert.That(pump.IsCompleted, Is.False);

        cts.Cancel();
        await serverReceive;
        await _server.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "", CancellationToken.None);
        Assert.CatchAsync<OperationCanceledException>(() => pump);
    }
}
