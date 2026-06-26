#ifndef ALGOTRADING_CORE_TYPES_H
#define ALGOTRADING_CORE_TYPES_H

#include <cstdint>

namespace core {
    // Which side of the book an sits on.
    enum class Side {
        BUY, 
        SELL
    };

    // Order types supported. Market orders match immediately at the best
    // available prise(s); LIMIT orders restart in the book if unmatched.
    enum class OrderType {
        LIMIT,
        MARKET
    };

    // Lifecycle state of an order as it moves through the matching engine.
    enum class OrderStatus {
        NEW, // just arrived, not yet processed
        PARTIALLY_FILLED, // some quantity matched, remainder still resting
        FILLED, // fully matched, no remaining quantity
        CANCELLED, // removed from the book before being filled. 
    };

    // Type aliases give the rest of the codebase a single place to change
    // underlying representations later (e.g. fixed-point price, nanosecond
    // timestamps) without touching every struct/function signature.
    using OrderId = std::int64_t;
    using Timestamp = std::int64_t; // nanoseconds since epoch (or sim tick)
    using Price = double; // swap for a fixed-point type if needed
    using Quantity = std::int64_t;
}

#endif