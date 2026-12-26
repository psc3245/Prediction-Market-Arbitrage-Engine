using Core.Entities;
using Core.Responses;
using Microsoft.VisualBasic.CompilerServices;

namespace Orderbook.Kalshi;

public class KalshiOrderbook 
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }
    public Market Market { get; set; }
    public PriorityQueue<Order, decimal> _yesOrders = new PriorityQueue<Order, decimal>();
    public PriorityQueue<Order, decimal> _noOrders = new PriorityQueue<Order, decimal>();
    

    private KalshiClient _client;

    public KalshiOrderbook(string ticker)
    {
        this.Ticker = ticker;
        this.Id = new Guid();
        this._client =  new KalshiClient();
    }

    public void SetBooks(GenericBookResponse book)
    {
        var cast = (KalshiBookResponse)book;
        var unwrapped = cast.KalshiOrderList;
        if (unwrapped.YesDollars.Count > 0 && unwrapped.NoDollars.Count > 0)
        {
            _yesOrders.Clear();
            foreach (var orderList in unwrapped.YesDollars)
            {
                try {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _yesOrders.Enqueue(new Order(price, shares), price);
                }
                catch (Exception e)
                {
                    Console.WriteLine("\nException Caught!");
                    Console.WriteLine("Message :{0} ", e.Message);
                }
            }
            _noOrders.Clear();
            foreach (var orderList in unwrapped.NoDollars)
            {
                try
                {
                    decimal.TryParse(orderList[0], out var price);
                    decimal.TryParse(orderList[1], out var shares);
                    _noOrders.Enqueue(new Order(price, shares), price);
                }
                catch (Exception e)
                {
                    Console.WriteLine("\nException Caught!");
                    Console.WriteLine("Message :{0} ", e.Message);
                }
                
            }
        }
    }

    public PriorityQueue<Order, decimal> GetYesOrders()
    {
        return _yesOrders;
    } 
    
    public PriorityQueue<Order, decimal> GetNoOrders()
    {
        return _noOrders;
    } 

    public async Task<bool> RefreshOrderAsync()
    {
        try
        {
            var orders = await _client.GetOrdersByTickerAsync(Ticker);
            if (orders == null)
            {
                throw new Exception("No orders found for ticker " + Ticker);
            }
            SetBooks(orders);
            return true;
        }
        catch (Exception e)
        {
            Console.WriteLine("Error: " + e);
        }

        return false;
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
            foreach (var (order, priority) in _yesOrders.UnorderedItems)
            {
                Console.WriteLine("{0} shares available at {1} $", order.ShareQuantity, order.SharePrice);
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
            foreach (var (order, priority) in _noOrders.UnorderedItems)
            {
                Console.WriteLine("{0} shares available at {1} $", order.ShareQuantity, order.SharePrice);
            }
        }
    }
}