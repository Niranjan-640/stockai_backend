import json
import os
import re
import time
import logging

import yfinance as yf
from django.conf import settings
from django.core.cache import cache

from .models import Stock


ALLOWED_PERIODS = {"1mo", "3mo", "6mo", "1y"}
CACHE_TIMEOUT = getattr(settings, "STOCK_CACHE_TIMEOUT", 300)

logger = logging.getLogger(__name__)

class StockDataError(Exception):
    """Raised when a stock or its market data cannot be fetched."""


def normalize_symbol(symbol):
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise StockDataError("A stock symbol is required.")
    return symbol if "." in symbol else f"{symbol}.NS"


def get_active_stocks():
    return Stock.objects.filter(is_active=True).order_by("symbol")


def get_active_stock(symbol):
    symbol = normalize_symbol(symbol)
    try:
        return Stock.objects.filter(is_active=True).get(symbol=symbol)
    except Stock.DoesNotExist as exc:
        raise StockDataError(f"{symbol} is not in the active stock universe.") from exc


def get_stock_data(symbol):
    stock_record = get_active_stock(symbol)
    cache_key = f"stocks:detail:{stock_record.symbol}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        ticker = yf.Ticker(stock_record.symbol)
        info = ticker.info
        history = ticker.history(period="5d")
    except Exception as exc:
        raise StockDataError("Yahoo Finance is temporarily unavailable.") from exc

    if not info and history.empty:
        raise StockDataError(f"No market data found for {stock_record.symbol}.")

    current_price = info.get("currentPrice")
    if current_price is None and not history.empty:
        current_price = float(history["Close"].iloc[-1])
    previous_close = info.get("previousClose")
    if previous_close is None and len(history) > 1:
        previous_close = float(history["Close"].iloc[-2])
    change_percent = 0
    if current_price is not None and previous_close:
        change_percent = round(
            ((float(current_price) - float(previous_close)) / float(previous_close)) * 100,
            2,
        )

    data = {
        "symbol": stock_record.symbol,
        "name": stock_record.company_name,
        "sector": stock_record.sector,
        "price": round(float(current_price), 2) if current_price is not None else None,
        "market_cap": info.get("marketCap"),
        "pe_ratio": info.get("trailingPE"),
        "change_percent": change_percent,
    }
    cache.set(cache_key, data, CACHE_TIMEOUT)
    return data


def get_multiple_stocks(stock_records=None):
    records = list(stock_records if stock_records is not None else get_active_stocks())
    stocks = []
    for record in records:
        try:
            stocks.append(get_stock_data(record.symbol))
        except StockDataError:
            # A single unavailable ticker must not fail the dashboard response.
            continue
    return stocks


def get_stock_history(symbol, period="1mo"):
    stock_record = get_active_stock(symbol)
    if period not in ALLOWED_PERIODS:
        raise StockDataError(
            f"Invalid period. Choose one of: {', '.join(sorted(ALLOWED_PERIODS))}."
        )
    cache_key = f"stocks:history:{stock_record.symbol}:{period}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        history = yf.Ticker(stock_record.symbol).history(period=period, interval="1d")
    except Exception as exc:
        raise StockDataError("Yahoo Finance is temporarily unavailable.") from exc
    if history.empty:
        raise StockDataError(f"No historical data found for {stock_record.symbol}.")
    data = [
        {"date": index.strftime("%Y-%m-%d"), "close": round(float(row["Close"]), 2)}
        for index, row in history.iterrows()
    ]
    cache.set(cache_key, data, CACHE_TIMEOUT)
    return data


def _generate_gemini_content_with_retry(client, prompt):
    """Calls Gemini API with retry logic for server errors."""
    retries = 3
    delay = 2  # seconds
    for attempt in range(retries):
        try:
            # Suggest using a newer, more stable model if possible.
            model_name = os.environ.get("GEMINI_MODEL", "gemini-1.5-flash")
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            return response
        except Exception as exc:
            # Use "ServerError" from the exception string to avoid direct import dependency
            if "ServerError" in str(type(exc)) and attempt < retries - 1:
                logger.warning(
                    "Gemini server error, attempt %d/%d. Retrying in %d seconds...",
                    attempt + 1, retries, delay
                )
                time.sleep(delay)
    
    logger.error("Gemini analysis failed after all retries.", exc_info=True)
    return None # Return None if all retries fail


def analyze_stock(symbol):
    stock_record = get_active_stock(symbol)
    cache_key = f"stocks:analysis:{stock_record.symbol}"

    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise StockDataError("GEMINI_API_KEY is not configured on the server.")

    try:
        from google import genai
    except ImportError as exc:
        raise StockDataError(
            "The google-genai package is not installed."
        ) from exc

    stock = get_stock_data(stock_record.symbol)
    history = get_stock_history(stock_record.symbol, "3mo")

    first_close = history[0]["close"]
    trend_percent = (
        round(((history[-1]["close"] - first_close) / first_close) * 100, 2)
        if first_close
        else 0
    )

    prompt = f"""Analyze this stock using only the supplied data.
This is educational information, not personalized financial advice.

Fundamentals: {json.dumps(stock)}
Three-month historical trend: {trend_percent:+.2f}%

Return valid JSON only with exactly these keys:
{{"strengths":["concise point"],
"risks":["concise point"],
"investment_outlook":"balanced concise outlook",
"sentiment":"Bullish, Bearish, or Neutral"}}

Explicitly acknowledge where the supplied data is insufficient.
"""

    try:
        client = genai.Client(api_key=api_key)
        response = _generate_gemini_content_with_retry(client, prompt)

        if response and response.text:
            raw = response.text
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if not match:
                raise StockDataError("No valid JSON found in Gemini response.")
            data = json.loads(match.group(0))
            cache.set(cache_key, data, CACHE_TIMEOUT)
            return data

        # Fallback if Gemini fails after all retries
        fallback_message = "⚠️ AI service is currently busy. Please try again in a minute."
        return {
            "strengths": [fallback_message],
            "risks": ["AI-generated analysis is temporarily unavailable."],
            "investment_outlook": "Could not generate an investment outlook due to a temporary service issue.",
            "sentiment": "Neutral",
            "is_fallback": True,
        }

    except (json.JSONDecodeError, AttributeError, StockDataError) as exc:
        raise StockDataError(f"Could not process Gemini response: {exc}") from exc
    except Exception as exc:
        raise StockDataError(
            f"Gemini error: {str(exc)}"
        ) from exc