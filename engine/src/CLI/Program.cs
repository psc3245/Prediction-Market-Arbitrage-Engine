// See https://aka.ms/new-console-template for more information
using Core.Entities;
using Orderbook.Kalshi;


var flag = true;

while (flag)
{
    KalshiClient client = new KalshiClient();

   var markets = await client.GetAllMarketsAsync();
   
   List<KalshiOrderbook> books = new List<KalshiOrderbook>();

   foreach (var market in markets)
   {
       books.Add(new KalshiOrderbook(market));
   }

   foreach (var book in books)
   {
       var success = await book.RefreshOrderAsync();
       if (!success)
       {
           Console.WriteLine("Failure refreshing book " + book.Ticker);
           flag = false;
       }
   }

   var x = 10;
}