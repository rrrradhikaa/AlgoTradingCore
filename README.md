# AlgoTradingCore

> **Status: Active Development** — Core infrastructure complete through metrics and analytics. Strategy optimization and live integration in progress.

A high-performance algorithmic trading backtester built in C++ with a Python interface via pybind11. Designed around the architecture of real exchange systems — price-time priority matching, realistic execution modeling, and microsecond-aware latency simulation.

---

## Architecture Overview

```
AlgoTradingCore/
├── core/
│   ├── order_book/          # Limit order book (price-time priority)
│   ├── matching_engine/     # Order matching and trade execution
│   ├── execution_model/     # Slippage, latency, fill simulation
│   └── portfolio/           # Position tracking, P&L, exposure
├── data/
│   └── pipeline/            # Market data ingestion and normalization
├── strategy/
│   └── base/                # Strategy interface and signal framework
├── backtester/              # Event-driven backtesting engine
├── metrics/                 # Performance analytics (Sharpe, drawdown, etc.)
├── bindings/                # pybind11 Python bindings
└── tests/                   # GoogleTest suite
```

---

## What's Built

### ✅ Phase 1 — Exchange Core
- **Limit Order Book** — price-time priority queue with bid/ask separation, O(log n) insertion and cancellation
- **Matching Engine** — aggressive order matching, partial fills, order lifecycle management (NEW → PARTIAL → FILLED / CANCELLED)

### ✅ Phase 2 — Testing Infrastructure
- **GoogleTest Suite** — unit and integration tests for order book correctness, matching edge cases, and execution model fidelity
- **CMake Build System** — modular build with `algo_tests` target, cross-platform support

### ✅ Phase 3 — Python Interface
- **pybind11 Bindings** — full Python API over the C++ core; strategy development and data analysis in Python while compute-critical paths stay in C++

### ✅ Phase 4 — Data & Execution
- **Data Pipeline** — market data ingestion, normalization, and replay for backtesting
- **Execution Model** — realistic fill simulation with configurable latency, slippage, and market impact
- **Portfolio Tracker** — real-time position management, P&L computation, exposure tracking

### ✅ Phase 5 — Backtesting Engine & Analytics
- **Strategy Framework** — base strategy interface with signal generation and order routing
- **Event-Driven Backtester** — tick-by-tick simulation with order book replay
- **Metrics Module** — Sharpe ratio, max drawdown, win rate, turnover, and trade-level analytics

---

## In Progress

- [ ] Strategy optimization and parameter search
- [ ] Live market data integration
- [ ] Multi-asset portfolio backtesting
- [ ] Latency-aware arbitrage detection module

---

## Tech Stack

| Layer | Technology |
|---|---|
| Core Engine | C++17 |
| Build System | CMake |
| Testing | GoogleTest |
| Python Interface | pybind11 |
| Data Processing | Python, pandas |
| Version Control | Git |

---

## Getting Started

### Prerequisites
- C++17 compiler (GCC 9+ or Clang 10+)
- CMake 3.15+
- Python 3.8+
- pybind11

### Build

```bash
git clone https://github.com/yourusername/AlgoTradingCore.git
cd AlgoTradingCore
mkdir build && cd build
cmake ..
make
```

### Run Tests

```bash
cd build
ctest --output-on-failure
# or directly:
./algo_tests
```

### Python Usage

```python
import algotrading_core as atc

# Initialize order book
book = atc.OrderBook("AAPL")

# Add orders
book.add_order(atc.Order(side="BID", price=150.00, quantity=100))
book.add_order(atc.Order(side="ASK", price=150.05, quantity=50))

# Run backtest
bt = atc.Backtester(data_path="data/AAPL_ticks.csv")
bt.run(strategy=MyStrategy(), initial_capital=100000)
print(bt.metrics.summary())
```

---

## Design Decisions

**Why C++?** Matching engines and order books require deterministic, low-latency execution. The core is written in C++ to reflect real exchange architecture and enable future live trading integration.

**Why pybind11?** Strategy research, data analysis, and visualization are far faster to iterate on in Python. pybind11 gives the best of both: C++ performance where it counts, Python flexibility everywhere else.

**Why event-driven?** Tick-by-tick event simulation avoids lookahead bias and accurately models fill latency — critical for any realistic backtest.

---

## Roadmap

```
[Complete]  Order Book & Matching Engine
[Complete]  GoogleTest Infrastructure
[Complete]  pybind11 Python Bindings
[Complete]  Data Pipeline
[Complete]  Execution Modeling
[Complete]  Portfolio Tracking
[Complete]  Strategy Framework
[Complete]  Event-Driven Backtester
[Complete]  Metrics & Analytics
[Active]    Strategy Optimization
[Planned]   Live Data Integration
[Planned]   Arbitrage Detection Module
```

---

## Author

**Radhika** — BSc (Honours) Computer Science, Delhi University | Research Intern, IIT Delhi

*Building toward quantitative trading systems. Long-term interest in HFT infrastructure and market microstructure.*
