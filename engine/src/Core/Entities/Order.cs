namespace Core.Entities;

public class Order : IComparable<Order>, IEquatable<Order>
{
    public Order(decimal price, decimal shares)
    {
        this.SharePrice = price;
        this.ShareQuantity = shares;
    }
    public decimal SharePrice { get; init; }
    public decimal ShareQuantity { get; set; }

    public static bool operator ==(Order p1, Order p2)
    {
        return p1?.SharePrice == p2?.SharePrice &&  p1?.ShareQuantity == p2?.ShareQuantity;
    }

    public static bool operator !=(Order p1, Order p2)
    {
        return !(p1 == p2);
    }
    
    public static bool operator <(Order a, Order b)
        => a.SharePrice.CompareTo(b.SharePrice) < 0;

    public static bool operator >(Order a, Order b)
        => a.SharePrice.CompareTo(b.SharePrice) > 0;

    public static bool operator <=(Order a, Order b)
        => a.SharePrice.CompareTo(b.SharePrice) <= 0;

    public static bool operator >=(Order a, Order b)
        => a.SharePrice.CompareTo(b.SharePrice) >= 0;
    
    public int CompareTo(Order? other)
    {
        if (other is null) return 1;
        return this.SharePrice.CompareTo(other.SharePrice);
    }

    public bool Equals(Order? other)
    {
        if (other is null) return false;
        return this == other;
    }

    public override bool Equals(object? obj)
    {
        return obj is Order other && Equals(other);
    }
    
    public override int GetHashCode()
    {
        return HashCode.Combine(SharePrice, ShareQuantity);
    }
    
}