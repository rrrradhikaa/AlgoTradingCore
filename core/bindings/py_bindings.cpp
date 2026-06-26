// py_bindings.cpp
//
// This file is the ONLY place where C++ and Python touch each other.
// Nothing in this file contains logic -- it is purely a translation table:
// "when Python calls this method name, run this C++ function."
//
// If you ever want to rename a method on the Python side without touching
// the C++ API, you change it here and only here. That clean separation is
// the whole point of having a dedicated bindings file.

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>         // auto-converts std::vector, std::optional
#include <pybind11/operators.h>

#include "order.h"
#include "orderbook.h"
#include "matching_engine.h"

namespace py = pybind11;
using namespace core;

// ---------------------------------------------------------------------------
// Module name must match the string you pass to find_package / import.
// `import orderbook_core` in Python maps to PYBIND11_MODULE(orderbook_core).
// ---------------------------------------------------------------------------
PYBIND11_MODULE(orderbook_core, m) {
    m.doc() = R"pbdoc(
        orderbook_core
        ==============
        Python bindings for the AlgoTradingCore C++ matching engine.

        Typical usage from Python
        -------------------------
        from orderbook_core import OrderBook, MatchingEngine, Order, Side, OrderType

        book   = OrderBook()
        engine = MatchingEngine()

        book.add_order(Order(id=1, price=100.5, quantity=50,
                             side=Side.BUY, order_type=OrderType.LIMIT,
                             timestamp=0))
        trades = engine.match(book,
                              Order(id=2, price=100.5, quantity=50,
                                    side=Side.SELL, order_type=OrderType.LIMIT,
                                    timestamp=1),
                              timestamp=2)
        for t in trades:
            print(t.price, t.quantity)
    )pbdoc";

    // -----------------------------------------------------------------------
    // Enums
    // Exposed as Python enums so callers write Side.BUY, not a raw integer.
    // arithmetic=false prevents accidental int<->enum comparisons in Python.
    // -----------------------------------------------------------------------
    py::enum_<Side>(m, "Side")
        .value("BUY",  Side::BUY)
        .value("SELL", Side::SELL)
        .export_values();

    py::enum_<OrderType>(m, "OrderType")
        .value("LIMIT",  OrderType::LIMIT)
        .value("MARKET", OrderType::MARKET)
        .export_values();

    py::enum_<OrderStatus>(m, "OrderStatus")
        .value("NEW",              OrderStatus::NEW)
        .value("PARTIALLY_FILLED", OrderStatus::PARTIALLY_FILLED)
        .value("FILLED",           OrderStatus::FILLED)
        .value("CANCELLED",        OrderStatus::CANCELLED)
        .export_values();

    // -----------------------------------------------------------------------
    // Order
    // Exposed with keyword-argument construction so Python callers can write:
    //   Order(id=1, price=100.5, quantity=50, side=Side.BUY,
    //         order_type=OrderType.LIMIT, timestamp=0)
    // All fields are readable from Python (def_readonly). quantity is
    // readwrite because the matching engine shrinks it on partial fills and
    // the backtester may want to inspect it mid-fill.
    // -----------------------------------------------------------------------
    py::class_<Order>(m, "Order")
        .def(py::init<OrderId, Price, Quantity, Side, OrderType, Timestamp>(),
             py::arg("id"),
             py::arg("price"),
             py::arg("quantity"),
             py::arg("side"),
             py::arg("order_type"),
             py::arg("timestamp"))
        .def_readonly ("id",                &Order::id)
        .def_readwrite("price",             &Order::price)
        .def_readwrite("quantity",          &Order::quantity)
        .def_readonly ("original_quantity", &Order::originalQuantity)
        .def_readonly ("side",              &Order::side)
        .def_readonly ("order_type",        &Order::type)
        .def_readonly ("timestamp",         &Order::timestamp)
        .def_readwrite("status",            &Order::status)
        // __repr__ so print(order) gives something useful in notebooks
        .def("__repr__", [](const Order& o) {
            return "<Order id=" + std::to_string(o.id)
                 + " price="    + std::to_string(o.price)
                 + " qty="      + std::to_string(o.quantity)
                 + " side="     + (o.side == Side::BUY ? "BUY" : "SELL")
                 + ">";
        });

    // -----------------------------------------------------------------------
    // Trade
    // Read-only from Python -- the matching engine produces trades, nothing
    // on the Python side should be mutating them after the fact.
    // -----------------------------------------------------------------------
    py::class_<Trade>(m, "Trade")
        .def_readonly("buy_order_id",  &Trade::buyOrderId)
        .def_readonly("sell_order_id", &Trade::sellOrderId)
        .def_readonly("price",         &Trade::price)
        .def_readonly("quantity",      &Trade::quantity)
        .def_readonly("timestamp",     &Trade::timestamp)
        .def("__repr__", [](const Trade& t) {
            return "<Trade buy=" + std::to_string(t.buyOrderId)
                 + " sell="     + std::to_string(t.sellOrderId)
                 + " price="    + std::to_string(t.price)
                 + " qty="      + std::to_string(t.quantity)
                 + ">";
        });

    // -----------------------------------------------------------------------
    // OrderBook
    // pybind11/stl.h handles std::optional<Price> -> None | float and
    // std::optional<Order> -> None | Order automatically.
    // -----------------------------------------------------------------------
    py::class_<OrderBook>(m, "OrderBook")
        .def(py::init<>())
        .def("add_order",          &OrderBook::addOrder,
             py::arg("order"),
             "Insert a new order into the book.")
        .def("cancel_order",       &OrderBook::cancelOrder,
             py::arg("order_id"),
             "Remove a resting order by id. Returns True if found and removed.")
        .def("get_best_bid",       &OrderBook::getBestBid,
             "Best (highest) resting bid price, or None if bid side is empty.")
        .def("get_best_ask",       &OrderBook::getBestAsk,
             "Best (lowest) resting ask price, or None if ask side is empty.")
        .def("quantity_at_price",  &OrderBook::quantityAtPrice,
             py::arg("side"), py::arg("price"),
             "Total resting quantity at a given price level and side.")
        .def("peek_front",         &OrderBook::peekFront,
             py::arg("side"), py::arg("price"),
             "Return (without removing) the front resting order at a price level.")
        .def("size",               &OrderBook::size,
             "Total number of distinct resting orders across both sides.")
        // Spread convenience property -- useful in backtester and notebooks
        .def_property_readonly("spread", [](const OrderBook& book) -> py::object {
            auto bid = book.getBestBid();
            auto ask = book.getBestAsk();
            if (!bid.has_value() || !ask.has_value()) return py::none();
            return py::float_(*ask - *bid);
        }, "Ask - bid spread, or None if either side is empty.")
        .def("__len__",            &OrderBook::size)
        .def("__repr__", [](const OrderBook& book) {
            auto bid = book.getBestBid();
            auto ask = book.getBestAsk();
            std::string b = bid ? std::to_string(*bid) : "none";
            std::string a = ask ? std::to_string(*ask) : "none";
            return "<OrderBook bid=" + b + " ask=" + a
                 + " orders=" + std::to_string(book.size()) + ">";
        });

    // -----------------------------------------------------------------------
    // MatchingEngine
    // -----------------------------------------------------------------------
    py::class_<MatchingEngine>(m, "MatchingEngine")
        .def(py::init<>())
        .def("match", &MatchingEngine::match,
             py::arg("book"),
             py::arg("order"),
             py::arg("timestamp"),
             R"pbdoc(
             Match an incoming order against resting orders in the book.

             Parameters
             ----------
             book      : OrderBook  (mutated in place -- resting orders removed/updated)
             order     : Order      (passed by value -- the original is not modified)
             timestamp : int        nanoseconds or simulation tick for the resulting Trade

             Returns
             -------
             list[Trade]  -- empty if no match occurred
             )pbdoc");
}