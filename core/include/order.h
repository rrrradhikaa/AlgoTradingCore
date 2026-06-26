#ifndef ALGOTRADING_CORE_ORDER_H
#define ALGOTRADING_CORE_ORDER_H

#include "types.h"

namespace core{

    // A single resting or incoming order. This is a plain data structure --
    // no matching logic lives here, only the shape of an order.
    struct Order {
        OrderId id;
        Price price; // ignored for MARKET orders
        Quantity quantity; // REMAINING quantity (shrinks on partial fill)
        Quantity originalQuantity; // quantity at arrival, kept fot reporting/tests.
        Side side;
        OrderType type;
        Timestamp timestamp; // arrival time -- used for FIFO price-time priority
        OrderStatus status;

        Order(OrderId id_, 
        Price price_,
        Quantity quantity_,
        Side side_,
        OrderType type_,
        Timestamp timestamp_)
        : id(id_),
        price(price_),
        quantity(quantity_),
        originalQuantity(quantity_),
        side(side_),
        type(type_),
        timestamp(timestamp_),
        status(OrderStatus::NEW) {}
    };

    // The result of two orders matching. The matching engine produces these;
    // the Python layer / results reporting consumes them.
    struct Trade {
        OrderId buyOrderId;
        OrderId sellOrderId;
        Price price; // price of the RESTING order (exchange convention)
        Quantity quantity; // size of the match
        Timestamp timestamp;
    };
}

#endif