using Core.Entities;
using Core.Responses;
using Microsoft.VisualBasic.CompilerServices;
using Orderbook.Kalshi.WebSockets;

namespace Orderbook.Kalshi;

public class KalshiOrderbook 
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }
    public Market Market { get; set; }
    public SortedDictionary<decimal, Order> _yesOrders = new ();
    public SortedDictionary<decimal, Order> _noOrders = new ();
    

    public KalshiOrderbook(string ticker)
    {
        this.Ticker = ticker;
        this.Id = new Guid();
    }

    public void ProcessBookSnapshot(KalshiOrderbookSnapshotMsg snapshot)
    {
        if (snapshot.YesDollars?.Count > 0)
        {
            _yesOrders.Clear();
            foreach (var orderList in snapshot.YesDollars)
            {
                try
                {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _yesOrders.Add(price, new Order(price, shares));
                }
                catch (Exception e)
                {
                    Console.WriteLine("\nException Caught!");
                    Console.WriteLine("Message :{0} ", e.Message);
                }
            }
        }
        else
        {
            Console.WriteLine("No Yes Dollars Book");
        }
        
        if (snapshot.NoDollars?.Count > 0) { 
            _noOrders.Clear();
            foreach (var orderList in snapshot.NoDollars)
            {
                try
                {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _noOrders.Add(price, new Order(price, shares));
                }
                catch (Exception e)
                {
                    Console.WriteLine("\nException Caught!");
                    Console.WriteLine("Message :{0} ", e.Message);
                }
                
            }
        }
        else
        {
            Console.WriteLine("No No Dollars Book");
        }
    }

    public void ProcessBookDelta(KalshiOrderbookDeltaMsg delta)
    {
        var price = decimal.TryParse(delta.Price, out var p);
        var fpDelta = decimal.TryParse(delta.FpDelta, out var fp);
        if (!price || !fpDelta)
        {
            throw new Exception("Price and FpDelta are both null");
        }
        switch (delta.Side)
        {
            case "yes":
                _yesOrders.TryGetValue(p, out var yes);
                if (yes is null) _yesOrders.Add(p, new Order(p, fp));
                else _yesOrders[p].ShareQuantity += fp;
                break;
            case "no":
                _noOrders.TryGetValue(p, out var no);
                if (no is null) _noOrders.Add(p, new Order(p, fp));
                else _noOrders[p].ShareQuantity += fp;
                break;
        }
        Console.WriteLine("Updated orderbook {0} for price {1}", delta.Ticker, delta.Price);
    }

    // public void SetBooks(GenericBookResponse book)
    // {
    //     var cast = (KalshiBookResponse)book;
    //     var unwrapped = cast.KalshiOrderList;
    //     if (unwrapped.YesDollars.Count > 0)
    //     {
    //         _yesOrders.Clear();
    //         foreach (var orderList in unwrapped.YesDollars)
    //         {
    //             try
    //             {
    //                 decimal.TryParse(orderList[0], out var price);
    //                 decimal.TryParse(orderList[1], out var shares);
    //                 _yesOrders.Add(new Order(price, shares), price);
    //             }
    //             catch (Exception e)
    //             {
    //                 Console.WriteLine("\nException Caught!");
    //                 Console.WriteLine("Message :{0} ", e.Message);
    //             }
    //         }
    //     }
    //     else
    //     {
    //         Console.WriteLine("No Yes Dollars Book");
    //     }
    //     
    //     if (unwrapped.NoDollars.Count > 0) { 
    //         _noOrders.Clear();
    //         foreach (var orderList in unwrapped.NoDollars)
    //         {
    //             try
    //             {
    //                 decimal.TryParse(orderList[0], out var price);
    //                 decimal.TryParse(orderList[1], out var shares);
    //                 _noOrders.Add(new Order(price, shares), price);
    //             }
    //             catch (Exception e)
    //             {
    //                 Console.WriteLine("\nException Caught!");
    //                 Console.WriteLine("Message :{0} ", e.Message);
    //             }
    //             
    //         }
    //     }
    //     else
    //     {
    //         Console.WriteLine("No No Dollars Book");
    //     }
    // }

    public SortedDictionary<decimal, Order> GetYesOrders()
    {
        return _yesOrders;
    } 
    
    public SortedDictionary<decimal, Order> GetNoOrders()
    {
        return _noOrders;
    } 

    public void PrintBook()
    {
        if (_yesOrders.Count == 0)
        {
            Console.WriteLine("No yes orders found for ticker " + Ticker);
            Console.WriteLine();
        }
        else
        {
            foreach (var order in _yesOrders)
            {
                Console.WriteLine("{0} shares available at {1} $", order.Value, order.Key);
            }
        }

        Console.WriteLine();
        if (_noOrders.Count == 0)
        {
            Console.WriteLine("No yes orders found for ticker " + Ticker);
            Console.WriteLine();
        }
        else
        {
            foreach (var order in _noOrders)
            {
                Console.WriteLine("{0} shares available at {1} $", order.Value, order.Key);
            }
        }
    }
}