"""
price_oracle.py
Fetches pre-market pricing data for optimal order price calculation.
Uses yfinance for prior close and VWAP estimation.
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

import yfinance as yf

logger = logging.getLogger(__name__)


def get_prior_close(ticker: str) -> Optional[float]:
    """Fetch the most recent closing price for a given ticker."""
    try:
        stock = yf.Ticker(ticker)
        hist = stock.history(period="5d")
        if hist.empty:
            logger.warning(f"No price history found for {ticker}")
            return None
        prior_close = float(hist["Close"].iloc[-1])
        logger.info(f"Prior close for {ticker}: {prior_close}")
        return prior_close
    except Exception as e:
        logger.error(f"Error fetching prior close for {ticker}: {e}")
        return None


def get_vwap(ticker: str, period_days: int = 5) -> Optional[float]:
    """
    Estimate VWAP over the last N trading days.
    VWAP = sum(price * volume) / sum(volume)
    Uses intraday 1h data for a reasonable approximation.
    """
    try:
        stock = yf.Ticker(ticker)
        hist = stock.history(period=f"{period_days}d", interval="1h")
        if hist.empty:
            logger.warning(f"No intraday data for VWAP calculation for {ticker}")
            return get_prior_close(ticker)

        typical_price = (hist["High"] + hist["Low"] + hist["Close"]) / 3
        vwap = (typical_price * hist["Volume"]).sum() / hist["Volume"].sum()
        logger.info(f"VWAP ({period_days}d) for {ticker}: {vwap:.4f}")
        return float(vwap)
    except Exception as e:
        logger.error(f"Error calculating VWAP for {ticker}: {e}")
        return get_prior_close(ticker)


def get_optimal_limit_price(ticker: str, side: str = "BUY") -> Optional[float]:
    """
    Determine an optimal limit price for a market-open order.
    Strategy:
      - BUY:  price slightly above VWAP (0.1% buffer) to ensure fill
      - SELL: price slightly below VWAP (0.1% buffer) to ensure fill
    Falls back to prior close if VWAP unavailable.
    """
    vwap = get_vwap(ticker)
    if vwap is None:
        logger.warning(f"Could not determine optimal price for {ticker}, order will use market type")
        return None

    buffer = 0.001  # 0.1%
    if side.upper() == "BUY":
        optimal = round(vwap * (1 + buffer), 4)
    else:
        optimal = round(vwap * (1 - buffer), 4)

    logger.info(f"Optimal {side} limit price for {ticker}: {optimal} (VWAP: {vwap:.4f})")
    return optimal


def get_ticker_info(ticker: str) -> dict:
    """Fetch basic ticker metadata for display in the UI."""
    try:
        stock = yf.Ticker(ticker)
        info = stock.info
        return {
            "name": info.get("longName", ticker),
            "currency": info.get("currency", "N/A"),
            "exchange": info.get("exchange", "N/A"),
            "current_price": info.get("currentPrice") or info.get("regularMarketPrice"),
            "prior_close": info.get("previousClose"),
            "market_cap": info.get("marketCap"),
        }
    except Exception as e:
        logger.error(f"Error fetching ticker info for {ticker}: {e}")
        return {"name": ticker, "error": str(e)}
