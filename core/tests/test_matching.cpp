#include "matching_engine.h"
#include "orderbook.h"
 
#include <gtest/gtest.h>
 
using namespace core;
 
// ---------------------------------------------------------------------------
// Fixture: gives each test a fresh OrderBook + MatchingEngine without
// boilerplate. Google Test constructs a new instance of this class before
// every TEST_F that uses it.
// ---------------------------------------------------------------------------
class MatchingEngineTest : public ::testing::Test {
protected:
    OrderBook book;
    MatchingEngine engine;
 
    // Timestamp counter -- increments so each call gets a unique timestamp,
    // which mirrors real usage and avoids accidental FIFO ties.
    Timestamp ts = 0;
 
    // Thin wrappers to keep test bodies uncluttered.
    void addBuy(OrderId id, Price price, Quantity qty,
                OrderType type = OrderType::LIMIT) {
        book.addOrder(Order(id, price, qty, Side::BUY, type, ts++));
    }
 
    void addSell(OrderId id, Price price, Quantity qty,
                 OrderType type = OrderType::LIMIT) {
        book.addOrder(Order(id, price, qty, Side::SELL, type, ts++));
    }
 
    std::vector<Trade> matchBuy(OrderId id, Price price, Quantity qty,
                                OrderType type = OrderType::LIMIT) {
        Order o(id, price, qty, Side::BUY, type, ts++);
        return engine.match(book, o, ts++);
    }
 
    std::vector<Trade> matchSell(OrderId id, Price price, Quantity qty,
                                 OrderType type = OrderType::LIMIT) {
        Order o(id, price, qty, Side::SELL, type, ts++);
        return engine.match(book, o, ts++);
    }
};
 
// ===========================================================================
// No-match cases -- order should rest in book with no trades produced
// ===========================================================================
 
TEST_F(MatchingEngineTest, NoMatchWhenBookEmpty) {
    auto trades = matchBuy(1, 100.0, 10);
    EXPECT_TRUE(trades.empty());
    EXPECT_EQ(book.size(), 1u); // incoming rests
}
 
TEST_F(MatchingEngineTest, NoMatchWhenPricesDoNotCross_BuySide) {
    // Resting sell at 105, incoming buy at 100 -- gap is too wide.
    addSell(1, 105.0, 10);
    auto trades = matchBuy(2, 100.0, 10);
 
    EXPECT_TRUE(trades.empty());
    EXPECT_EQ(book.size(), 2u); // both resting
    EXPECT_DOUBLE_EQ(*book.getBestBid(), 100.0);
    EXPECT_DOUBLE_EQ(*book.getBestAsk(), 105.0);
}
 
TEST_F(MatchingEngineTest, NoMatchWhenPricesDoNotCross_SellSide) {
    addBuy(1, 100.0, 10);
    auto trades = matchSell(2, 105.0, 10);
 
    EXPECT_TRUE(trades.empty());
    EXPECT_EQ(book.size(), 2u);
}
 
// ===========================================================================
// Full fill -- both sides completely consumed
// ===========================================================================
 
TEST_F(MatchingEngineTest, FullFillProducesOneTrade) {
    addSell(1, 101.0, 30);
    auto trades = matchBuy(2, 101.0, 30);
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].quantity, 30);
    EXPECT_DOUBLE_EQ(trades[0].price, 101.0);
}
 
TEST_F(MatchingEngineTest, FullFillLeavesBookEmpty) {
    addSell(1, 101.0, 30);
    matchBuy(2, 101.0, 30);
 
    EXPECT_EQ(book.size(), 0u);
    EXPECT_FALSE(book.getBestBid().has_value());
    EXPECT_FALSE(book.getBestAsk().has_value());
}
 
TEST_F(MatchingEngineTest, TradeIdsAreCorrectForBuyAggressor) {
    addSell(10, 101.0, 30); // resting sell, id=10
    auto trades = matchBuy(20, 101.0, 30); // incoming buy, id=20
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].buyOrderId, 20);
    EXPECT_EQ(trades[0].sellOrderId, 10);
}
 
