// See https://aka.ms/new-console-template for more information

using System.Reflection.Metadata.Ecma335;
using Core.Entities;
using Microsoft.Extensions.Configuration;
using Orderbook.Kalshi;
using Orderbook.Polymarket;


var flag = true;

// while (flag)
// {
//     KalshiClient client = new KalshiClient();
//
//    var markets = await client.GetAllMarketsAsync();
//    
//    List<KalshiOrderbook> books = new List<KalshiOrderbook>();
//
//    foreach (var market in markets)
//    {
//        books.Add(new KalshiOrderbook(market));
//    }
//
//    foreach (var book in books)
//    {
//        var success = await book.RefreshOrderAsync();
//        if (!success)
//        {
//            Console.WriteLine("Failure refreshing book " + book.Ticker);
//            flag = false;
//        }
//    }
//
//    var x = 10;
// }

// while (flag)
// {
//     PolymarketClient client = new PolymarketClient();
//
//     var slugs = await client.GetAllMarketsAsync();
//    
//     List<PolymarketOrderbook> books = new List<PolymarketOrderbook>();
//
//     foreach (var slug in slugs)
//     {
//         books.Add(new PolymarketOrderbook(slug));
//     }
//
//     foreach (var book in books)
//     {
//         var success = await book.RefreshOrderAsync();
//         if (!success)
//         {
//             Console.WriteLine("Failure refreshing book " + book.Ticker);
//             flag = false;
//         }
//     }
//
//     var x = 10;
// }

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