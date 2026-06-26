"""
engine/backtester.py

The event loop. Wires data_loader → strategy → execution → portfolio
into a single simulation run and returns a BacktestResult.

The one rule that makes or breaks a backtest
---------------------------------------------
At bar i, the strategy receives data[0 : i+1] — every bar from the start
up to AND INCLUDING the current bar. It never receives data[i+1:].
This is enforced by slicing BEFORE calling generate_signal(), not after.
Violating this rule is "lookahead bias" and it will make any strategy look
profitable even if it's pure noise.

This comment appears as an actual code comment at the slice site below so
the rule is visible to anyone reading the code, not just this docstring.

Architecture
------------
                  ┌─────────────┐
  OHLCV data ────▶│  Backtester │──── bar-by-bar loop
                  │  event loop │
                  └──────┬──────┘
                         │ data[0:i+1]  (NO future data)
                         ▼
                  ┌─────────────┐
                  │  Strategy   │──── generate_signal()
                  └──────┬──────┘
                         │ StrategyResult
                         ▼
                  ┌─────────────┐
                  │  Execution  │──── apply costs, return fill
                  │  Model      │
                  └──────┬──────┘
                         │ ExecutionResult
                         ▼
                  ┌─────────────┐
                  │  Portfolio  │──── update cash + positions
                  └──────┬──────┘
                         │ equity point per bar
                         ▼
                  ┌─────────────┐
                  │  Backtest   │──── equity_curve_df()
                  │  Result     │     trade_history_df()
                  └─────────────┘

Single-asset vs Pairs mode
--------------------------
Single-asset (MomentumStrategy, MeanReversionStrategy):
  - DataFrame must have column 'close'
  - BUY  → buy `position_size` shares
  - SELL → close entire position

Pairs mode (StatArbStrategy):
  - DataFrame must have columns 'close_a', 'close_b'
  - BUY  signal → long spread: buy A, sell B (not yet implemented in
    Portfolio since it has no short-selling; documented as future work)
  - For now, pairs mode trades asset A only (the spread signal drives A)

Position sizing
---------------
Fixed fractional: each trade uses `fraction_of_equity` of current total
equity to determine notional, then divides by price to get share count.
Default 0.95 (use 95% of equity per trade — leave 5% as buffer for costs).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from engine.execution import ExecutionConfig, ExecutionModel, OrderSide
from engine.portfolio import Portfolio
from strategies.base_strategy import BaseStrategy, Signal

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class BacktestConfig:
    """
    All knobs for one backtest run in one place.

    starting_cash      : float   initial account balance
    fraction_of_equity : float   fraction of current equity used per trade
                                 (0 < f ≤ 1.0). Using 1.0 risks not having
                                 enough cash after costs; 0.95 is safe.
    min_trade_value    : float   skip trades smaller than this notional.
                                 Avoids placing 1-share trades when equity
                                 is tiny or position sizing rounds down to 0.
    symbol             : str     primary asset symbol (used for labelling)
    symbol_b           : str     second asset symbol (pairs mode only)
    """
    starting_cash      : float = 1_000_000.0
    fraction_of_equity : float = 0.95
    min_trade_value    : float = 1_000.0
    symbol             : str   = "ASSET_A"
    symbol_b           : str   = "ASSET_B"


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

@dataclass
class BacktestResult:
    """
    Everything produced by one backtest run.
    Passed directly to metrics.py and results/equity_curves plotting.
    """
    strategy_name  : str
    symbol         : str
    config         : BacktestConfig
    equity_curve   : pd.DataFrame   # index=timestamp, cols: cash/positions_value/total_equity
    trade_history  : pd.DataFrame   # one row per fill
    bars_run       : int
    signals_log    : list[dict]     # one dict per bar that generated a non-HOLD signal
    final_equity   : float
    total_return   : float          # (final - start) / start
    n_trades       : int


# ---------------------------------------------------------------------------
# Backtester
# ---------------------------------------------------------------------------

class Backtester:
    """
    Run a strategy against historical data bar-by-bar.

    Usage
    -----
    config   = BacktestConfig(starting_cash=1_000_000)
    strategy = MomentumStrategy(short_window=10, long_window=50)
    bt       = Backtester(config, strategy, ExecutionConfig())

    result   = bt.run(data_df)          # single asset
    result   = bt.run_pairs(data_df)    # pairs/stat-arb
    """

    def __init__(self,
                 config    : BacktestConfig,
                 strategy  : BaseStrategy,
                 exec_cfg  : Optional[ExecutionConfig] = None) -> None:
        self.config    = config
        self.strategy  = strategy
        self.exec_model = ExecutionModel(exec_cfg or ExecutionConfig())

    # -----------------------------------------------------------------------
    # Single-asset backtest
    # -----------------------------------------------------------------------

    def run(self, data: pd.DataFrame) -> BacktestResult:
        """
        Run the strategy bar-by-bar over `data`.

        Parameters
        ----------
        data : pd.DataFrame
            Must contain at minimum: close, open, high, low, volume, returns.
            Index must be a DatetimeIndex (timestamps).

        Returns
        -------
        BacktestResult
        """
        self.strategy.reset()
        portfolio   = Portfolio(self.config.starting_cash)
        signals_log : list[dict] = []
        n_bars      = len(data)

        logger.info("Starting backtest: strategy=%s  bars=%d  symbol=%s",
                    self.strategy.name, n_bars, self.config.symbol)

        for i in range(n_bars):
            timestamp = data.index[i]

            # ── THE CRITICAL RULE ──────────────────────────────────────────
            # Strategy receives ONLY data up to and including the current bar.
            # data.iloc[0 : i+1] contains bars 0 … i.  Bar i+1 is the future.
            # Never pass data.iloc[i+1:] or the full DataFrame to this call.
            visible_data = data.iloc[: i + 1]

            result = self.strategy.generate_signal(visible_data)

            current_price = float(data["close"].iloc[i])
            current_prices = {self.config.symbol: current_price}

            # ── Act on signal ──────────────────────────────────────────────
            if result.signal == Signal.BUY:
                fill = self._execute_buy(
                    portfolio, timestamp, self.config.symbol, current_price
                )
                if fill is not None:
                    self.strategy.on_fill(
                        self.config.symbol, "BUY",
                        fill.quantity, fill.fill_price, timestamp
                    )
                    signals_log.append({
                        "timestamp" : timestamp,
                        "signal"    : "BUY",
                        "price"     : current_price,
                        "reason"    : result.reason,
                        "metadata"  : result.metadata,
                    })

            elif result.signal == Signal.SELL:
                fill = self._execute_sell(
                    portfolio, timestamp, self.config.symbol, current_price
                )
                if fill is not None:
                    self.strategy.on_fill(
                        self.config.symbol, "SELL",
                        fill.quantity, fill.fill_price, timestamp
                    )
                    signals_log.append({
                        "timestamp" : timestamp,
                        "signal"    : "SELL",
                        "price"     : current_price,
                        "reason"    : result.reason,
                        "metadata"  : result.metadata,
                    })

            # ── Record equity at end of every bar (including HOLD bars) ───
            portfolio.record_equity(timestamp, current_prices)

        # ── Force-close any open position at end of simulation ─────────────
        if portfolio.is_invested(self.config.symbol):
            final_price = float(data["close"].iloc[-1])
            logger.info("Force-closing open position at end of simulation "
                        "@ %.4f", final_price)
            fill = self._execute_sell(
                portfolio, data.index[-1], self.config.symbol, final_price
            )
            if fill is not None:
                # Update the last equity point to reflect the close
                portfolio.record_equity(data.index[-1], {self.config.symbol: final_price})

        equity_curve = portfolio.equity_curve_df()
        final_equity = float(equity_curve["total_equity"].iloc[-1]) \
                       if not equity_curve.empty else self.config.starting_cash
        total_return = (final_equity - self.config.starting_cash) / \
                        self.config.starting_cash

        logger.info("Backtest complete: final_equity=%.2f  return=%.2f%%  "
                    "trades=%d",
                    final_equity, total_return * 100,
                    len(portfolio.trade_history))

        return BacktestResult(
            strategy_name = self.strategy.name,
            symbol        = self.config.symbol,
            config        = self.config,
            equity_curve  = equity_curve,
            trade_history = portfolio.trade_history_df(),
            bars_run      = n_bars,
            signals_log   = signals_log,
            final_equity  = final_equity,
            total_return  = total_return,
            n_trades      = len(portfolio.trade_history),
        )

    # -----------------------------------------------------------------------
    # Pairs backtest (StatArbStrategy)
    # -----------------------------------------------------------------------

    def run_pairs(self, data: pd.DataFrame) -> BacktestResult:
        """
        Pairs mode: data must have 'close_a' and 'close_b' columns.
        Trades asset A only — we BUY A when the spread is too narrow,
        SELL A when the spread converges or widens too far.

        A full implementation would also short B simultaneously (beta-neutral
        hedge). That requires short-selling in Portfolio, which is the
        documented next step. This version trades A directionally, driven
        by the spread signal.
        """
        self.strategy.reset()
        portfolio   = Portfolio(self.config.starting_cash)
        signals_log : list[dict] = []
        n_bars      = len(data)

        logger.info("Starting pairs backtest: strategy=%s  bars=%d",
                    self.strategy.name, n_bars)

        for i in range(n_bars):
            timestamp = data.index[i]

            # Same lookahead-bias prevention as single-asset mode.
            visible_data = data.iloc[: i + 1]
            result       = self.strategy.generate_signal(visible_data)

            price_a = float(data["close_a"].iloc[i])
            current_prices = {
                self.config.symbol  : price_a,
                self.config.symbol_b: float(data["close_b"].iloc[i]),
            }

            # close_spread in metadata means StatArbStrategy wants to exit
            close_spread = result.metadata.get("close_spread", False)

            if result.signal == Signal.BUY and not close_spread:
                fill = self._execute_buy(
                    portfolio, timestamp, self.config.symbol, price_a
                )
                if fill is not None:
                    self.strategy.on_fill(
                        self.config.symbol, "BUY",
                        fill.quantity, fill.fill_price, timestamp
                    )
                    if hasattr(self.strategy, "set_spread_position"):
                        self.strategy.set_spread_position(True, False)
                    signals_log.append({
                        "timestamp": timestamp, "signal": "BUY_SPREAD",
                        "price_a": price_a, "reason": result.reason,
                        "metadata": result.metadata,
                    })

            elif result.signal == Signal.SELL and not close_spread:
                fill = self._execute_sell(
                    portfolio, timestamp, self.config.symbol, price_a
                )
                if fill is not None:
                    self.strategy.on_fill(
                        self.config.symbol, "SELL",
                        fill.quantity, fill.fill_price, timestamp
                    )
                    if hasattr(self.strategy, "set_spread_position"):
                        self.strategy.set_spread_position(False, True)
                    signals_log.append({
                        "timestamp": timestamp, "signal": "SELL_SPREAD",
                        "price_a": price_a, "reason": result.reason,
                        "metadata": result.metadata,
                    })

            elif close_spread and portfolio.is_invested(self.config.symbol):
                fill = self._execute_sell(
                    portfolio, timestamp, self.config.symbol, price_a
                )
                if fill is not None:
                    if hasattr(self.strategy, "set_spread_position"):
                        self.strategy.set_spread_position(False, False)
                    signals_log.append({
                        "timestamp": timestamp, "signal": "CLOSE_SPREAD",
                        "price_a": price_a, "reason": result.reason,
                        "metadata": result.metadata,
                    })

            portfolio.record_equity(timestamp, current_prices)

        # Force close
        if portfolio.is_invested(self.config.symbol):
            final_price = float(data["close_a"].iloc[-1])
            self._execute_sell(
                portfolio, data.index[-1], self.config.symbol, final_price
            )
            portfolio.record_equity(data.index[-1],
                                    {self.config.symbol: final_price})

        equity_curve = portfolio.equity_curve_df()
        final_equity = float(equity_curve["total_equity"].iloc[-1]) \
                       if not equity_curve.empty else self.config.starting_cash
        total_return = (final_equity - self.config.starting_cash) / \
                        self.config.starting_cash

        logger.info("Pairs backtest complete: final_equity=%.2f  return=%.2f%%",
                    final_equity, total_return * 100)

        return BacktestResult(
            strategy_name = self.strategy.name,
            symbol        = f"{self.config.symbol}/{self.config.symbol_b}",
            config        = self.config,
            equity_curve  = equity_curve,
            trade_history = portfolio.trade_history_df(),
            bars_run      = n_bars,
            signals_log   = signals_log,
            final_equity  = final_equity,
            total_return  = total_return,
            n_trades      = len(portfolio.trade_history),
        )

    # -----------------------------------------------------------------------
    # Private helpers
    # -----------------------------------------------------------------------

    def _position_size(self, portfolio: Portfolio, price: float) -> int:
        """
        Fixed fractional sizing: use fraction_of_equity of current total
        equity as notional, divide by price to get integer share count.

        Returns 0 if the resulting trade would be below min_trade_value.
        """
        # Use cash rather than total equity to avoid over-committing on
        # unrealised gains that aren't yet liquid.
        available   = portfolio.cash * self.config.fraction_of_equity
        notional    = available
        shares      = int(notional / price)

        if shares <= 0 or shares * price < self.config.min_trade_value:
            return 0
        return shares

    def _execute_buy(self, portfolio, timestamp, symbol, price):
        """Compute size, call execution model, apply fill. Returns fill or None."""
        shares = self._position_size(portfolio, price)
        if shares == 0:
            logger.debug("BUY skipped: position size 0 at price=%.4f", price)
            return None

        fill = self.exec_model.execute(symbol, OrderSide.BUY, shares, price)
        portfolio.apply_fill(fill, timestamp)

        # Double-check fill was actually accepted (insufficient cash guard)
        if portfolio.is_invested(symbol):
            return fill
        return None

    def _execute_sell(self, portfolio, timestamp, symbol, price):
        """Sell entire open position. Returns fill or None."""
        pos = portfolio.get_position(symbol)
        if pos is None or pos.quantity == 0:
            return None

        fill = self.exec_model.execute(symbol, OrderSide.SELL, pos.quantity, price)
        portfolio.apply_fill(fill, timestamp)
        return fill