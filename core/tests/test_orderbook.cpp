#include "orderbook.h"
 
#include <gtest/gtest.h>
 
using namespace core;
 
// ---------------------------------------------------------------------------
// Convenience factory so tests don't repeat every field every time.
// Defaults: LIMIT order, timestamp=0. Override what the test cares about.
// ---------------------------------------------------------------------------
static Order makeOrder(OrderId id,
                       Price price,
                       Quantity qty,
                       Side side,
                       OrderType type = OrderType::LIMIT,
                       Timestamp ts   = 0) {
    return Order(id, price, qty, side, type, ts);
}
 
// ===========================================================================
// Empty book invariants
// ===========================================================================
 
TEST(OrderBookTest, EmptyBookHasNoBestBidOrAsk) {
    OrderBook book;
    EXPECT_FALSE(book.getBestBid().has_value());
    EXPECT_FALSE(book.getBestAsk().has_value());
}
 
TEST(OrderBookTest, EmptyBookHasSizeZero) {
    OrderBook book;
    EXPECT_EQ(book.size(), 0u);
}
 
// ===========================================================================
// addOrder -- best bid/ask update
// ===========================================================================
 
TEST(OrderBookTest, SingleBidSetsBestBid) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    ASSERT_TRUE(book.getBestBid().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestBid(), 100.0);
    EXPECT_FALSE(book.getBestAsk().has_value()); // ask side still empty
}
 
TEST(OrderBookTest, SingleAskSetsBestAsk) {
    OrderBook book;
    book.addOrder(makeOrder(1, 105.0, 10, Side::SELL));
    ASSERT_TRUE(book.getBestAsk().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestAsk(), 105.0);
    EXPECT_FALSE(book.getBestBid().has_value());
}
 
TEST(OrderBookTest, BestBidIsHighestBuyPrice) {
    // Add three bids at different prices. Best bid must always be the highest.
    OrderBook book;
    book.addOrder(makeOrder(1, 99.0,  10, Side::BUY));
    book.addOrder(makeOrder(2, 101.0, 10, Side::BUY));
    book.addOrder(makeOrder(3, 100.0, 10, Side::BUY));
 
    ASSERT_TRUE(book.getBestBid().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestBid(), 101.0);
}
 
TEST(OrderBookTest, BestAskIsLowestSellPrice) {
    OrderBook book;
    book.addOrder(makeOrder(1, 105.0, 10, Side::SELL));
    book.addOrder(makeOrder(2, 103.0, 10, Side::SELL));
    book.addOrder(makeOrder(3, 107.0, 10, Side::SELL));
 
    ASSERT_TRUE(book.getBestAsk().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestAsk(), 103.0);
}
 
TEST(OrderBookTest, MultipleOrdersSamePriceLevelIncreasesSize) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    book.addOrder(makeOrder(2, 100.0, 20, Side::BUY));
    EXPECT_EQ(book.size(), 2u);
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 100.0), 30);
}
 
// ===========================================================================
// cancelOrder
// ===========================================================================
 
TEST(OrderBookTest, CancelExistingOrderReturnsTrueAndReducesSize) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    EXPECT_EQ(book.size(), 1u);
 
    bool removed = book.cancelOrder(1);
    EXPECT_TRUE(removed);
    EXPECT_EQ(book.size(), 0u);
}
 
TEST(OrderBookTest, CancelUnknownOrderReturnsFalse) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    EXPECT_FALSE(book.cancelOrder(999));
    EXPECT_EQ(book.size(), 1u); // original order untouched
}
 
TEST(OrderBookTest, CancelBestBidFallsBackToNextLevel) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    book.addOrder(makeOrder(2, 101.0, 10, Side::BUY)); // this is best bid
 
    book.cancelOrder(2);
 
    ASSERT_TRUE(book.getBestBid().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestBid(), 100.0); // should fall back
}
 
