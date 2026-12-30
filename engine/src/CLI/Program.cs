using Microsoft.Extensions.Configuration;
using Orderbook.Kalshi;
using Orderbook.Polymarket;
using System.Threading.Tasks;

var config = new ConfigurationBuilder()
    .AddUserSecrets<Program>()
    .Build();

KalshiBookUpdateSink kalshiSink = new KalshiBookUpdateSink();

KalshiClient kalshi = new KalshiClient(config["Kalshi:ApiKeyId"], config["Kalshi:ApiPrivateKey"], kalshiSink);

List<string> kalshiTickers = await kalshi.GetAllMarketsAsync();

CancellationToken kalshiCt = new CancellationToken();


PolymarketBookUpdateSink pmSink = new PolymarketBookUpdateSink();

PolymarketClient polymarket = new PolymarketClient(config["Polymarket:ApiKeyId"], config["Polymarket:ApiPrivateKey"], pmSink);

List<string> pmTickers = await polymarket.GetAllMarketsAsync();

CancellationToken pmCt = new CancellationToken();

Task pmAwait = polymarket.ConnectAndUpdateOrderbook(pmTickers, pmCt);
Task kalshiAwait = kalshi.ConnectAndUpdateOrderbook(kalshiTickers, kalshiCt);

await Task.WhenAll(kalshiAwait, pmAwait);