"""
engine/data_loader.py

Responsible for one thing: given a ticker, date range, and interval, return a
clean pandas DataFrame that every downstream consumer (backtester, strategy,
notebooks) can trust without doing their own cleaning.

Design rules enforced here
--------------------------
1. Raw data is always saved before any cleaning -- you can always re-derive
   processed from raw, but you cannot un-corrupt raw data you overwrote.
2. This module never modifies a DataFrame in place on a variable the caller
   also holds. All transformations return new objects.
3. Every public function is fully type-annotated so the IDE catches contract
   violations before runtime does.
4. Cleaning decisions are documented in the function that makes them, not in
   a separate wiki page that falls out of date.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Paths -- single source of truth so nothing in the codebase hardcodes a
# directory string.
# ---------------------------------------------------------------------------
_PROJECT_ROOT  = Path(__file__).resolve().parent.parent
RAW_DIR        = _PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR  = _PROJECT_ROOT / "data" / "processed"

RAW_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# DataConfig -- a typed config object beats a growing kwargs list.
# Every caller says exactly what they want; defaults are visible here, not
# buried inside a function body.
# ---------------------------------------------------------------------------
@dataclass
class DataConfig:
    ticker:     str
    start:      str                  # "YYYY-MM-DD"
    end:        str                  # "YYYY-MM-DD"
    interval:   str         = "1d"   # yfinance interval string: 1d, 1h, 15m …
    forward_fill_limit: int = 5      # max consecutive NaNs to forward-fill
    min_rows:   int         = 30     # raise if fewer rows survive cleaning
    # Columns we guarantee will exist in the output DataFrame.
    required_columns: list[str] = field(default_factory=lambda: [
        "open", "high", "low", "close", "volume"
    ])


# ---------------------------------------------------------------------------
# LoadResult -- return a typed object rather than a bare DataFrame so the
# caller always has provenance metadata attached to the data it received.
# ---------------------------------------------------------------------------
@dataclass
class LoadResult:
    df:           pd.DataFrame
    ticker:       str
    start:        str
    end:          str
    interval:     str
    rows_raw:     int          # rows before cleaning
    rows_clean:   int          # rows after cleaning
    gaps_filled:  int          # NaN cells that were forward-filled
    rows_dropped: int          # rows removed because fill limit was exceeded


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _raw_path(cfg: DataConfig) -> Path:
    """Deterministic filename so the same request always hits the same file."""
    safe_ticker = cfg.ticker.replace("/", "-").replace("^", "")
    return RAW_DIR / f"{safe_ticker}_{cfg.start}_{cfg.end}_{cfg.interval}.csv"


def _processed_path(cfg: DataConfig) -> Path:
    safe_ticker = cfg.ticker.replace("/", "-").replace("^", "")
    return PROCESSED_DIR / f"{safe_ticker}_{cfg.start}_{cfg.end}_{cfg.interval}_clean.csv"


def _download(cfg: DataConfig) -> pd.DataFrame:
    """
    Pull data from yfinance and normalise column names to lowercase.
    yfinance returns MultiIndex columns when auto_adjust=True -- we flatten
    them here so downstream code never has to think about this.
    """
    logger.info("Downloading %s [%s → %s] interval=%s",
                cfg.ticker, cfg.start, cfg.end, cfg.interval)

    raw: pd.DataFrame = yf.download(
        tickers=cfg.ticker,
        start=cfg.start,
        end=cfg.end,
        interval=cfg.interval,
        auto_adjust=True,      # adjusts for splits/dividends -- always True
                               # for backtesting; using unadjusted prices
                               # introduces artificial jumps at corporate events
        progress=False,
        multi_level_index=False,
    )

    if raw.empty:
        raise ValueError(
            f"yfinance returned no data for {cfg.ticker!r} "
            f"[{cfg.start} → {cfg.end}] interval={cfg.interval!r}. "
            "Check the ticker symbol and date range."
        )

    # Flatten columns and normalise to lowercase.
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = ["_".join(c).lower().strip() for c in raw.columns]
    else:
        raw.columns = [str(c).lower().strip() for c in raw.columns]

    # Ensure the index is a proper DatetimeIndex with UTC timezone stripped
    # (yfinance sometimes returns tz-aware, sometimes not).
    raw.index = pd.to_datetime(raw.index)
    if hasattr(raw.index, "tz") and raw.index.tz is not None:
        raw.index = raw.index.tz_localize(None)

    raw.index.name = "timestamp"
    return raw


def _validate_columns(df: pd.DataFrame, cfg: DataConfig) -> None:
    """Raise early if any required column is missing after download."""
    missing = [c for c in cfg.required_columns if c not in df.columns]
    if missing:
        raise ValueError(
            f"Downloaded data for {cfg.ticker!r} is missing columns: {missing}. "
            f"Available columns: {list(df.columns)}"
        )


def _clean(df: pd.DataFrame, cfg: DataConfig) -> tuple[pd.DataFrame, int, int]:
    """
    Apply cleaning steps in a fixed, documented order.
    Returns (cleaned_df, gaps_filled, rows_dropped).


    Step 1 -- Drop fully duplicate index entries (same timestamp, same data).
              Duplicates can occur on interval boundaries in some feeds.
    Step 2 -- Sort by timestamp ascending. yfinance is usually sorted but
              it's a cheap guarantee that saves painful bugs later.
    Step 3 -- Forward-fill missing values up to `forward_fill_limit` bars.
              Choice rationale: forward-fill is the only causally valid
              fill -- you can't know tomorrow's price today, but you can
              carry forward yesterday's last-known price. The limit prevents
              silently filling a week-long data outage with stale values.
    Step 4 -- Drop any rows that still have NaN after filling (exceeded limit,
              or were NaN at the very start of the series where there's no
              prior value to carry forward).
    Step 5 -- Enforce non-negative prices and volume. A negative close price
              is a data error, not a market event.
    """
    df = df.copy()

    # Step 1: drop exact duplicates
    before_dedup = len(df)
    df = df[~df.index.duplicated(keep="first")]
    if len(df) < before_dedup:
        logger.warning("Dropped %d duplicate timestamp rows for %s",
                       before_dedup - len(df), cfg.ticker)

    # Step 2: sort
    df.sort_index(inplace=True)

    # Step 3: forward-fill
    nan_before  = int(df[cfg.required_columns].isna().sum().sum())
    df[cfg.required_columns] = df[cfg.required_columns].ffill(
        limit=cfg.forward_fill_limit
    )
    nan_after   = int(df[cfg.required_columns].isna().sum().sum())
    gaps_filled = nan_before - nan_after  # cells filled

    # Step 4: drop rows that still have NaN (hit fill limit or leading NaN)
    rows_before  = len(df)
    df.dropna(subset=cfg.required_columns, inplace=True)
    rows_dropped = rows_before - len(df)
    if rows_dropped > 0:
        logger.warning(
            "%d rows dropped for %s (NaN after forward-fill limit of %d bars). "
            "This usually means a multi-day data gap or data not available "
            "for the full requested range.",
            rows_dropped, cfg.ticker, cfg.forward_fill_limit
        )

    # Step 5: sanity-check numeric ranges
    price_cols = ["open", "high", "low", "close"]
    for col in price_cols:
        if col in df.columns:
            n_neg = (df[col] < 0).sum()
            if n_neg > 0:
                logger.warning("%d negative values in column '%s' for %s -- "
                               "dropping those rows.", n_neg, col, cfg.ticker)
                df = df[df[col] >= 0]

    if "volume" in df.columns:
        n_neg_vol = (df["volume"] < 0).sum()
        if n_neg_vol > 0:
            logger.warning("%d negative volume rows dropped for %s.",
                           n_neg_vol, cfg.ticker)
            df = df[df["volume"] >= 0]

    # Enforce OHLC relationship as a soft warning (don't drop -- could be
    # a legitimate bad tick we want to study, not silently remove).
    if all(c in df.columns for c in price_cols):
        bad_hl = df[df["high"] < df["low"]]
        if len(bad_hl) > 0:
            logger.warning("%d rows where high < low for %s. "
                           "Inspect these manually before relying on them.",
                           len(bad_hl), cfg.ticker)

    return df, gaps_filled, rows_dropped


def _add_derived_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Columns that strategies and the backtester commonly need, computed
    once here rather than independently in every consumer.

    returns  -- percentage return from previous close (NaN on first row)
    log_return -- log return, more statistically convenient for some models
    typical_price -- (high + low + close) / 3, used in some TA indicators
    """
    df = df.copy()
    df["returns"]       = df["close"].pct_change()
    df["log_return"]    = np.log(df["close"] / df["close"].shift(1))
    df["typical_price"] = (df["high"] + df["low"] + df["close"]) / 3
    return df


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load(cfg: DataConfig,
         use_cache: bool = True,
         save_raw: bool  = True) -> LoadResult:
    """
    Main entry point. Downloads (or loads from cache), cleans, and returns
    a LoadResult with the processed DataFrame and provenance metadata.

    Parameters
    ----------
    cfg        : DataConfig  -- what to fetch and how to clean it
    use_cache  : bool        -- if True and a processed file already exists
                               for this exact request, return it without
                               re-downloading. Set False to force a refresh.
    save_raw   : bool        -- if True, save the raw download to data/raw/
                               before applying any cleaning.

    Returns
    -------
    LoadResult

    Raises
    ------
    ValueError  if yfinance returns no data, required columns are missing,
                or fewer rows than cfg.min_rows survive cleaning.
    """
    proc_path = _processed_path(cfg)

    # Cache hit -- skip download and re-cleaning entirely.
    if use_cache and proc_path.exists():
        logger.info("Cache hit: loading processed data from %s", proc_path)
        df = pd.read_csv(proc_path, index_col="timestamp", parse_dates=True)
        return LoadResult(
            df           = df,
            ticker       = cfg.ticker,
            start        = cfg.start,
            end          = cfg.end,
            interval     = cfg.interval,
            rows_raw     = len(df),    # exact raw not recoverable from cache
            rows_clean   = len(df),
            gaps_filled  = 0,
            rows_dropped = 0,
        )

    # Download
    raw_df   = _download(cfg)
    rows_raw = len(raw_df)

    # Optionally persist raw before touching it
    if save_raw:
        raw_path = _raw_path(cfg)
        raw_df.to_csv(raw_path)
        logger.info("Raw data saved to %s (%d rows)", raw_path, rows_raw)

    # Validate, clean, enrich
    _validate_columns(raw_df, cfg)
    clean_df, gaps_filled, rows_dropped = _clean(raw_df, cfg)
    clean_df = _add_derived_columns(clean_df)

    # Minimum row guard -- a strategy that needs a 50-bar window can't run
    # on 20 bars; fail loudly here rather than silently producing NaN signals.
    if len(clean_df) < cfg.min_rows:
        raise ValueError(
            f"Only {len(clean_df)} rows survived cleaning for {cfg.ticker!r} "
            f"(minimum required: {cfg.min_rows}). "
            "Widen the date range or relax forward_fill_limit."
        )

    # Persist processed data
    clean_df.to_csv(proc_path)
    logger.info("Processed data saved to %s (%d rows)", proc_path, len(clean_df))

    return LoadResult(
        df           = clean_df,
        ticker       = cfg.ticker,
        start        = cfg.start,
        end          = cfg.end,
        interval     = cfg.interval,
        rows_raw     = rows_raw,
        rows_clean   = len(clean_df),
        gaps_filled  = gaps_filled,
        rows_dropped = rows_dropped,
    )


