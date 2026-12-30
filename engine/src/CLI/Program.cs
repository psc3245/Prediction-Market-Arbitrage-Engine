using CLI;
using Core;
using Microsoft.Extensions.Configuration;
using Orderbook;
using Orderbook.Kalshi;
using Orderbook.Polymarket;

var config = new ConfigurationBuilder()
    .SetBasePath(AppContext.BaseDirectory)
    .AddJsonFile("markets.json")
    .AddUserSecrets<Program>()
    .Build();

BookUpdateSink sink = new BookUpdateSink();

IMarketClient kalshi = new KalshiClient(config["Kalshi:ApiKeyId"], config["Kalshi:ApiPrivateKey"], sink);
IMarketClient polymarket = new PolymarketClient(config["Polymarket:ApiKeyId"], config["Polymarket:ApiPrivateKey"], sink);

// Each entry in markets.json is the same bet on both platforms
List<string> kalshiTickers = new List<string>();
List<string> pmTickers = new List<string>();
List<Core.Orderbook> orderbooks = new List<Core.Orderbook>();

foreach (var market in config.GetSection("Markets").GetChildren())
{
    string kalshiTicker = market["Kalshi"] ?? throw new Exception($"{market.Path} in markets.json has no Kalshi ticker");
    string pmTicker = market["Polymarket"] ?? throw new Exception($"{market.Path} in markets.json has no Polymarket ticker");

    kalshiTickers.Add(kalshiTicker);
    pmTickers.Add(pmTicker);
    orderbooks.Add(new Core.Orderbook(Platform.KALSHI, kalshiTicker));
    orderbooks.Add(new Core.Orderbook(Platform.POLYMARKET, pmTicker));
}

if (orderbooks.Count == 0) throw new Exception("markets.json has no markets");

foreach (var orderbook in orderbooks)
{
    sink.RegisterBook(orderbook);
}

// First Ctrl+C shuts down cleanly, a second one kills the process
CancellationTokenSource shutdown = new CancellationTokenSource();
Console.CancelKeyPress += (_, e) =>
{
    if (shutdown.IsCancellationRequested) return;
    e.Cancel = true;
    shutdown.Cancel();
};

BookPrinter printer = new BookPrinter(orderbooks, TimeSpan.FromSeconds(5));

Task kalshiAwait = kalshi.ConnectAndUpdateOrderbook(kalshiTickers, shutdown.Token);
Task pmAwait = polymarket.ConnectAndUpdateOrderbook(pmTickers, shutdown.Token);
Task printAwait = printer.RunAsync(shutdown.Token);

// These all run until shutdown, so if one ends early something is broken. Stop the rest and show the error.
await Task.WhenAny(kalshiAwait, pmAwait, printAwait);
shutdown.Cancel();
await Task.WhenAll(kalshiAwait, pmAwait, printAwait);
