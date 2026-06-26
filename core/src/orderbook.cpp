#include "orderbook.h"

namespace {

// bids_ and asks_ are DIFFERENT C++ TYPES (std::map<Price, std::deque<Order>,
// std::greater<Price>> vs std::map<Price, std::deque<Order>>) because they
// use different comparators. That means OrderBook's methods can't just pick
// "the right map" with a single `bids_ : asks_` ternary -- the compiler
// needs both branches of a ternary to be the same type. These two small
// template helpers work on either map type, so the duplicated logic (find
// price level, erase order, drop empty levels) only needs to be written
// once. The ternaries below work because the *return values* (bool,
// Quantity) are the same type even though the map arguments aren't.

template <typename BookMap>
bool eraseOrderFromBook(BookMap& book, core::OrderId id, core::Price price) {
    auto priceIt = book.find(price);
    if (priceIt == book.end()) {
        return false;
    }

    auto& ordersAtPrice = priceIt->second;
    bool removed = false;
    for (auto it = ordersAtPrice.begin(); it != ordersAtPrice.end(); ++it) {
        if (it->id == id) {
            ordersAtPrice.erase(it);
            removed = true;
            break;
        }
    }

    // Don't leave an empty deque sitting in the map -- getBestBid/Ask just
    // reads begin()->first, so a stale empty price level would report a
    // price with nothing actually resting there.
    if (ordersAtPrice.empty()) {
        book.erase(priceIt);
    }

    return removed;
}

template <typename BookMap>
core::Quantity sumQuantityAtPrice(const BookMap& book, core::Price price) {
    auto it = book.find(price);
    if (it == book.end()) {
        return 0;
    }

    core::Quantity total = 0;
    for (const auto& order : it->second) {
        total += order.quantity;
    }
    return total;
}

} 

namespace core {

void OrderBook::addOrder(const Order& order) {
    // push_back preserves arrival order within the price level -- this is
    // the FIFO half of price-time priority. The map ordering (greater<Price>
    // for bids, default ascending for asks) gives the "price" half for free.
    if (order.side == Side::BUY) {
        bids_[order.price].push_back(order);
    } else {
        asks_[order.price].push_back(order);
    }

    locations_[order.id] = OrderLocation{order.side, order.price};
}

bool OrderBook::cancelOrder(OrderId id) {
    auto locIt = locations_.find(id);
    if (locIt == locations_.end()) {
        return false; // unknown id -- nothing to cancel
    }

    const OrderLocation loc = locIt->second;

    const bool removed = (loc.side == Side::BUY)
        ? eraseOrderFromBook(bids_, id, loc.price)
        : eraseOrderFromBook(asks_, id, loc.price);

    locations_.erase(locIt);
    return removed;
}

std::optional<Price> OrderBook::getBestBid() const {
    if (bids_.empty()) {
        return std::nullopt;
    }
    return bids_.begin()->first;
}

std::optional<Price> OrderBook::getBestAsk() const {
    if (asks_.empty()) {
        return std::nullopt;
    }
    return asks_.begin()->first;
}

Quantity OrderBook::quantityAtPrice(Side side, Price price) const {
    return (side == Side::BUY)
        ? sumQuantityAtPrice(bids_, price)
        : sumQuantityAtPrice(asks_, price);
}

std::size_t OrderBook::size() const {
    return locations_.size();
}

std::optional<Order> OrderBook::peekFront(Side side, Price price) const {
    if (side == Side::BUY) {
        auto it = bids_.find(price);
        if (it == bids_.end() || it->second.empty()) return std::nullopt;
        return it->second.front();
    } else {
        auto it = asks_.find(price);
        if (it == asks_.end() || it->second.empty()) return std::nullopt;
        return it->second.front();
    }
}

} 