#ifndef ALGOTRADING_CORE_MATCHING_ENGINE_H
#define ALGOTRADING_CORE_MATCHING_ENGINE_H
 
#include "order.h"
#include "orderbook.h"
#include "types.h"
 
#include <vector>
 
namespace core {
 
// Decides when two resting/incoming orders should become a trade, and
// at what price and quantity. Reads from and writes to an OrderBook --
// it does NOT own the book. One engine can operate on many books (one
// per instrument) which is the structure real exchange matching engines
// use.
//
// Matching rule implemented here: PRICE-TIME PRIORITY (also called FIFO
// matching). Two rules in order:
//   1. Price -- a buy at a higher price matches before a buy at a lower
//      price. A sell at a lower price matches before a sell at a higher
//      price.
//   2. Time  -- within the same price level, the order that arrived first
//      matches first. This is the FIFO in the deque inside the OrderBook.
class MatchingEngine {
public:
    // Attempts to match `incomingOrder` against resting orders in `book`.
    // Returns every Trade that results (could be multiple if the incoming
    // order sweeps through several price levels or partially fills several
    // resting orders). After this call:
    //   - All matched resting orders are either fully removed from the book
    //     (if completely filled) or updated in place with reduced quantity.
    //   - If the incoming order has unfilled quantity remaining AND it is a
    //     LIMIT order, it is added to the book as a new resting order.
    //   - MARKET orders with unfilled quantity after exhausting the book are
    //     simply dropped (not added to the book).
    std::vector<Trade> match(OrderBook& book,
                             Order incomingOrder,
                             Timestamp tradeTimestamp);
 
private:
    // Generates a unique trade id for each execution. In a real system this
    // would come from a central sequence generator; here a simple counter
    // is sufficient and reproducible for backtesting.
    long nextTradeId_ = 0;
};
 
} 
 
#endif 
 