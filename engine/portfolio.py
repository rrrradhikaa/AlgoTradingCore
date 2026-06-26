"""
engine/portfolio.py

Tracks the state of the account as the backtester moves through time:
cash balance, open positions, and a running equity curve.

Responsibilities
----------------
- Accept fills from the execution model and update cash + positions
- Compute total account value at any point given current market prices
- Record the equity curve (one value per bar) for metrics and charting
- Track trade history for post-hoc analysis
- Enforce basic risk guards (no short-selling below zero, insufficient cash)

What this file deliberately does NOT do
----------------------------------------
- Generate signals (that's the strategy's job)
- Decide when to trade (that's the backtester's job)
- Apply transaction costs (that's the execution model's job)
  The portfolio receives an ExecutionResult and trusts its numbers.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional
import pandas as pd

from engine.execution import ExecutionResult, OrderSide

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Position:
    """
    A single open position in one symbol.

    average_cost tracks the volume-weighted average cost basis -- needed for
    realised P&L calculation when you sell part of a position.
    """
    symbol       : str
    quantity     : int     # shares held (always >= 0 -- no short positions yet)
    average_cost : float   # average price paid, weighted by quantity

    @property
    def market_value(self, current_price: float = 0.0) -> float:
        """Pass current_price explicitly where needed."""
        return self.quantity * current_price

    def unrealised_pnl(self, current_price: float) -> float:
        return self.quantity * (current_price - self.average_cost)

    def __repr__(self) -> str:
        return (f"<Position {self.symbol} qty={self.quantity} "
                f"avg_cost={self.average_cost:.4f}>")


@dataclass
class TradeRecord:
    """
    Immutable record of a completed fill. Stored in Portfolio.trade_history
    for post-backtest analysis.
    """
    timestamp    : pd.Timestamp
    symbol       : str
    side         : OrderSide
    quantity     : int
    fill_price   : float
    commission   : float
    slippage_cost: float
    impact_cost  : float
    net_cash_flow: float
    # Realised P&L on this specific fill (non-zero only on sells, or when
    # a buy closes an earlier short -- not applicable here since no shorts).
    realised_pnl : float = 0.0


@dataclass
class EquityPoint:
    """One row in the equity curve."""
    timestamp    : pd.Timestamp
    cash         : float
    positions_value : float
    total_equity : float


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------

class Portfolio:
    """
    Tracks account state throughout a backtest.

    Parameters
    ----------
    starting_cash : float    initial cash in the account
    """

    def __init__(self, starting_cash: float) -> None:
        if starting_cash <= 0:
            raise ValueError(f"starting_cash must be positive, got {starting_cash}")

        self._starting_cash : float             = starting_cash
        self._cash          : float             = starting_cash
        self._positions     : Dict[str, Position] = {}
        self._equity_curve  : List[EquityPoint]   = []
        self._trade_history : List[TradeRecord]   = []

    # -----------------------------------------------------------------------
    # Core mutating operation
    # -----------------------------------------------------------------------

    def apply_fill(self,
                   fill      : ExecutionResult,
                   timestamp : pd.Timestamp) -> None:
        """
        Update cash and positions based on a completed fill.

        Called by the backtester immediately after ExecutionModel.execute().

        Parameters
        ----------
        fill      : ExecutionResult  -- from execution.py
        timestamp : pd.Timestamp     -- current bar's timestamp
        """
        if fill.side == OrderSide.BUY:
            self._apply_buy(fill, timestamp)
        else:
            self._apply_sell(fill, timestamp)

    def _apply_buy(self, fill: ExecutionResult, timestamp: pd.Timestamp) -> None:
        # Guard: enough cash?
        if self._cash + fill.net_cash_flow < 0:
            logger.warning(
                "Insufficient cash for BUY %d %s @ %.4f. "
                "Cash=%.2f, required=%.2f. Order skipped.",
                fill.quantity, fill.symbol, fill.fill_price,
                self._cash, abs(fill.net_cash_flow)
            )
            return

        # Update cash (net_cash_flow is negative for buys)
        self._cash += fill.net_cash_flow

        # Update position: weighted average cost on accumulation
        if fill.symbol in self._positions:
            pos = self._positions[fill.symbol]
            total_qty  = pos.quantity + fill.quantity
            # New average cost = weighted average of old and new tranches.
            # Use fill_price (not quoted_price) because that's what we paid.
            pos.average_cost = (
                (pos.quantity * pos.average_cost + fill.quantity * fill.fill_price)
                / total_qty
            )
            pos.quantity = total_qty
        else:
            self._positions[fill.symbol] = Position(
                symbol       = fill.symbol,
                quantity     = fill.quantity,
                average_cost = fill.fill_price,
            )

        self._record_trade(fill, timestamp, realised_pnl=0.0)
        logger.debug("BUY  %d %s @ %.4f | cash=%.2f",
                     fill.quantity, fill.symbol, fill.fill_price, self._cash)

    def _apply_sell(self, fill: ExecutionResult, timestamp: pd.Timestamp) -> None:
        pos = self._positions.get(fill.symbol)

        # Guard: do we hold enough shares?
        if pos is None or pos.quantity < fill.quantity:
            held = pos.quantity if pos else 0
            logger.warning(
                "Insufficient position for SELL %d %s. "
                "Held=%d. Order skipped.",
                fill.quantity, fill.symbol, held
            )
            return

        # Realised P&L = (sell price - average cost) * qty  - all costs
        # The all-costs deduction here reflects that costs reduce realised P&L.
        realised_pnl = (
            (fill.fill_price - pos.average_cost) * fill.quantity
            - fill.commission
            - fill.impact_cost
        )

        # Update cash (net_cash_flow is positive for sells)
        self._cash += fill.net_cash_flow

        # Update position
        pos.quantity -= fill.quantity
        if pos.quantity == 0:
            del self._positions[fill.symbol]
            # average_cost resets automatically on next buy

        self._record_trade(fill, timestamp, realised_pnl=realised_pnl)
        logger.debug("SELL %d %s @ %.4f | cash=%.2f | realised_pnl=%.4f",
                     fill.quantity, fill.symbol, fill.fill_price,
                     self._cash, realised_pnl)

    # -----------------------------------------------------------------------
    # Equity curve -- called once per bar by the backtester
    # -----------------------------------------------------------------------

    def record_equity(self,
                      timestamp     : pd.Timestamp,
                      current_prices: Dict[str, float]) -> float:
        """
        Compute and store total account value at the end of a bar.

        The backtester calls this at EVERY bar, not just on bars with trades.
        This produces a continuous equity curve, not a trade-by-trade P&L.

        Parameters
        ----------
        timestamp      : current bar's timestamp
        current_prices : {symbol: price} for every symbol currently in the
                         portfolio. Symbols not in this dict are valued at
                         their average_cost (last known price) with a warning.

        Returns
        -------
        float  total equity at this bar
        """
        positions_value = 0.0
        for symbol, pos in self._positions.items():
            price = current_prices.get(symbol)
            if price is None:
                logger.warning(
                    "No current price for %s at %s -- using average_cost %.4f.",
                    symbol, timestamp, pos.average_cost
                )
                price = pos.average_cost
            positions_value += pos.quantity * price

        total = self._cash + positions_value

        self._equity_curve.append(EquityPoint(
            timestamp       = timestamp,
            cash            = self._cash,
            positions_value = positions_value,
            total_equity    = total,
        ))

        return total

    # -----------------------------------------------------------------------
    # Read-only views
    # -----------------------------------------------------------------------

    @property
    def cash(self) -> float:
        return self._cash

    @property
    def positions(self) -> Dict[str, Position]:
        """Read-only view of open positions."""
        return dict(self._positions)

    @property
    def trade_history(self) -> List[TradeRecord]:
        return list(self._trade_history)

    def get_position(self, symbol: str) -> Optional[Position]:
        return self._positions.get(symbol)

    def is_invested(self, symbol: str) -> bool:
        pos = self._positions.get(symbol)
        return pos is not None and pos.quantity > 0

    # -----------------------------------------------------------------------
    # Equity curve as a DataFrame (what metrics.py and plotting consume)
    # -----------------------------------------------------------------------

    def equity_curve_df(self) -> pd.DataFrame:
        """
        Returns the equity curve as a DataFrame with columns:
            timestamp, cash, positions_value, total_equity

        The backtester calls this after the simulation loop ends to hand
        the data to metrics.py.
        """
        if not self._equity_curve:
            return pd.DataFrame(columns=[
                "timestamp", "cash", "positions_value", "total_equity"
            ])

        rows = [
            {
                "timestamp"      : pt.timestamp,
                "cash"           : pt.cash,
                "positions_value": pt.positions_value,
                "total_equity"   : pt.total_equity,
            }
            for pt in self._equity_curve
        ]
        df = pd.DataFrame(rows).set_index("timestamp")
        df.index = pd.to_datetime(df.index)
        return df

    def trade_history_df(self) -> pd.DataFrame:
        """All fills as a DataFrame, useful for post-analysis."""
        if not self._trade_history:
            return pd.DataFrame()

        rows = [
            {
                "timestamp"    : t.timestamp,
                "symbol"       : t.symbol,
                "side"         : t.side.name,
                "quantity"     : t.quantity,
                "fill_price"   : t.fill_price,
                "commission"   : t.commission,
                "slippage_cost": t.slippage_cost,
                "impact_cost"  : t.impact_cost,
                "net_cash_flow": t.net_cash_flow,
                "realised_pnl" : t.realised_pnl,
            }
            for t in self._trade_history
        ]
        return pd.DataFrame(rows).set_index("timestamp")

    # -----------------------------------------------------------------------
    # Summary
    # -----------------------------------------------------------------------

    def summary(self, current_prices: Dict[str, float]) -> str:
        """Human-readable snapshot. Useful in notebooks and logs."""
        positions_value = sum(
            pos.quantity * current_prices.get(pos.symbol, pos.average_cost)
            for pos in self._positions.values()
        )
        total = self._cash + positions_value
        pnl   = total - self._starting_cash
        pct   = (pnl / self._starting_cash) * 100

        lines = [
            f"Cash             : {self._cash:>14.2f}",
            f"Positions value  : {positions_value:>14.2f}",
            f"Total equity     : {total:>14.2f}",
            f"P&L              : {pnl:>+14.2f}  ({pct:+.2f}%)",
            f"Open positions   : {len(self._positions)}",
            f"Total trades     : {len(self._trade_history)}",
        ]
        if self._positions:
            lines.append("Positions:")
            for sym, pos in self._positions.items():
                price = current_prices.get(sym, pos.average_cost)
                upnl  = pos.unrealised_pnl(price)
                lines.append(
                    f"  {sym:<15s} qty={pos.quantity:<6d} "
                    f"avg_cost={pos.average_cost:.4f}  "
                    f"price={price:.4f}  "
                    f"unrealised_pnl={upnl:+.2f}"
                )
        return "\n".join(lines)

    # -----------------------------------------------------------------------
    # Internal
    # -----------------------------------------------------------------------

    def _record_trade(self,
                      fill        : ExecutionResult,
                      timestamp   : pd.Timestamp,
                      realised_pnl: float) -> None:
        self._trade_history.append(TradeRecord(
            timestamp     = timestamp,
            symbol        = fill.symbol,
            side          = fill.side,
            quantity      = fill.quantity,
            fill_price    = fill.fill_price,
            commission    = fill.commission,
            slippage_cost = fill.slippage_cost,
            impact_cost   = fill.impact_cost,
            net_cash_flow = fill.net_cash_flow,
            realised_pnl  = realised_pnl,
        ))