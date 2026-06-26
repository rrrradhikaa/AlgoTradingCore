#ifndef ALGOTRADING_CORE_ORDERBOOK_H
#define ALGOTRADING_CORE_ORDERBOOK_H

#include "order.h"
#include "types.h"

#include <deque>
#include <map>
#include <optional>
#include <unordered_map>

namespace core{
    // Holds resting orders on both sides of the market, sorted by price-time
    // priority. This class only stores and retrieves order -- it does NOT
    // decide when two orders should trade. That logic lives in MatchingEngine
    // , which reads from and writes to an OrderBook.
    class OrderBook{
        public:
        // Inserts a new order into the correct side/price level.
        void addOrder(const Order& order);

        // Removes a resting order by id. Returns true if it was found and
        // removed, false if no such order exists (e.g. already filled/cancelled).
        bool cancelOrder(OrderId id);

        // Best price currently resting on each side. std::optional signals
        // "this side of the book is empty" instead of returning a magic number
        // like 0.0 or -1.0, which could be mistaken for a real price
        std::optional<Price> getBestBid() const;
        std::optional<Price> getBestAsk() const;

        // Total resting quantity at a given price level (0 if none resting
        // there). Mainly useful for unit tests asserting book state.
        Quantity quantityAtPrice(Side side, Price price) const;

        // Number of distinct orders resting in the book, both sides combined.
        std::size_t size() const;

        // Returns (but does NOT remove) the front resting order at a given price
        // level and side -- the one that would match first under FIFO priority.
        // Returns std::nullopt if the level is empty or doesn't exist.
        // Used by MatchingEngine to know the resting order's id and quantity
        // without breaking OrderBook's encapsulation of its internal deques.
        std::optional<Order> peekFront(Side side, Price price) const;

        private:
        // Bids sorted highest price first, so the best bid is always
        // bids_.begin(). std::greater<Price> flips std::map's default
        // ascending order.
        std::map<Price, std::deque<Order>, std::greater<Price>> bids_;

        // Asks sorted lowest price first (std::map's default), so the best
        // ask is always asks_.begin().
        std::map<Price, std::deque<Order>> asks_;

        // Within a single price level, orders are stored in a deque in arrival
        // order (FIFO) -- this is what "price-time priority" means in practice:
        // best price wins first, ties broken by who arrived first.

        // Lets cancelOrder jump straight to an order's price level in
        // O(log n) instead of scanning every price level on both sides
        // lokking for the id.
        struct OrderLocation {
            Side side;
            Price price;
        };
        std::unordered_map<OrderId, OrderLocation> locations_;
    };

}

#endif