def load_pair(cfg_a: DataConfig,
              cfg_b: DataConfig,
              use_cache: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Load two assets and align them to a shared timestamp index.
    Used by the pairs-trading / stat-arb strategy which requires both
    series to have observations at exactly the same timestamps.

    Missing timestamps on either side after the inner join are dropped --
    a bar where only one asset has data is useless for spread calculation.
    The caller can inspect the size difference to know how many bars were
    lost to alignment.

    Returns
    -------
    (df_a, df_b)  -- two DataFrames with identical, aligned DatetimeIndex
    """
    result_a = load(cfg_a, use_cache=use_cache)
    result_b = load(cfg_b, use_cache=use_cache)

    df_a = result_a.df
    df_b = result_b.df

    # Inner join on index -- keeps only timestamps present in both series.
    shared_index = df_a.index.intersection(df_b.index)
    rows_before  = max(len(df_a), len(df_b))

    df_a = df_a.loc[shared_index]
    df_b = df_b.loc[shared_index]

    dropped = rows_before - len(shared_index)
    if dropped > 0:
        logger.info(
            "Alignment dropped %d bars not common to both %s and %s.",
            dropped, cfg_a.ticker, cfg_b.ticker
        )

    return df_a, df_b


def summary(result: LoadResult) -> str:
    """
    Human-readable summary of a LoadResult. Useful in notebooks and
    run_backtest.py to log what data actually came in.
    """
    df   = result.df
    lines = [
        f"Ticker   : {result.ticker}",
        f"Range    : {result.start} → {result.end}  (interval={result.interval})",
        f"Rows     : {result.rows_raw} raw → {result.rows_clean} clean",
        f"  filled : {result.gaps_filled} NaN cells forward-filled",
        f"  dropped: {result.rows_dropped} rows",
        f"Columns  : {list(df.columns)}",
        f"Date span: {df.index[0].date()} → {df.index[-1].date()}",
        f"Close    : min={df['close'].min():.4f}  "
                  f"max={df['close'].max():.4f}  "
                  f"mean={df['close'].mean():.4f}",
    ]
    if "returns" in df.columns:
        lines.append(
            f"Returns  : mean={df['returns'].mean():.6f}  "
            f"std={df['returns'].std():.6f}  "
            f"skew={df['returns'].skew():.4f}"
        )
    return "\n".join(lines)