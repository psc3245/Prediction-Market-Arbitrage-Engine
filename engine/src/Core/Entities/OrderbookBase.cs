namespace Core.Entities;

public class OrderbookBase
{
    public Guid Id { get; set; }
    public string Ticker { get; set; }
    public Market Market { get; set; }
    private PriorityQueue<Order, decimal> _yesOrders;
    private PriorityQueue<Order, decimal> _noOrders;
    
}