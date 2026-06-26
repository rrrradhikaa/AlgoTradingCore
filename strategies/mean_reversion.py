"""
strategies/mean_reversion.py

Bollinger Bands + Z-score mean reversion strategy.

Logic
-----
The z-score measures how many standard deviations the current price is from
its rolling mean:

    z = (price - rolling_mean) / rolling_std

When z is very negative the price is unusually cheap relative to its recent
history -- bet it reverts upward → BUY
When z is very positive the price is unusually expensive → SELL (exit)

Bollinger Bands provide the visual equivalent: upper band = mean + k*std,
lower band = mean - k*std. A touch of the lower band is a BUY candidate.

Entry/exit thresholds
---------------------
entry_z  : |z| above which we act         (default 2.0 -- the ±2σ band)
exit_z   : |z| below which we close       (default 0.5 -- near the mean)

Why these defaults: ±2σ encloses ~95% of a normal distribution, so a
breach is statistically unusual. 0.5σ exit gives the reversion room to run
while locking in most of the expected move.

Why mean reversion works (when it does)
-----------------------------------------
Equity prices for single stocks aren't purely random -- earnings, analyst
coverage, and index rebalancing create prices that oscillate around a moving
fair value. Mean reversion captures short-term over/under-reaction. It fails
during structural breaks (regime changes, earnings surprises, macro shocks).

Parameters
----------
window   : int    rolling window for mean and std (default 20 bars)
entry_z  : float  z-score threshold to open position (default 2.0)
exit_z   : float  z-score threshold to close position (default 0.5)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, Signal, StrategyResult


class MeanReversionStrategy(BaseStrategy):

    def __init__(self,
                 window : int   = 20,
                 entry_z: float = 2.0,
                 exit_z : float = 0.5) -> None:
        if entry_z <= exit_z:
            raise ValueError(
                f"entry_z ({entry_z}) must be greater than exit_z ({exit_z})"
            )
        if window < 5:
            raise ValueError(f"window must be >= 5, got {window}")

        super().__init__(name=f"MeanReversion(w={window},ez={entry_z},xz={exit_z})")
        self.window  = window
        self.entry_z = entry_z
        self.exit_z  = exit_z

        self._in_long  = False  # currently holding a long position
        self._in_short = False  # currently holding a short position
                                # (short not yet implemented in Portfolio,
                                #  but the flag is here for completeness)

    # -----------------------------------------------------------------------
    # Core
    # -----------------------------------------------------------------------

    def generate_signal(self, data: pd.DataFrame) -> StrategyResult:
        # Need at least window + 1 bars to compute rolling stats and have
        # a previous bar to compare against.
        if len(data) < self.window + 1:
            return StrategyResult(
                signal=Signal.HOLD,
                reason=f"warming up ({len(data)}/{self.window + 1} bars)"
            )

        close = data["close"]

        # Rolling stats computed over the last `window` bars.
        rolling_mean = close.iloc[-self.window:].mean()
        rolling_std  = close.iloc[-self.window:].std(ddof=1)

        # Guard against degenerate flat price series (std ~= 0).
        if rolling_std < 1e-8:
            return StrategyResult(
                signal=Signal.HOLD,
                reason="rolling_std near zero -- flat price series"
            )

        current_price = close.iloc[-1]
        z_score = (current_price - rolling_mean) / rolling_std

        # Bollinger Band values (informational -- useful in notebooks)
        upper_band = rolling_mean + self.entry_z * rolling_std
        lower_band = rolling_mean - self.entry_z * rolling_std

        meta = {
            "z_score"     : round(float(z_score), 4),
            "rolling_mean": round(float(rolling_mean), 4),
            "rolling_std" : round(float(rolling_std),  4),
            "upper_band"  : round(float(upper_band),   4),
            "lower_band"  : round(float(lower_band),   4),
            "price"       : round(float(current_price), 4),
        }

        # ── Entry signals ───────────────────────────────────────────────────
        # Price too far below mean → expect reversion upward → BUY
        if z_score <= -self.entry_z and not self._in_long:
            # confidence: 0.5 at exactly entry_z, scaling toward 1.0 as z
            # grows more extreme. This gives the backtester a meaningful
            # gradient to use for position sizing later.
            raw_conf = 0.5 + 0.5 * (abs(z_score) - self.entry_z) / self.entry_z
            return StrategyResult(
                signal   = Signal.BUY,
                reason   = (f"price {current_price:.2f} is {z_score:.2f}σ "
                            f"below mean {rolling_mean:.2f} "
                            f"(lower band={lower_band:.2f})"),
                confidence = min(1.0, raw_conf),
                metadata   = meta,
            )

        # ── Exit signals ────────────────────────────────────────────────────
        # Price has reverted back toward the mean → take profit → SELL
        if self._in_long and abs(z_score) <= self.exit_z:
            return StrategyResult(
                signal   = Signal.SELL,
                reason   = (f"price {current_price:.2f} reverted to "
                            f"{z_score:.2f}σ (exit threshold={self.exit_z}σ)"),
                metadata = meta,
            )

        # ── Stop-loss: price kept falling despite BUY (z worse than -3) ────
        # Exit the position to prevent runaway losses.
        if self._in_long and z_score <= -(self.entry_z + 1.0):
            return StrategyResult(
                signal   = Signal.SELL,
                reason   = (f"stop-loss triggered: z={z_score:.2f} "
                            f"(threshold={-(self.entry_z + 1.0):.2f})"),
                metadata = meta,
            )

        return StrategyResult(
            signal   = Signal.HOLD,
            reason   = f"z={z_score:.4f} within normal band",
            metadata = meta,
        )

    # -----------------------------------------------------------------------
    # State management
    # -----------------------------------------------------------------------

    def on_fill(self, symbol: str, side: str, quantity: int,
                fill_price: float, timestamp: pd.Timestamp) -> None:
        if side == "BUY":
            self._in_long  = True
            self._in_short = False
        elif side == "SELL":
            self._in_long  = False

    def reset(self) -> None:
        self._in_long  = False
        self._in_short = False