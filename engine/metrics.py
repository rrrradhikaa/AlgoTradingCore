"""
engine/metrics.py

Computes every performance number that matters for evaluating a strategy.
Takes a BacktestResult (from backtester.py) and returns a MetricsResult.

Metrics implemented
--------------------
1. Total return          -- (final - initial) / initial
2. CAGR                  -- annualised geometric growth rate
3. Sharpe ratio          -- excess return per unit of total volatility
4. Sortino ratio         -- excess return per unit of DOWNSIDE volatility only
5. Max drawdown          -- largest peak-to-trough equity decline
6. Max drawdown duration -- how many bars the worst drawdown lasted
7. Calmar ratio          -- CAGR / |max_drawdown| (return per unit of worst loss)
8. Volatility            -- annualised standard deviation of returns
9. Win rate              -- fraction of closed trades that were profitable
10. Profit factor        -- gross profit / gross loss across all trades
11. Average trade return -- mean P&L per closed trade
12. Best / worst trade   -- single best and worst realised P&L
13. Value at Risk (95%)  -- 5th percentile of daily returns (parametric)
14. Benchmark comparison -- return and Sharpe vs buy-and-hold

All ratios are annualised assuming `trading_days_per_year` bars per year.
Default 252 (US/Indian equity markets). Change to 365 for crypto.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from engine.backtester import BacktestResult


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TRADING_DAYS = 252      # annualisation factor
RISK_FREE    = 0.065    # 6.5% -- approx RBI repo rate / Indian T-bill yield
                        # Swap for 0.05 for US, 0.0 for simplicity


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class MetricsResult:
    """
    All performance numbers for one backtest run.
    Printed by run_backtest.py, saved to results/performance_reports/.
    """
    strategy_name     : str
    symbol            : str

    # Return metrics
    total_return      : float          # fractional e.g. 0.28 = 28%
    cagr              : float          # annualised geometric return
    annualised_vol    : float          # annualised std of daily returns

    # Risk-adjusted
    sharpe_ratio      : float
    sortino_ratio     : float
    calmar_ratio      : float

    # Drawdown
    max_drawdown      : float          # negative fraction e.g. -0.12 = -12%
    max_drawdown_dur  : int            # bars

    # Trade statistics
    n_trades          : int
    win_rate          : float          # 0–1
    profit_factor     : float          # > 1 is good
    avg_trade_return  : float          # mean realised P&L per trade
    best_trade        : float
    worst_trade       : float

    # Tail risk
    var_95            : float          # 5th percentile daily return

    # Benchmark
    benchmark_return  : Optional[float] = None   # buy-and-hold total return
    benchmark_sharpe  : Optional[float] = None
    alpha             : Optional[float] = None   # strategy return - benchmark return

    # Raw series (for plotting)
    equity_curve      : pd.DataFrame   = field(repr=False, default_factory=pd.DataFrame)
    daily_returns     : pd.Series      = field(repr=False, default_factory=pd.Series)


# ---------------------------------------------------------------------------
# Core calculations (standalone functions so they're testable individually)
# ---------------------------------------------------------------------------

def compute_returns(equity_curve: pd.DataFrame) -> pd.Series:
    """
    Compute period-over-period returns from the equity curve.

    Uses total_equity column. First return is NaN (no previous bar).
    pct_change() = (current - previous) / previous
    """
    return equity_curve["total_equity"].pct_change()


def total_return(equity_curve: pd.DataFrame) -> float:
    """(final equity - initial equity) / initial equity"""
    eq = equity_curve["total_equity"]
    if len(eq) < 2:
        return 0.0
    return float((eq.iloc[-1] - eq.iloc[0]) / eq.iloc[0])


def cagr(equity_curve: pd.DataFrame,
         trading_days: int = TRADING_DAYS) -> float:
    """
    Compound Annual Growth Rate.

    Formula: (final / initial)^(trading_days / n_bars) - 1

    Why geometric not arithmetic: arithmetic averaging (just dividing total
    return by years) overstates growth because it ignores compounding. If
    you lose 50% in year 1 and gain 50% in year 2 the arithmetic mean is 0%
    but your actual account is down 25%. CAGR captures the correct number.
    """
    eq = equity_curve["total_equity"]
    if len(eq) < 2:
        return 0.0
    n_bars = len(eq)
    years  = n_bars / trading_days
    if years <= 0:
        return 0.0
    ratio  = float(eq.iloc[-1] / eq.iloc[0])
    if ratio <= 0:
        return -1.0
    return float(ratio ** (1.0 / years) - 1.0)


def annualised_volatility(returns: pd.Series,
                          trading_days: int = TRADING_DAYS) -> float:
    """
    Annualised standard deviation of returns.

    Formula: std(daily_returns) * sqrt(trading_days)

    The sqrt(T) scaling comes from the square-root-of-time rule: if daily
    returns are i.i.d., variance scales linearly with time, so std (which
    is sqrt(variance)) scales with sqrt(time).
    """
    clean = returns.dropna()
    if len(clean) < 2:
        return 0.0
    return float(clean.std(ddof=1) * math.sqrt(trading_days))


def sharpe_ratio(returns    : pd.Series,
                 risk_free  : float = RISK_FREE,
                 trading_days: int  = TRADING_DAYS) -> float:
    """
    Sharpe ratio: annualised excess return per unit of annualised volatility.

    Formula: (mean_daily_return - daily_risk_free) / std(daily_returns)
             then multiply by sqrt(trading_days) to annualise.

    Equivalently: (annualised_return - risk_free) / annualised_vol

    Why excess return: a strategy that returns 10% when T-bills return 10%
    has added zero value. The risk-free rate is the cost of doing nothing.

    Interpretation:
      < 0   : worse than cash
      0–1   : mediocre
      1–2   : good
      > 2   : excellent (HFT strategies often target > 3)
    """
    clean = returns.dropna()
    if len(clean) < 2:
        return 0.0
    daily_rf  = risk_free / trading_days
    excess    = clean - daily_rf
    vol       = clean.std(ddof=1)
    if vol < 1e-10:
        return 0.0
    return float((excess.mean() / vol) * math.sqrt(trading_days))


def sortino_ratio(returns    : pd.Series,
                  risk_free  : float = RISK_FREE,
                  trading_days: int  = TRADING_DAYS) -> float:
    """
    Sortino ratio: like Sharpe but only penalises DOWNSIDE volatility.

    Formula: (annualised_return - risk_free) / downside_deviation

    downside_deviation = std of returns that are BELOW the risk-free rate
                         (only negative surprises count as risk)

    Why Sortino > Sharpe for asymmetric strategies: a strategy with many
    small gains and occasional large gains looks worse on Sharpe than it
    should, because large upside moves inflate the denominator. Sortino
    fixes this by excluding upside volatility from the risk measure.
    """
    clean    = returns.dropna()
    if len(clean) < 2:
        return 0.0
    daily_rf      = risk_free / trading_days
    downside      = clean[clean < daily_rf] - daily_rf
    if len(downside) == 0:
        return float("inf")   # no downside days at all
    down_std = math.sqrt((downside ** 2).mean())
    if down_std < 1e-10:
        return 0.0
    ann_return = float(clean.mean() * trading_days)
    return float((ann_return - risk_free) / (down_std * math.sqrt(trading_days)))


def max_drawdown(equity_curve: pd.DataFrame) -> tuple[float, int]:
    """
    Maximum drawdown and its duration in bars.

    Drawdown at bar t = (equity[t] - running_max[t]) / running_max[t]
    Max drawdown      = min of all drawdown values (most negative)
    Duration          = length of the longest drawdown period (peak to recovery)

    Why it matters: Sharpe tells you return-per-unit-risk on average.
    Max drawdown tells you the worst single thing that happened. A strategy
    with Sharpe 2.0 and -60% max drawdown is psychologically unrunnable --
    no fund manager holds through -60% without getting redemptions.
    """
    eq    = equity_curve["total_equity"]
    if len(eq) < 2:
        return 0.0, 0

    peak      = eq.cummax()
    drawdown  = (eq - peak) / peak
    max_dd    = float(drawdown.min())

    # Duration: longest stretch where equity is below its previous peak
    in_dd     = (drawdown < 0).astype(int)
    # Count consecutive bars in drawdown
    max_dur   = 0
    current   = 0
    for val in in_dd:
        if val:
            current += 1
            max_dur  = max(max_dur, current)
        else:
            current  = 0

    return max_dd, max_dur


def calmar_ratio(equity_curve: pd.DataFrame,
                 trading_days: int = TRADING_DAYS) -> float:
    """
    Calmar = CAGR / |max_drawdown|

    Answers: for every 1% of worst-case loss I'm exposed to, how much
    annual return am I getting? Higher is better. Typical good strategies: 1–3.
    """
    ann   = cagr(equity_curve, trading_days)
    dd, _ = max_drawdown(equity_curve)
    if abs(dd) < 1e-10:
        return 0.0
    return float(ann / abs(dd))


def value_at_risk(returns: pd.Series, confidence: float = 0.95) -> float:
    """
    Parametric VaR at `confidence` level.

    Interpretation: with 95% confidence, the strategy will NOT lose more
    than |VaR| in a single day.

    Formula: mean - z * std  where z = 1.645 for 95% (one-tailed normal)

    Returns a negative number (it IS a loss).
    """
    clean = returns.dropna()
    if len(clean) < 2:
        return 0.0
    z = 1.6449    # scipy.stats.norm.ppf(0.95) without importing scipy
    return float(clean.mean() - z * clean.std(ddof=1))


def trade_statistics(trade_history: pd.DataFrame) -> dict:
    """
    Win rate, profit factor, average/best/worst trade from trade_history_df().
    Only looks at SELL rows (realised P&L is only on closes).
    """
    empty = {
        "win_rate"        : 0.0,
        "profit_factor"   : 0.0,
        "avg_trade_return": 0.0,
        "best_trade"      : 0.0,
        "worst_trade"     : 0.0,
    }
    if trade_history is None or trade_history.empty:
        return empty

    sells = trade_history[trade_history["side"] == "SELL"]
    if sells.empty:
        return empty

    pnl        = sells["realised_pnl"]
    winners    = pnl[pnl > 0]
    losers     = pnl[pnl < 0]
    win_rate   = len(winners) / len(pnl) if len(pnl) > 0 else 0.0
    gross_win  = float(winners.sum()) if len(winners) > 0 else 0.0
    gross_loss = float(abs(losers.sum())) if len(losers) > 0 else 0.0
    pf         = (gross_win / gross_loss) if gross_loss > 1e-10 else float("inf")

    return {
        "win_rate"        : float(win_rate),
        "profit_factor"   : float(pf),
        "avg_trade_return": float(pnl.mean()),
        "best_trade"      : float(pnl.max()),
        "worst_trade"     : float(pnl.min()),
    }


def benchmark_metrics(equity_curve : pd.DataFrame,
                      asset_returns: pd.Series,
                      risk_free    : float = RISK_FREE,
                      trading_days : int   = TRADING_DAYS
                      ) -> dict:
    """
    Buy-and-hold comparison.

    asset_returns: the close-price pct_change() series for the underlying
    asset (from data_loader output, column 'returns').

    Aligns on the equity_curve's index so the comparison covers the same
    period as the backtest.
    """
    aligned = asset_returns.reindex(equity_curve.index).dropna()
    if len(aligned) < 2:
        return {"benchmark_return": None,
                "benchmark_sharpe": None,
                "alpha"           : None}

    # Reconstruct benchmark equity curve from returns
    bm_equity = (1 + aligned).cumprod()
    bm_return = float(bm_equity.iloc[-1] - 1.0)
    bm_sharpe = sharpe_ratio(aligned, risk_free, trading_days)
    strat_ret = total_return(equity_curve)
    alpha     = strat_ret - bm_return

    return {
        "benchmark_return": bm_return,
        "benchmark_sharpe": bm_sharpe,
        "alpha"           : alpha,
    }


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def compute(result       : BacktestResult,
            asset_returns: Optional[pd.Series] = None,
            risk_free    : float = RISK_FREE,
            trading_days : int   = TRADING_DAYS) -> MetricsResult:
    """
    Compute all metrics for a completed backtest.

    Parameters
    ----------
    result        : BacktestResult    from Backtester.run()
    asset_returns : pd.Series | None  close pct_change for buy-and-hold comparison
                                      pass None to skip benchmark
    risk_free     : float             annual risk-free rate (default RISK_FREE)
    trading_days  : int               bars per year (default 252)

    Returns
    -------
    MetricsResult
    """
    ec      = result.equity_curve
    returns = compute_returns(ec)

    dd, dd_dur = max_drawdown(ec)
    trade_stats = trade_statistics(
        result.trade_history if not result.trade_history.empty else None
    )

    bm = {"benchmark_return": None, "benchmark_sharpe": None, "alpha": None}
    if asset_returns is not None:
        bm = benchmark_metrics(ec, asset_returns, risk_free, trading_days)

    return MetricsResult(
        strategy_name    = result.strategy_name,
        symbol           = result.symbol,
        total_return     = total_return(ec),
        cagr             = cagr(ec, trading_days),
        annualised_vol   = annualised_volatility(returns, trading_days),
        sharpe_ratio     = sharpe_ratio(returns, risk_free, trading_days),
        sortino_ratio    = sortino_ratio(returns, risk_free, trading_days),
        calmar_ratio     = calmar_ratio(ec, trading_days),
        max_drawdown     = dd,
        max_drawdown_dur = dd_dur,
        n_trades         = result.n_trades,
        win_rate         = trade_stats["win_rate"],
        profit_factor    = trade_stats["profit_factor"],
        avg_trade_return = trade_stats["avg_trade_return"],
        best_trade       = trade_stats["best_trade"],
        worst_trade      = trade_stats["worst_trade"],
        var_95           = value_at_risk(returns),
        benchmark_return = bm["benchmark_return"],
        benchmark_sharpe = bm["benchmark_sharpe"],
        alpha            = bm["alpha"],
        equity_curve     = ec,
        daily_returns    = returns,
    )


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def report(m: MetricsResult, show_benchmark: bool = True) -> str:
    """
    Human-readable performance report. Written to results/performance_reports/
    and printed by run_backtest.py.
    """
    def pct(x):  return f"{x*100:+.2f}%" if x is not None else "N/A"
    def f2(x):   return f"{x:.4f}"       if x is not None else "N/A"
    def f2p(x):  return f"{x:.2f}"       if x is not None else "N/A"

    lines = [
        "=" * 56,
        f"  {m.strategy_name}",
        f"  Symbol: {m.symbol}",
        "=" * 56,
        "",
        "── Return ─────────────────────────────────────────────",
        f"  Total return      : {pct(m.total_return)}",
        f"  CAGR              : {pct(m.cagr)}",
        f"  Annualised vol    : {pct(m.annualised_vol)}",
        "",
        "── Risk-adjusted ──────────────────────────────────────",
        f"  Sharpe ratio      : {f2(m.sharpe_ratio)}",
        f"  Sortino ratio     : {f2(m.sortino_ratio)}",
        f"  Calmar ratio      : {f2(m.calmar_ratio)}",
        "",
        "── Drawdown ────────────────────────────────────────────",
        f"  Max drawdown      : {pct(m.max_drawdown)}",
        f"  Max DD duration   : {m.max_drawdown_dur} bars",
        "",
        "── Tail risk ───────────────────────────────────────────",
        f"  VaR (95%, 1-day)  : {pct(m.var_95)}",
        "",
        "── Trades ──────────────────────────────────────────────",
        f"  N trades          : {m.n_trades}",
        f"  Win rate          : {pct(m.win_rate)}",
        f"  Profit factor     : {f2p(m.profit_factor)}",
        f"  Avg trade P&L     : {f2p(m.avg_trade_return)}",
        f"  Best trade P&L    : {f2p(m.best_trade)}",
        f"  Worst trade P&L   : {f2p(m.worst_trade)}",
    ]

    if show_benchmark and m.benchmark_return is not None:
        lines += [
            "",
            "── vs Buy & Hold ───────────────────────────────────────",
            f"  Benchmark return  : {pct(m.benchmark_return)}",
            f"  Benchmark Sharpe  : {f2(m.benchmark_sharpe)}",
            f"  Alpha             : {pct(m.alpha)}",
        ]

    lines.append("=" * 56)
    return "\n".join(lines)


def to_dict(m: MetricsResult) -> dict:
    """Flat dict for saving to CSV / JSON."""
    return {
        "strategy"         : m.strategy_name,
        "symbol"           : m.symbol,
        "total_return"     : m.total_return,
        "cagr"             : m.cagr,
        "annualised_vol"   : m.annualised_vol,
        "sharpe_ratio"     : m.sharpe_ratio,
        "sortino_ratio"    : m.sortino_ratio,
        "calmar_ratio"     : m.calmar_ratio,
        "max_drawdown"     : m.max_drawdown,
        "max_dd_duration"  : m.max_drawdown_dur,
        "n_trades"         : m.n_trades,
        "win_rate"         : m.win_rate,
        "profit_factor"    : m.profit_factor,
        "avg_trade_return" : m.avg_trade_return,
        "best_trade"       : m.best_trade,
        "worst_trade"      : m.worst_trade,
        "var_95"           : m.var_95,
        "benchmark_return" : m.benchmark_return,
        "benchmark_sharpe" : m.benchmark_sharpe,
        "alpha"            : m.alpha,
    }