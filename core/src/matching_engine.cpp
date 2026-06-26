#include "matching_engine.h"
 
#include <stdexcept>
 
namespace core {
 
// ---------------------------------------------------------------------------
// Helper: can these two orders trade at all?
//
// A buy and a sell are "crossable" when the buyer is willing to pay at least
// as much as the seller is asking. For a MARKET order the price condition is
// unconditional -- it matches at whatever price is available.
// ---------------------------------------------------------------------------
static bool isCrossable(const Order& incoming, const Order& resting) {
    if (incoming.side == Side::BUY) {
        // Incoming buy crosses a resting sell when the buyer's limit price is
        // >= the seller's ask price. A MARKET buy crosses any resting sell.
        return (incoming.type == OrderType::MARKET) ||
               (incoming.price >= resting.price);
    } else {
        // Incoming sell crosses a resting buy when the seller's limit price is
        // <= the buyer's bid price.
        return (incoming.type == OrderType::MARKET) ||
               (incoming.price <= resting.price);
    }
}
 
// ---------------------------------------------------------------------------
// Core match loop
//
// Walk through the best price levels on the opposite side of the book,
// generating trades until either:
//   (a) the incoming order is fully filled, or
//   (b) there are no more crossable resting orders.
//
// This is the place partial fills live. "Partial fill" just means the
// incoming order is bigger than the first (or first few) resting order(s)
// it encounters -- it keeps consuming resting orders until it runs out of
// quantity or there is nothing left to match against.
// ---------------------------------------------------------------------------
std::vector<Trade> MatchingEngine::match(OrderBook& book,
                                         Order incomingOrder,
                                         Timestamp tradeTimestamp) {
    std::vector<Trade> trades;
 
    // Decide which side of the book we are looking at. A buy sweeps the asks;
    // a sell sweeps the bids.
    const Side oppositeSide =
        (incomingOrder.side == Side::BUY) ? Side::SELL : Side::BUY;
 
    // Keep trying to fill as long as quantity remains on the incoming order.
    while (incomingOrder.quantity > 0) {
        // Peek at the best resting price on the opposite side. std::optional
        // returns nullopt when the book on that side is empty.
        std::optional<Price> bestOpp = (oppositeSide == Side::SELL)
                                           ? book.getBestAsk()
                                           : book.getBestBid();
 
        if (!bestOpp.has_value()) {
            break; // opposite side is empty -- no match possible
        }
 
        // Construct a temporary resting order representative just to call
        // isCrossable. We only need the price and side from the resting side.
        // (Real exchange code would pass the actual resting order reference,
        // but getBestBid/Ask only returns a price right now. This is fine --
        // the quantity check below is what actually drives the logic.)
        Order restingProxy(0, *bestOpp, 1, oppositeSide, OrderType::LIMIT, 0);
 
        if (!isCrossable(incomingOrder, restingProxy)) {
            break; // best available price is not acceptable -- stop
        }
 
        // The incoming order CAN match at this price level. Now consume
        // resting orders one by one in FIFO order (the OrderBook deque
        // preserves arrival time within a price level).
        //
        // We can't iterate the book's internal deque directly from here --
        // the clean way is to peek at the front resting order, compute the
        // fill, then either cancel (full fill) or reduce (partial fill) it.
        //
        // To keep OrderBook's internals private we use a two-step protocol:
        //   1. cancelOrder removes the resting order from the book entirely.
        //   2. If only partially filled, we re-add it with reduced quantity.
        // This is slightly less efficient than editing in place but keeps the
        // public interface minimal and the logic auditable.
        //
        // A more production-grade design would expose an "edit quantity" method
        // or give the engine direct access to the deque via a friend class.
        // That is a fine next step once tests are passing.
 
        // --- We need to actually get the front order at the best price level.
        //     The current OrderBook API does not expose that directly.
        //     Work-around: add a peekFront helper in OrderBook, OR (simpler for
        //     now) loop using the information we have.
        //
        //     The matching engine calls book.cancelOrder(id), but it doesn't
        //     know the id of the front order. Solution: expose a small helper
        //     on OrderBook: peekFront(Side, Price) -> optional<Order>.
        //     That is the one additional method needed, added below.
        //     For now we call the extended API declared in orderbook.h.
 
        std::optional<Order> frontOrder = book.peekFront(oppositeSide, *bestOpp);
        if (!frontOrder.has_value()) {
            // Price level appeared non-empty but peeking returned nothing.
            // Should never happen, but guard defensively.
            break;
        }
 
        Order resting = *frontOrder;
 
        // Trade quantity is the smaller of what's available on each side.
        Quantity fillQty = std::min(incomingOrder.quantity, resting.quantity);
 
        // Trade price is always the RESTING order's price -- this is exchange
        // convention. The incoming order says "I am willing to pay up to X";
        // it does not set the actual execution price.
        Trade trade;
        trade.price     = resting.price;
        trade.quantity  = fillQty;
        trade.timestamp = tradeTimestamp;
        trade.buyOrderId  = (incomingOrder.side == Side::BUY)
                                ? incomingOrder.id
                                : resting.id;
        trade.sellOrderId = (incomingOrder.side == Side::SELL)
                                ? incomingOrder.id
                                : resting.id;
        ++nextTradeId_; // increment, not used in struct yet but useful for logs
 
        trades.push_back(trade);
 
        // Reduce quantities on both sides.
        incomingOrder.quantity -= fillQty;
        resting.quantity       -= fillQty;
 
        // Remove the resting order from the book unconditionally first.
        book.cancelOrder(resting.id);
 
        if (resting.quantity > 0) {
            // PARTIAL FILL on the resting side: put it back with reduced qty.
            // Crucially, we also update its status so any downstream consumer
            // (portfolio tracker, risk manager) knows this order still exists.
            resting.status = OrderStatus::PARTIALLY_FILLED;
            book.addOrder(resting);
            // Note: re-adding resets its position in the FIFO queue.
            // A production engine would edit in place to preserve time priority.
            // Document this limitation in benchmarks.md.
        } else {
            resting.status = OrderStatus::FILLED;
            // Already removed -- nothing more to do.
        }
 
        // Update incoming order status.
        incomingOrder.status = (incomingOrder.quantity == 0)
                                   ? OrderStatus::FILLED
                                   : OrderStatus::PARTIALLY_FILLED;
    }
 
    // If the incoming order still has unfilled quantity and is a LIMIT order,
    // it becomes a resting order itself -- waiting for a future match.
    // MARKET orders with leftover quantity are simply dropped (they wanted
    // immediate execution or nothing).
    if (incomingOrder.quantity > 0 &&
        incomingOrder.type == OrderType::LIMIT) {
        incomingOrder.status = (trades.empty())
                                   ? OrderStatus::NEW
                                   : OrderStatus::PARTIALLY_FILLED;
        book.addOrder(incomingOrder);
    }
 
    return trades;
}
 
} 