TEST_F(MatchingEngineTest, TradeIdsAreCorrectForSellAggressor) {
    addBuy(10, 101.0, 30); // resting buy, id=10
    auto trades = matchSell(20, 101.0, 30); // incoming sell, id=20
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].buyOrderId, 10);
    EXPECT_EQ(trades[0].sellOrderId, 20);
}
 
// ===========================================================================
// Trade price = resting order's price (exchange convention)
// ===========================================================================
 
TEST_F(MatchingEngineTest, TradePriceIsRestingOrderPrice_BuyAggressor) {
    // Resting sell at 101. Incoming buy willing to pay 103.
    // Trade should execute at 101, not 103.
    addSell(1, 101.0, 10);
    auto trades = matchBuy(2, 103.0, 10);
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_DOUBLE_EQ(trades[0].price, 101.0); // resting price, not incoming
}
 
TEST_F(MatchingEngineTest, TradePriceIsRestingOrderPrice_SellAggressor) {
    // Resting buy at 103. Incoming sell willing to accept 101.
    // Trade should execute at 103.
    addBuy(1, 103.0, 10);
    auto trades = matchSell(2, 101.0, 10);
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_DOUBLE_EQ(trades[0].price, 103.0);
}
 
// ===========================================================================
// Partial fill -- incoming order larger than resting
// ===========================================================================
 
TEST_F(MatchingEngineTest, IncomingPartialFill_TradeQuantityIsRestingQty) {
    addSell(1, 101.0, 20); // resting sell: 20
    auto trades = matchBuy(2, 101.0, 50); // incoming buy: 50
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].quantity, 20); // only the resting qty executes
}
 
TEST_F(MatchingEngineTest, IncomingPartialFill_RemainingRestsInBook) {
    addSell(1, 101.0, 20);
    matchBuy(2, 101.0, 50); // 50 - 20 = 30 should rest on bid side
 
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 101.0), 30);
}
 
TEST_F(MatchingEngineTest, IncomingPartialFill_AskSideIsNowEmpty) {
    addSell(1, 101.0, 20);
    matchBuy(2, 101.0, 50);
 
    EXPECT_FALSE(book.getBestAsk().has_value());
}
 
// ===========================================================================
// Partial fill -- resting order larger than incoming
// ===========================================================================
 
TEST_F(MatchingEngineTest, RestingPartialFill_TradeQuantityIsIncomingQty) {
    addSell(1, 101.0, 50); // resting: 50
    auto trades = matchBuy(2, 101.0, 20); // incoming: 20
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].quantity, 20);
}
 
TEST_F(MatchingEngineTest, RestingPartialFill_RemainderStaysOnAskSide) {
    addSell(1, 101.0, 50);
    matchBuy(2, 101.0, 20);
 
    EXPECT_EQ(book.quantityAtPrice(Side::SELL, 101.0), 30);
    EXPECT_DOUBLE_EQ(*book.getBestAsk(), 101.0);
}
 
TEST_F(MatchingEngineTest, RestingPartialFill_BidSideIsEmpty) {
    addSell(1, 101.0, 50);
    matchBuy(2, 101.0, 20);
 
    EXPECT_FALSE(book.getBestBid().has_value());
}
 
// ===========================================================================
// Multi-level sweep
// ===========================================================================
 
TEST_F(MatchingEngineTest, IncomingSweepsTwoPriceLevels) {
    addSell(1, 101.0, 20);
    addSell(2, 102.0, 20);
 
    auto trades = matchBuy(3, 103.0, 40); // big enough to sweep both levels
 
    ASSERT_EQ(trades.size(), 2u);
    EXPECT_DOUBLE_EQ(trades[0].price, 101.0); // best ask first
    EXPECT_DOUBLE_EQ(trades[1].price, 102.0);
    EXPECT_EQ(book.size(), 0u);
}
 
TEST_F(MatchingEngineTest, IncomingSweepsPartiallyThroughSecondLevel) {
    addSell(1, 101.0, 20);
    addSell(2, 102.0, 30);
 
    auto trades = matchBuy(3, 103.0, 35); // clears first level (20), partial on second (15)
 
    ASSERT_EQ(trades.size(), 2u);
    EXPECT_EQ(trades[0].quantity, 20);
    EXPECT_EQ(trades[1].quantity, 15);
    EXPECT_EQ(book.quantityAtPrice(Side::SELL, 102.0), 15); // 30 - 15 = 15 remaining
}
 