TEST(OrderBookTest, CancelBestAskFallsBackToNextLevel) {
    OrderBook book;
    book.addOrder(makeOrder(1, 105.0, 10, Side::SELL)); // best ask
    book.addOrder(makeOrder(2, 107.0, 10, Side::SELL));
 
    book.cancelOrder(1);
 
    ASSERT_TRUE(book.getBestAsk().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestAsk(), 107.0);
}
 
TEST(OrderBookTest, CancelAllOrdersLeavesEmptyBook) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    book.addOrder(makeOrder(2, 101.0, 10, Side::BUY));
    book.addOrder(makeOrder(3, 105.0, 10, Side::SELL));
 
    book.cancelOrder(1);
    book.cancelOrder(2);
    book.cancelOrder(3);
 
    EXPECT_EQ(book.size(), 0u);
    EXPECT_FALSE(book.getBestBid().has_value());
    EXPECT_FALSE(book.getBestAsk().has_value());
}
 
TEST(OrderBookTest, CancelOneOfTwoOrdersAtSamePriceLevelLeavesOther) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    book.addOrder(makeOrder(2, 100.0, 20, Side::BUY));
 
    book.cancelOrder(1);
 
    EXPECT_EQ(book.size(), 1u);
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 100.0), 20);
    ASSERT_TRUE(book.getBestBid().has_value());
    EXPECT_DOUBLE_EQ(*book.getBestBid(), 100.0); // level still exists
}
 
TEST(OrderBookTest, DoubleCancelSameOrderReturnsFalseSecondTime) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    EXPECT_TRUE(book.cancelOrder(1));
    EXPECT_FALSE(book.cancelOrder(1)); // already gone
}
 
// ===========================================================================
// quantityAtPrice
// ===========================================================================
 
TEST(OrderBookTest, QuantityAtPriceZeroForUnknownLevel) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 99.0), 0);  // different price
    EXPECT_EQ(book.quantityAtPrice(Side::SELL, 100.0), 0); // wrong side
}
 
TEST(OrderBookTest, QuantityAtPriceAggregatesAcrossMultipleOrders) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 15, Side::BUY));
    book.addOrder(makeOrder(2, 100.0, 25, Side::BUY));
    book.addOrder(makeOrder(3, 100.0, 10, Side::BUY));
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 100.0), 50);
}
 
// ===========================================================================
// peekFront -- used by matching engine; also separately testable
// ===========================================================================
 
TEST(OrderBookTest, PeekFrontReturnsNulloptOnEmptyBook) {
    OrderBook book;
    EXPECT_FALSE(book.peekFront(Side::BUY, 100.0).has_value());
    EXPECT_FALSE(book.peekFront(Side::SELL, 100.0).has_value());
}
 
TEST(OrderBookTest, PeekFrontReturnsFIFOOrderNotLatest) {
    // Insert two buys at the same price. peekFront should return id=1
    // (the first arrival), not id=2.
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY, OrderType::LIMIT, 1));
    book.addOrder(makeOrder(2, 100.0, 20, Side::BUY, OrderType::LIMIT, 2));
 
    auto front = book.peekFront(Side::BUY, 100.0);
    ASSERT_TRUE(front.has_value());
    EXPECT_EQ(front->id, 1); // first in, first out
}
 
TEST(OrderBookTest, PeekFrontDoesNotRemoveOrder) {
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
 
    book.peekFront(Side::BUY, 100.0);   // just looking
    EXPECT_EQ(book.size(), 1u);          // order still there
}
 
// ===========================================================================
// Spread integrity
// ===========================================================================
 
TEST(OrderBookTest, SpreadIsPositiveWhenBothSidesPopulated) {
    // In a well-formed book, best ask > best bid. If they cross, something
    // is wrong (the matching engine should have traded them already).
    OrderBook book;
    book.addOrder(makeOrder(1, 100.0, 10, Side::BUY));
    book.addOrder(makeOrder(2, 105.0, 10, Side::SELL));
 
    ASSERT_TRUE(book.getBestBid().has_value());
    ASSERT_TRUE(book.getBestAsk().has_value());
    EXPECT_GT(*book.getBestAsk(), *book.getBestBid());
}
