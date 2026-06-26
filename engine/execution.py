"""
engine/execution.py

Models the real-world cost of executing a trade.

Without this file a backtest implicitly assumes:
  - Every trade executes at exactly the quoted price
  - Brokerage charges nothing
  - Large orders don't move the market

All three assumptions are false. The difference between gross and net Sharpe will be documented in
results/performance_reports/.

Three cost layers, applied in order
------------------------------------
1. Commission  -- fee charged by the broker per trade.
                  Model: flat percentage of notional value (e.g. 0.03%)
                  Common alternatives: per-share fee, flat per-trade fee.
                  Documented in ExecutionConfig so the caller can swap models.

2. Slippage    -- you never get the mid-price. Market orders walk up/down
                  the book; limit orders get filled at or slightly worse than
                  quoted. Model: fixed percentage of price (e.g. 0.02-0.05%).
                  Direction: always against you (buys pay more, sells receive
                  less) -- this is what "adverse" means in "adverse execution".

3. Market impact (optional) -- large orders consume multiple price levels and
                  move the price against you before the order is fully filled.
                  Model: linear impact = notional * impact_bps / 10000.
                  Set impact_bps=0 to disable (default for small orders).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional


class OrderSide(Enum):
    BUY  = auto()
    SELL = auto()


@dataclass(frozen=True)
class ExecutionConfig:
    """
    All cost parameters in one place. frozen=True so a config can't be
    accidentally mutated mid-backtest.

    commission_bps  : broker fee in basis points (1 bp = 0.01%)
                      NSE retail: ~3-5 bps. HFT prop desks: sub-1 bp.
    slippage_bps    : execution price slippage in basis points.
                      Conservative retail estimate: 2-5 bps.
    impact_bps      : market impact per unit of notional, in basis points.
                      0 = disabled (suitable for small orders vs ADV).
    min_commission  : floor charge per trade in currency units.
                      Some brokers charge a minimum ticket fee.
    """
    commission_bps : float = 3.0    # 3 bps ~= 0.03%
    slippage_bps   : float = 2.0    # 2 bps ~= 0.02%
    impact_bps     : float = 0.0    # disabled by default
    min_commission : float = 0.0    # no minimum by default


@dataclass
class ExecutionResult:
    """
    Everything that happened when an order was executed.
    Returned by ExecutionModel.execute() -- the backtester stores these
    and passes them to Portfolio.apply_fill().
    """
    side             : OrderSide
    symbol           : str
    quantity         : int
    quoted_price     : float   # price before any cost adjustment
    fill_price       : float   # actual execution price (quoted +/- slippage)
    commission       : float   # broker fee in currency units
    slippage_cost    : float   # slippage in currency units
    impact_cost      : float   # market impact in currency units
    total_cost       : float   # commission + slippage_cost + impact_cost
    net_cash_flow    : float   # cash actually leaving/entering the account
                               # BUY:  -(notional + total_cost)
                               # SELL: +(notional - total_cost)

    @property
    def notional(self) -> float:
        return self.fill_price * self.quantity

    def __repr__(self) -> str:
        direction = "BUY " if self.side == OrderSide.BUY else "SELL"
        return (
            f"<Fill {direction} {self.quantity} {self.symbol} "
            f"@ {self.fill_price:.4f} "
            f"(quoted={self.quoted_price:.4f}, "
            f"total_cost={self.total_cost:.4f}, "
            f"net_cf={self.net_cash_flow:.4f})>"
        )


class ExecutionModel:
    """
    Applies transaction costs to a notional order and returns an
    ExecutionResult describing exactly what happened.

    Usage
    -----
    model  = ExecutionModel(ExecutionConfig(commission_bps=3, slippage_bps=2))
    result = model.execute("RELIANCE", OrderSide.BUY, quantity=100, quoted_price=2500.0)
    # result.fill_price  -> 2500.0 * (1 + 0.0002) = 2500.50
    # result.net_cash_flow -> negative (cash leaves the account)
    """

    def __init__(self, config: Optional[ExecutionConfig] = None) -> None:
        self.config = config or ExecutionConfig()

    def execute(self,
                symbol      : str,
                side        : OrderSide,
                quantity    : int,
                quoted_price: float) -> ExecutionResult:
        """
        Compute the realistic fill for one order.

        Parameters
        ----------
        symbol       : str        asset being traded
        side         : OrderSide  BUY or SELL
        quantity     : int        number of shares/units (must be > 0)
        quoted_price : float      mid or last price at time of signal

        Returns
        -------
        ExecutionResult
        """
        if quantity <= 0:
            raise ValueError(f"quantity must be positive, got {quantity}")
        if quoted_price <= 0:
            raise ValueError(f"quoted_price must be positive, got {quoted_price}")

        cfg = self.config

        # ── 1. Slippage ────────────────────────────────────────────────────
        # Slippage is always adverse: buys pay more, sells receive less.
        # The fill_price is what the backtester uses for P&L calculation.
        slippage_pct = cfg.slippage_bps / 10_000
        if side == OrderSide.BUY:
            fill_price = quoted_price * (1 + slippage_pct)
        else:
            fill_price = quoted_price * (1 - slippage_pct)

        # ── 2. Commission ──────────────────────────────────────────────────
        # Computed on the filled notional (not the quoted notional) because
        # the broker charges on what actually transacted.
        notional   = fill_price * quantity
        commission = max(
            notional * cfg.commission_bps / 10_000,
            cfg.min_commission,
        )

        # ── 3. Slippage cost in currency units ─────────────────────────────
        # Useful for reporting how much slippage cost in total, separately
        # from the commission line.
        slippage_cost = abs(fill_price - quoted_price) * quantity

        # ── 4. Market impact ───────────────────────────────────────────────
        # Linear model: cost proportional to notional.
        # Larger, more realistic models: sqrt-impact (Almgren-Chriss),
        # or participation-rate models. Linear is fine for backtesting at
        # daily frequency.
        impact_cost = notional * cfg.impact_bps / 10_000

        total_cost = commission + slippage_cost + impact_cost

        # ── 5. Net cash flow ───────────────────────────────────────────────
        # From the ACCOUNT's perspective:
        #   BUY  -> cash decreases by notional PLUS all costs
        #   SELL -> cash increases by notional MINUS all costs
        if side == OrderSide.BUY:
            net_cash_flow = -(notional + commission + impact_cost)
            # slippage already baked into fill_price / notional
        else:
            net_cash_flow = +(notional - commission - impact_cost)

        return ExecutionResult(
            side          = side,
            symbol        = symbol,
            quantity      = quantity,
            quoted_price  = quoted_price,
            fill_price    = fill_price,
            commission    = commission,
            slippage_cost = slippage_cost,
            impact_cost   = impact_cost,
            total_cost    = total_cost,
            net_cash_flow = net_cash_flow,
        )

    def gross_to_net(self,
                     gross_pnl         : float,
                     total_notional    : float,
                     number_of_trades  : int) -> float:
        """
        Rough estimate of net P&L from gross P&L without re-running the
        full fill simulation. Useful for quick sanity checks.

        total_notional : sum of |notional| across all fills
        """
        total_commission = total_notional * self.config.commission_bps / 10_000
        total_slippage   = total_notional * self.config.slippage_bps   / 10_000
        total_impact     = total_notional * self.config.impact_bps     / 10_000
        total_costs      = total_commission + total_slippage + total_impact
        return gross_pnl - total_costs