TEST_F(MatchingEngineTest, IncomingSweepsThreeLevels) {
    addSell(1, 100.0, 10);
    addSell(2, 101.0, 10);
    addSell(3, 102.0, 10);
 
    auto trades = matchBuy(4, 105.0, 30);
 
    EXPECT_EQ(trades.size(), 3u);
    EXPECT_EQ(book.size(), 0u);
}
 
// ===========================================================================
// FIFO within a price level
// ===========================================================================
 
TEST_F(MatchingEngineTest, FIFOMatchesEarlierOrderFirst) {
    // Two sells at the same price, different timestamps.
    // FIFO means the earlier one (id=1) should fill first.
    book.addOrder(Order(1, 101.0, 10, Side::SELL, OrderType::LIMIT, 100)); // earlier
    book.addOrder(Order(2, 101.0, 10, Side::SELL, OrderType::LIMIT, 200)); // later
 
    auto trades = matchBuy(3, 101.0, 10); // only fills first 10
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].sellOrderId, 1); // first arrival should match
    EXPECT_EQ(book.quantityAtPrice(Side::SELL, 101.0), 10); // id=2 still resting
}
 
// ===========================================================================
// MARKET orders
// ===========================================================================
 
TEST_F(MatchingEngineTest, MarketBuyMatchesAtAnyAskPrice) {
    addSell(1, 110.0, 20); // high ask -- LIMIT buy at 100 would not cross
    auto trades = matchBuy(2, 0.0, 20, OrderType::MARKET);
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_DOUBLE_EQ(trades[0].price, 110.0);
    EXPECT_EQ(trades[0].quantity, 20);
}
 
TEST_F(MatchingEngineTest, MarketSellMatchesAtAnyBidPrice) {
    addBuy(1, 90.0, 20); // low bid
    auto trades = matchSell(2, 0.0, 20, OrderType::MARKET);
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_DOUBLE_EQ(trades[0].price, 90.0);
}
 
TEST_F(MatchingEngineTest, MarketOrderDoesNotRestIfUnfilled) {
    // Empty book -- MARKET buy has nothing to match against.
    // MARKET orders must NOT be added to the book as resting orders.
    auto trades = matchBuy(1, 0.0, 20, OrderType::MARKET);
 
    EXPECT_TRUE(trades.empty());
    EXPECT_EQ(book.size(), 0u); // book stays empty
}
 
TEST_F(MatchingEngineTest, MarketOrderPartiallyFilledRemainingDropped) {
    addSell(1, 101.0, 10);
    auto trades = matchBuy(2, 0.0, 30, OrderType::MARKET); // wants 30, only 10 available
 
    ASSERT_EQ(trades.size(), 1u);
    EXPECT_EQ(trades[0].quantity, 10);
    EXPECT_EQ(book.size(), 0u); // remaining 20 dropped, NOT resting in book
}
 
// ===========================================================================
// Edge cases
// ===========================================================================
 
TEST_F(MatchingEngineTest, ZeroQuantityRestingOrderDoesNotAffectBook) {
    // Sanity: adding a quantity=0 order should not show up in the book.
    // (In a real gateway this would be rejected upstream, but the book
    // should not break if it arrives.)
    addBuy(1, 100.0, 0);
    EXPECT_EQ(book.quantityAtPrice(Side::BUY, 100.0), 0);
}
 
TEST_F(MatchingEngineTest, SequentialTradesProduceCorrectRunningQuantity) {
    // Three sequential fills into the same resting sell order.
    addSell(1, 101.0, 60);
 
    auto t1 = matchBuy(10, 101.0, 20);
    auto t2 = matchBuy(11, 101.0, 20);
    auto t3 = matchBuy(12, 101.0, 20);
 
    EXPECT_EQ(t1[0].quantity, 20);
    EXPECT_EQ(t2[0].quantity, 20);
    EXPECT_EQ(t3[0].quantity, 20);
    EXPECT_EQ(book.size(), 0u); // fully consumed after three fills
}