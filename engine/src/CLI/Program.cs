using Microsoft.Extensions.Configuration;
using Orderbook.Kalshi;

var config = new ConfigurationBuilder()
    .AddUserSecrets<Program>()
    .Build();

KalshiBookUpdateSink sink = new KalshiBookUpdateSink();

KalshiClient kalshi = new KalshiClient(config["Kalshi:ApiKeyId"], config["Kalshi:ApiPrivateKey"], sink);

List<string> tickers = await kalshi.GetAllMarketsAsync();

CancellationToken ct = new CancellationToken();

await kalshi.ConnectAndUpdateOrderbook(tickers, ct);

while (true) {
    continue;
}