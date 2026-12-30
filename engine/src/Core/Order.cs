namespace Core;

public class Order
{
    public Order(decimal price, decimal shares)
    {
        this.SharePrice = price;
        this.ShareQuantity = shares;
    }
    public decimal SharePrice { get; }
    public decimal ShareQuantity { get; }
}
