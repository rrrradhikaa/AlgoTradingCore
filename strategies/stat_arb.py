"""
strategies/stat_arb.py

Statistical Arbitrage -- Pairs Trading via Cointegration.

This is the most statistically rigorous of the three strategies. Unlike
momentum or mean reversion on a single asset, stat arb trades a SPREAD
between two assets that historically move together. The spread, not the
individual prices, is what we expect to be stationary (mean-reverting).

The full pipeline
-----------------

Step 1: Cointegration test (run once at warm-up end)
    Use the Engle-Granger two-step method:
    a) Regress asset A's price on asset B's price → get hedge ratio β
    b) Compute spread = price_A - β * price_B
    c) Run ADF (Augmented Dickey-Fuller) test on the spread
    d) If ADF p-value < significance level (default 0.05), the spread is
       stationary -- it mean-reverts. We can trade it.

Step 2: Hurst exponent (secondary confirmation)
    Measures whether a time series is mean-reverting (H < 0.5), random
    walk (H ≈ 0.5), or trending (H > 0.5). We use it as a sanity check
    after the ADF test, not as the primary gate.

Step 3: Z-score on the spread (same as mean_reversion.py but on the spread)
    z = (spread - spread_mean) / spread_std
    Large positive z → spread too wide → sell A, buy  B (expect convergence)
    Large negative z → spread too narrow → buy A,  sell B

Step 4: Re-test cointegration periodically
    Cointegration breaks down. We re-run the ADF test every `retest_freq`
    bars and stop trading if the pair is no longer cointegrated.

Parameters
----------
warm_up_bars    : int     bars needed before first cointegration test (100)
entry_z         : float   z-score to open spread trade (2.0)
exit_z          : float   z-score to close spread trade (0.5)
adf_pvalue      : float   significance level for ADF test (0.05)
hurst_threshold : float   max H exponent to confirm mean-reversion (0.45)
retest_freq     : int     bars between cointegration re-tests (63 ≈ 1 quarter)

Important: this strategy operates on TWO columns in the DataFrame.
The backtester must provide a DataFrame with columns named
'close_a' and 'close_b' (the two asset prices, aligned by timestamp).
This is what load_pair() in data_loader.py is designed to produce.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
import pandas as pd
from statsmodels.regression.linear_model import OLS
from statsmodels.tools import add_constant
from statsmodels.tsa.stattools import adfuller

from strategies.base_strategy import BaseStrategy, Signal, StrategyResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Hurst exponent via rescaled range (R/S) analysis
# ---------------------------------------------------------------------------

def hurst_exponent(series: np.ndarray, min_lags: int = 2,
                   max_lags: int = 20) -> float:
    """
    Estimate the Hurst exponent using the variance-of-lags method.
    Faster than R/S analysis and sufficient for strategy filtering.

    H < 0.5  → mean-reverting (what we want for pairs trading)
    H ≈ 0.5  → random walk
    H > 0.5  → trending
    """
    lags = range(min_lags, min(max_lags, len(series) // 2))
    tau  = []
    for lag in lags:
        diff = np.subtract(series[lag:], series[:-lag])
        tau.append(np.std(diff))   # std(diff) ~ lag^H directly; no sqrt

    if len(tau) < 2 or any(t == 0 for t in tau):
        return 0.5   # fallback: indistinguishable from random walk

    # H = slope of log(std) vs log(lag)
    log_lags = np.log(list(lags))
    log_tau  = np.log(tau)
    poly     = np.polyfit(log_lags, log_tau, 1)
    return float(poly[0])


# ---------------------------------------------------------------------------
# Cointegration result (computed once, reused until next retest)
# ---------------------------------------------------------------------------

@dataclass
class CointResult:
    is_cointegrated : bool
    hedge_ratio     : float   # β: how many units of B to short per unit of A
    adf_pvalue      : float
    hurst           : float
    spread_mean     : float
    spread_std      : float
    computed_at_bar : int


# ---------------------------------------------------------------------------
# Strategy
# ---------------------------------------------------------------------------

class StatArbStrategy(BaseStrategy):

    def __init__(self,
                 warm_up_bars   : int   = 100,
                 entry_z        : float = 2.0,
                 exit_z         : float = 0.5,
                 adf_pvalue     : float = 0.05,
                 hurst_threshold: float = 0.45,
                 retest_freq    : int   = 63) -> None:

        super().__init__(name=(
            f"StatArb(entry_z={entry_z},exit_z={exit_z},"
            f"adf_p={adf_pvalue},H<{hurst_threshold})"
        ))
        self.warm_up_bars    = warm_up_bars
        self.entry_z         = entry_z
        self.exit_z          = exit_z
        self.adf_pvalue      = adf_pvalue
        self.hurst_threshold = hurst_threshold
        self.retest_freq     = retest_freq

        self._coint      : Optional[CointResult] = None
        self._in_long_spread  = False  # long A, short B
        self._in_short_spread = False  # short A, long B

    # -----------------------------------------------------------------------
    # Core
    # -----------------------------------------------------------------------

    def generate_signal(self, data: pd.DataFrame) -> StrategyResult:
        """
        data must contain columns 'close_a' and 'close_b'.
        """
        if "close_a" not in data.columns or "close_b" not in data.columns:
            raise ValueError(
                "StatArbStrategy requires DataFrame columns 'close_a' and "
                "'close_b'. Use data_loader.load_pair() and rename columns "
                "before passing to the backtester."
            )

        n = len(data)

        # ── Warm-up ─────────────────────────────────────────────────────────
        if n < self.warm_up_bars:
            return StrategyResult(
                signal=Signal.HOLD,
                reason=f"warming up ({n}/{self.warm_up_bars} bars)"
            )

        # ── (Re-)compute cointegration ───────────────────────────────────────
        needs_retest = (
            self._coint is None or
            (n - self._coint.computed_at_bar) >= self.retest_freq
        )
        if needs_retest:
            self._coint = self._test_cointegration(data, n)
            logger.info(
                "Cointegration test at bar %d: cointegrated=%s "
                "adf_p=%.4f hedge_ratio=%.4f hurst=%.3f",
                n, self._coint.is_cointegrated,
                self._coint.adf_pvalue, self._coint.hedge_ratio,
                self._coint.hurst
            )

        if not self._coint.is_cointegrated:
            # If we were in a trade, exit it -- the statistical basis is gone.
            if self._in_long_spread or self._in_short_spread:
                return StrategyResult(
                    signal=Signal.SELL,
                    reason="cointegration broken -- exiting spread position",
                    metadata={"adf_pvalue": self._coint.adf_pvalue,
                              "hurst": self._coint.hurst}
                )
            return StrategyResult(
                signal=Signal.HOLD,
                reason=(f"pair not cointegrated "
                        f"(adf_p={self._coint.adf_pvalue:.4f} > "
                        f"{self.adf_pvalue}, hurst={self._coint.hurst:.3f})"),
            )

        # ── Compute current spread z-score ──────────────────────────────────
        price_a = data["close_a"].iloc[-1]
        price_b = data["close_b"].iloc[-1]
        spread  = price_a - self._coint.hedge_ratio * price_b
        z_score = (spread - self._coint.spread_mean) / self._coint.spread_std

        meta = {
            "z_score"     : round(float(z_score), 4),
            "spread"      : round(float(spread), 4),
            "spread_mean" : round(float(self._coint.spread_mean), 4),
            "spread_std"  : round(float(self._coint.spread_std),  4),
            "hedge_ratio" : round(float(self._coint.hedge_ratio), 4),
            "adf_pvalue"  : round(float(self._coint.adf_pvalue),  4),
            "hurst"       : round(float(self._coint.hurst),       4),
            "price_a"     : round(float(price_a), 4),
            "price_b"     : round(float(price_b), 4),
        }

        # ── Entry: spread too wide (z >> 0) → sell A, buy B ─────────────────
        if z_score >= self.entry_z and not self._in_short_spread:
            return StrategyResult(
                signal    = Signal.SELL,   # primary signal: SELL A (buy B
                reason    = (              # handled by backtester separately)
                    f"spread z={z_score:.2f} ≥ {self.entry_z} "
                    f"(spread={spread:.2f}, mean={self._coint.spread_mean:.2f}). "
                    f"Sell A, Buy B."
                ),
                confidence = min(1.0, abs(z_score) / (self.entry_z * 2)),
                metadata   = meta,
            )

        # ── Entry: spread too narrow (z << 0) → buy A, sell B ───────────────
        if z_score <= -self.entry_z and not self._in_long_spread:
            return StrategyResult(
                signal    = Signal.BUY,
                reason    = (
                    f"spread z={z_score:.2f} ≤ -{self.entry_z} "
                    f"(spread={spread:.2f}, mean={self._coint.spread_mean:.2f}). "
                    f"Buy A, Sell B."
                ),
                confidence = min(1.0, abs(z_score) / (self.entry_z * 2)),
                metadata   = meta,
            )

        # ── Exit: spread has converged toward mean ───────────────────────────
        in_any_trade = self._in_long_spread or self._in_short_spread
        if in_any_trade and abs(z_score) <= self.exit_z:
            return StrategyResult(
                signal   = Signal.HOLD,    # special: HOLD means "close both legs"
                reason   = (               # backtester reads metadata["close_spread"]
                    f"spread converged: z={z_score:.2f} ≤ {self.exit_z}. "
                    f"Close spread."
                ),
                metadata = {**meta, "close_spread": True},
            )

        return StrategyResult(
            signal   = Signal.HOLD,
            reason   = f"z={z_score:.4f} within band",
            metadata = meta,
        )

    # -----------------------------------------------------------------------
    # Cointegration testing
    # -----------------------------------------------------------------------

    def _test_cointegration(self, data: pd.DataFrame,
                            current_bar: int) -> CointResult:
        """
        Engle-Granger two-step cointegration test on the lookback window.

        Step 1: OLS regression  price_A = α + β * price_B + ε
        Step 2: ADF test on residuals ε (the spread)
        Step 3: Hurst exponent on spread for secondary confirmation
        """
        lookback = min(current_bar, max(self.warm_up_bars, 252))
        price_a  = data["close_a"].iloc[-lookback:].values
        price_b  = data["close_b"].iloc[-lookback:].values

        # Step 1: estimate hedge ratio via OLS
        X = add_constant(price_b)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model  = OLS(price_a, X).fit()

        hedge_ratio = float(model.params[1])
        spread      = price_a - hedge_ratio * price_b

        # Step 2: ADF test on spread
        # Null hypothesis: spread has a unit root (non-stationary)
        # Reject null (low p-value) → spread is stationary → tradeable
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            adf_result = adfuller(spread, autolag="AIC")

        adf_pvalue = float(adf_result[1])

        # Step 3: Hurst exponent
        hurst = hurst_exponent(spread)

        # Both gates must pass
        is_cointegrated = (
            adf_pvalue   < self.adf_pvalue and
            hurst        < self.hurst_threshold
        )

        spread_mean = float(np.mean(spread))
        spread_std  = float(np.std(spread, ddof=1))
        if spread_std < 1e-8:
            is_cointegrated = False  # degenerate spread

        return CointResult(
            is_cointegrated = is_cointegrated,
            hedge_ratio     = hedge_ratio,
            adf_pvalue      = adf_pvalue,
            hurst           = hurst,
            spread_mean     = spread_mean,
            spread_std      = spread_std,
            computed_at_bar = current_bar,
        )

    # -----------------------------------------------------------------------
    # State management
    # -----------------------------------------------------------------------

    def on_fill(self, symbol: str, side: str, quantity: int,
                fill_price: float, timestamp: pd.Timestamp) -> None:
        # The backtester notifies us of each leg separately.
        # We track spread-level position using signal metadata.
        # The flags are updated via set_spread_position() from the backtester.
        pass

    def set_spread_position(self, long_spread: bool, short_spread: bool) -> None:
        """Called by the backtester after both legs of a spread are filled."""
        self._in_long_spread  = long_spread
        self._in_short_spread = short_spread

    def reset(self) -> None:
        self._coint           = None
        self._in_long_spread  = False
        self._in_short_spread = False