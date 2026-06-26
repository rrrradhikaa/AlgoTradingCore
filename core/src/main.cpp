// Standalone driver for the C++ core.
// Two sections:
//   1. OrderBook smoke tests  (same as before)
//   2. MatchingEngine tests   (new -- covers full fill, partial fill, no match)
 
#include "../include/matching_engine.h"
#include "../include/orderbook.h"
 
#include <iostream>
#include <string>
 
using namespace core;
 
// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
 
void printBest(const OrderBook& book) {
    auto bid = book.getBestBid();
    auto ask = book.getBestAsk();
    std::cout << "  best bid: " << (bid ? std::to_string(*bid) : "none")
              << "   best ask: " << (ask ? std::to_string(*ask) : "none")
              << "   resting orders: " << book.size() << "\n";
}
 
void printTrades(const std::vector<Trade>& trades) {
    if (trades.empty()) {
        std::cout << "  no trades generated\n";
        return;
    }
    for (const auto& t : trades) {
        std::cout << "  TRADE  buy_id=" << t.buyOrderId
                  << "  sell_id=" << t.sellOrderId
                  << "  price=" << t.price
                  << "  qty=" << t.quantity << "\n";
    }
}
 
// ---------------------------------------------------------------------------
// Section 1 -- OrderBook alone (unchanged from previous step)
// ---------------------------------------------------------------------------
 
void runOrderBookTests() {
    std::cout << "========== ORDER BOOK TESTS ==========\n";
 
    OrderBook book;
    std::cout << "Empty book:\n";
    printBest(book);
 
    std::cout << "\nAdding BUY 50 @ 100.50 (id=1)...\n";
    book.addOrder(Order(1, 100.50, 50, Side::BUY, OrderType::LIMIT, 1));
    printBest(book);
 
    std::cout << "\nAdding BUY 20 @ 100.75 (id=2)...\n";
    book.addOrder(Order(2, 100.75, 20, Side::BUY, OrderType::LIMIT, 2));
    printBest(book);
 
    std::cout << "\nAdding SELL 30 @ 101.00 (id=3)...\n";
    book.addOrder(Order(3, 101.00, 30, Side::SELL, OrderType::LIMIT, 3));
    printBest(book);
 
    std::cout << "\nQuantity resting at 100.50 (bid side): "
              << book.quantityAtPrice(Side::BUY, 100.50) << "  (expected 50)\n";
 
    std::cout << "\nCancelling order id=2 (100.75 bid)...\n";
    bool ok = book.cancelOrder(2);
    std::cout << "  cancelOrder returned: " << std::boolalpha << ok << "  (expected true)\n";
    printBest(book);
 
    std::cout << "\nCancelling unknown id=999...\n";
    ok = book.cancelOrder(999);
    std::cout << "  cancelOrder returned: " << ok << "  (expected false)\n";
}
 
// ---------------------------------------------------------------------------
// Section 2 -- MatchingEngine
// ---------------------------------------------------------------------------
 
