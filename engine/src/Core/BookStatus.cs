namespace Core;

public enum BookStatus
{
    AwaitingSnapshot, // Registered, no data yet
    Live,             // The only status that is safe to trade on
    NotTrading,       // Venue says the market is halted, suspended, expired, etc.
    Stale             // Feed dropped or lost a message, waiting for a new snapshot
}
