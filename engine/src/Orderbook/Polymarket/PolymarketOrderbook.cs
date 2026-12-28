using Core.Entities;
using Core.Responses;
using Microsoft.VisualBasic.CompilerServices;

namespace Orderbook.Polymarket;

public class PolymarketOrderbook
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }
    public Market Market { get; set; }
    public SortedDictionary<Order, decimal> _yesOrders = new SortedDictionary<Order, decimal>();
    public SortedDictionary<Order, decimal> _noOrders = new SortedDictionary<Order, decimal>(Comparer<Order>.Create((x, y) => y.CompareTo(x)));
    

    private PolymarketClient _client;

    public PolymarketOrderbook(string ticker)
    {
        this.Ticker = ticker;
        this.Id = new Guid();
        this._client =  new PolymarketClient();
    }

    public void SetBooks(GenericBookResponse book)
    {
        var cast = (PolymarketBookResponse)book;
        var unwrapped = cast.MarketData;
        if (unwrapped.Bids.Count > 0)
        {
            _yesOrders.Clear();
            foreach (var pmOrder in unwrapped.Bids)
            {
                try
                {
                    decimal.TryParse(pmOrder.px.Value, out var price);
                    decimal.TryParse(pmOrder.qty, out var shares);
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
        
        if (unwrapped.Asks.Count > 0) { 
            _noOrders.Clear();
            foreach (var pmOrder in unwrapped.Asks)
            {
                try
                {
                    decimal.TryParse(pmOrder.px.Value, out var price);
                    decimal.TryParse(pmOrder.qty, out var shares);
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