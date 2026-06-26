"""
strategies/momentum.py

Moving Average Crossover -- the canonical momentum strategy.

Logic
-----
Compute a short-term and a long-term simple moving average of closing prices.

  short_ma > long_ma  → price is trending UP   → BUY signal
  short_ma < long_ma  → price is trending DOWN  → SELL signal
  Otherwise           → HOLD

The "crossover" is the bar where the relationship flips. We only signal on
the crossover bar itself (the state change), not on every bar where one MA
is above the other -- that would generate a BUY signal every single day of
an uptrend, which is not useful.

Why momentum works (when it does)
-----------------------------------
Markets trend because information diffuses slowly. Not every participant sees
a fundamental catalyst at the same time -- institutions accumulate positions
gradually, which creates sustained directional moves. Momentum captures the
tail of those moves. It fails in choppy, mean-reverting markets.

Parameters
----------
short_window : int   bars in the short moving average (default 10)
long_window  : int   bars in the long  moving average (default 50)

Position logic enforced here
-----------------------------
The strategy tracks whether it's currently in a long position. It only
generates BUY when flat, only generates SELL when long. This prevents
double-buying and redundant sells.
"""

from __future__ import annotations

import pandas as pd

from strategies.base_strategy import BaseStrategy, Signal, StrategyResult


class MomentumStrategy(BaseStrategy):

    def __init__(self,
                 short_window: int = 10,
                 long_window : int = 50) -> None:
        if short_window >= long_window:
            raise ValueError(
                f"short_window ({short_window}) must be less than "
                f"long_window ({long_window})"
            )
        super().__init__(name=f"Momentum(s={short_window},l={long_window})")
        self.short_window = short_window
        self.long_window  = long_window
        self._in_position = False   # True when we hold a long position

    # -----------------------------------------------------------------------
    # Core
    # -----------------------------------------------------------------------

    def generate_signal(self, data: pd.DataFrame) -> StrategyResult:
        # Not enough bars yet to compute the long MA -- warm-up period.
        if len(data) < self.long_window + 1:
            return StrategyResult(
                signal=Signal.HOLD,
                reason=f"warming up ({len(data)}/{self.long_window + 1} bars)"
            )

        close = data["close"]

        # Current and previous bar values of both MAs.
        short_ma_now  = close.iloc[-self.short_window:].mean()
        short_ma_prev = close.iloc[-self.short_window - 1:-1].mean()
        long_ma_now   = close.iloc[-self.long_window:].mean()
        long_ma_prev  = close.iloc[-self.long_window - 1:-1].mean()

        # Detect crossover: was the short MA below the long MA last bar,
        # and is it now above? (Golden cross)
        golden_cross = (short_ma_prev <= long_ma_prev) and \
                       (short_ma_now   > long_ma_now)

        # Death cross: short MA crosses below long MA.
        death_cross  = (short_ma_prev >= long_ma_prev) and \
                       (short_ma_now   < long_ma_now)

        meta = {
            "short_ma"     : round(short_ma_now, 4),
            "long_ma"      : round(long_ma_now,  4),
            "short_ma_prev": round(short_ma_prev, 4),
            "long_ma_prev" : round(long_ma_prev,  4),
        }

        if golden_cross and not self._in_position:
            return StrategyResult(
                signal    = Signal.BUY,
                reason    = (f"golden cross: short_ma {short_ma_prev:.2f} → "
                             f"{short_ma_now:.2f} crossed above long_ma "
                             f"{long_ma_prev:.2f} → {long_ma_now:.2f}"),
                metadata  = meta,
            )

        if death_cross and self._in_position:
            return StrategyResult(
                signal    = Signal.SELL,
                reason    = (f"death cross: short_ma {short_ma_prev:.2f} → "
                             f"{short_ma_now:.2f} crossed below long_ma "
                             f"{long_ma_prev:.2f} → {long_ma_now:.2f}"),
                metadata  = meta,
            )

        return StrategyResult(
            signal  = Signal.HOLD,
            reason  = (f"no crossover | short_ma={short_ma_now:.2f} "
                       f"long_ma={long_ma_now:.2f}"),
            metadata= meta,
        )

    # -----------------------------------------------------------------------
    # State management
    # -----------------------------------------------------------------------

    def on_fill(self, symbol: str, side: str, quantity: int,
                fill_price: float, timestamp: pd.Timestamp) -> None:
        if side == "BUY":
            self._in_position = True
        elif side == "SELL":
            self._in_position = False

    def reset(self) -> None:
        self._in_position = False