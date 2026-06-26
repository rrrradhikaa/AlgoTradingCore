"""
strategies/base_strategy.py

The abstract base class every strategy must implement.

Why this exists
---------------
The backtester calls exactly one method: generate_signal(). It doesn't know
or care whether the strategy is momentum, mean-reversion, or stat-arb. This
lets you run all three strategies through the same backtester loop without
any if/else branching -- you swap the strategy object, everything else stays
the same. This is the Strategy pattern from software design applied to quant.

Contract every subclass must honour
-------------------------------------
1. generate_signal() receives ONLY data up to and including the current bar.
   It must never look at future bars. The backtester enforces this by slicing
   before calling, but the strategy must not cache or store references to the
   full DataFrame.

2. generate_signal() must return a Signal object, never raise on normal data.
   If the strategy doesn't have enough data yet (e.g. the first 50 bars of a
   50-bar moving average window), it returns Signal.HOLD -- not an exception.

3. on_fill() is called after every trade so the strategy can update internal
   state (e.g. tracking whether it's currently in a position). If a strategy
   doesn't need this, it inherits the default no-op.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional

import pandas as pd


class Signal(Enum):
    BUY  = auto()
    SELL = auto()
    HOLD = auto()


@dataclass
class StrategyResult:
    """
    What generate_signal() returns. A bare Signal enum would work, but
    carrying the reason alongside the signal means the backtester can log
    why every trade was triggered -- invaluable for debugging strategies.
    """
    signal    : Signal
    reason    : str  = ""        # human-readable explanation
    confidence: float = 1.0      # 0–1, reserved for position-sizing later
    metadata  : dict  = field(default_factory=dict)  # strategy-specific extras

    def __repr__(self) -> str:
        return f"<StrategyResult {self.signal.name} | {self.reason}>"


class BaseStrategy(ABC):
    """
    Abstract base. Subclass this, implement generate_signal(), optionally
    override on_fill() and reset().
    """

    def __init__(self, name: str) -> None:
        self.name = name

    @abstractmethod
    def generate_signal(self, data: pd.DataFrame) -> StrategyResult:
        """
        Given all data up to and including the current bar, return a signal.

        Parameters
        ----------
        data : pd.DataFrame
            OHLCV + derived columns (returns, log_return, typical_price)
            for all bars from the start of the simulation up to and including
            the current bar. NEVER contains future data.
            Index: DatetimeIndex (timestamp)
            Guaranteed columns: open, high, low, close, volume, returns

        Returns
        -------
        StrategyResult  -- never raises, returns HOLD if uncertain
        """
        ...

    def on_fill(self, symbol: str, side: str, quantity: int,
                fill_price: float, timestamp: pd.Timestamp) -> None:
        """
        Called by the backtester after every successful fill.
        Override to track position state inside the strategy.
        Default: no-op.
        """

    def reset(self) -> None:
        """
        Reset any internal state. Called before each backtest run so the
        same strategy object can be reused across parameter sweeps without
        stale state leaking between runs.
        Default: no-op (override if strategy holds state).
        """

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} name={self.name!r}>"