// --- Test A: full fill on both sides ---
// Resting SELL 30 @ 101.00. Incoming BUY 30 @ 101.00. Should produce one
// trade for qty=30, leave the book empty.
void testFullFill() {
    std::cout << "\n--- Test A: Full fill both sides ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(10, 101.00, 30, Side::SELL, OrderType::LIMIT, 100));
 
    Order buy(20, 101.00, 30, Side::BUY, OrderType::LIMIT, 200);
    auto trades = engine.match(book, buy, 300);
 
    printTrades(trades);
    printBest(book);
 
    bool pass = (trades.size() == 1)
             && (trades[0].quantity == 30)
             && (trades[0].price == 101.00)
             && (book.size() == 0);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// --- Test B: incoming order larger than resting (partial fill of incoming) ---
// Resting SELL 20 @ 101.00. Incoming BUY 50 @ 101.00. Should produce one
// trade for qty=20. Remaining 30 on incoming should rest in the book.
void testIncomingPartialFill() {
    std::cout << "\n--- Test B: Incoming partially filled, remainder rests ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(11, 101.00, 20, Side::SELL, OrderType::LIMIT, 100));
 
    Order buy(21, 101.00, 50, Side::BUY, OrderType::LIMIT, 200);
    auto trades = engine.match(book, buy, 300);
 
    printTrades(trades);
    printBest(book);
    std::cout << "  qty resting on bid side @ 101.00: "
              << book.quantityAtPrice(Side::BUY, 101.00)
              << "  (expected 30)\n";
 
    bool pass = (trades.size() == 1)
             && (trades[0].quantity == 20)
             && (book.quantityAtPrice(Side::BUY, 101.00) == 30);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// --- Test C: resting order larger than incoming (partial fill of resting) ---
// Resting SELL 50 @ 101.00. Incoming BUY 20 @ 101.00. Should produce one
// trade for qty=20. Remaining 30 on resting should stay in the book.
void testRestingPartialFill() {
    std::cout << "\n--- Test C: Resting order partially filled, remainder stays ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(12, 101.00, 50, Side::SELL, OrderType::LIMIT, 100));
 
    Order buy(22, 101.00, 20, Side::BUY, OrderType::LIMIT, 200);
    auto trades = engine.match(book, buy, 300);
 
    printTrades(trades);
    printBest(book);
    std::cout << "  qty resting on ask side @ 101.00: "
              << book.quantityAtPrice(Side::SELL, 101.00)
              << "  (expected 30)\n";
 
    bool pass = (trades.size() == 1)
             && (trades[0].quantity == 20)
             && (book.quantityAtPrice(Side::SELL, 101.00) == 30);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// --- Test D: incoming sweeps multiple price levels ---
// Resting SELL 20 @ 101.00 and SELL 20 @ 101.50. Incoming BUY 40 @ 102.00.
// Should produce 2 trades, leaving the book empty.
void testSweepMultipleLevels() {
    std::cout << "\n--- Test D: Incoming sweeps two price levels ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(13, 101.00, 20, Side::SELL, OrderType::LIMIT, 100));
    book.addOrder(Order(14, 101.50, 20, Side::SELL, OrderType::LIMIT, 101));
 
    Order buy(23, 102.00, 40, Side::BUY, OrderType::LIMIT, 200);
    auto trades = engine.match(book, buy, 300);
 
    printTrades(trades);
    printBest(book);
 
    bool pass = (trades.size() == 2)
             && (trades[0].price == 101.00)
             && (trades[1].price == 101.50)
             && (book.size() == 0);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// --- Test E: no match (prices don't cross) ---
// Resting SELL @ 102.00. Incoming BUY @ 101.00. Prices don't cross,
// no trade, incoming BUY should rest in the book.
void testNoMatch() {
    std::cout << "\n--- Test E: No match, incoming rests in book ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(15, 102.00, 30, Side::SELL, OrderType::LIMIT, 100));
 
    Order buy(24, 101.00, 30, Side::BUY, OrderType::LIMIT, 200);
    auto trades = engine.match(book, buy, 300);
 
    printTrades(trades);
    printBest(book);
 
    bool pass = (trades.empty())
             && (book.size() == 2)   // both resting: original sell + incoming buy
             && (book.getBestBid().value() == 101.00)
             && (book.getBestAsk().value() == 102.00);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// --- Test F: MARKET order matches regardless of price ---
// Resting SELL 30 @ 105.00. Incoming MARKET BUY 30. Should match at 105.00.
void testMarketOrder() {
    std::cout << "\n--- Test F: MARKET order matches at any price ---\n";
 
    OrderBook book;
    MatchingEngine engine;
 
    book.addOrder(Order(16, 105.00, 30, Side::SELL, OrderType::LIMIT, 100));
 
    // Price field is irrelevant for MARKET orders but must be set to something
    Order mktBuy(25, 0.0, 30, Side::BUY, OrderType::MARKET, 200);
    auto trades = engine.match(book, mktBuy, 300);
 
    printTrades(trades);
    printBest(book);
 
    bool pass = (trades.size() == 1)
             && (trades[0].price == 105.00)
             && (trades[0].quantity == 30)
             && (book.size() == 0);
    std::cout << "  " << (pass ? "PASS" : "FAIL") << "\n";
}
 
// ---------------------------------------------------------------------------
// main
// ---------------------------------------------------------------------------
 
int main() {
    runOrderBookTests();
 
    std::cout << "\n========== MATCHING ENGINE TESTS ==========\n";
    testFullFill();
    testIncomingPartialFill();
    testRestingPartialFill();
    testSweepMultipleLevels();
    testNoMatch();
    testMarketOrder();
 
    return 0;
}