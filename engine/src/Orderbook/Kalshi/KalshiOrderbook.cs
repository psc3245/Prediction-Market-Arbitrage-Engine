using Core.Entities;
using Core.Responses;
using Microsoft.VisualBasic.CompilerServices;

namespace Orderbook.Kalshi;

public class KalshiOrderbook 
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }
    public Market Market { get; set; }
    public SortedDictionary<Order, decimal> _yesOrders = new SortedDictionary<Order, decimal>();
    public SortedDictionary<Order, decimal> _noOrders = new SortedDictionary<Order, decimal>(Comparer<Order>.Create((x, y) => y.CompareTo(x)));
    

    public KalshiOrderbook(string ticker)
    {
        this.Ticker = ticker;
        this.Id = new Guid();
    }

    public void SetBooks(GenericBookResponse book)
    {
        var cast = (KalshiBookResponse)book;
        var unwrapped = cast.KalshiOrderList;
        if (unwrapped.YesDollars.Count > 0)
        {
            _yesOrders.Clear();
            foreach (var orderList in unwrapped.YesDollars)
            {
                try
                {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _yesOrders.Add(new Order(price, shares), price);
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
        
        if (unwrapped.NoDollars.Count > 0) { 
            _noOrders.Clear();
            foreach (var orderList in unwrapped.NoDollars)
            {
                try
                {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _noOrders.Add(new Order(price, shares), price);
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

    public SortedDictionary<Order, decimal> GetYesOrders()
    {
        return _yesOrders;
    } 
    
    public SortedDictionary<Order, decimal> GetNoOrders()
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