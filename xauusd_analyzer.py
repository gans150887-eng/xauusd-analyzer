#!/usr/bin/env python3
"""Technical XAU/USD signal analyzer using Twelve Data intraday data."""

import argparse
import getpass
import os
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd
import requests
from rich.console import Console
from rich.panel import Panel
from rich.table import Table


API_URL = "https://api.twelvedata.com/time_series"
INTERVALS = {
    "1min": timedelta(minutes=1),
    "5min": timedelta(minutes=5),
    "15min": timedelta(minutes=15),
    "30min": timedelta(minutes=30),
    "60min": timedelta(minutes=60),
}
TWELVE_DATA_INTERVALS = {
    "1min": "1min",
    "5min": "5min",
    "15min": "15min",
    "30min": "30min",
    "60min": "1h",
}
TWELVE_DATA_OUTPUTSIZES = {
    "compact": 100,
    "full": 5000,
}


def fetch_bars(api_key: str, interval: str, outputsize: str) -> pd.DataFrame:
    response = requests.get(
        API_URL,
        params={
            "symbol": "XAU/USD",
            "interval": TWELVE_DATA_INTERVALS[interval],
            "outputsize": TWELVE_DATA_OUTPUTSIZES[outputsize],
            "apikey": api_key,
            "timezone": "UTC",
        },
        timeout=20,
    )
    try:
        payload = response.json()
    except ValueError:
        response.raise_for_status()
        raise RuntimeError("Twelve Data returned an invalid JSON response.")

    if payload.get("status") == "error" or "values" not in payload:
        message = payload.get("message") or payload.get("status")
        raise RuntimeError(
            "Twelve Data did not return an intraday time series. "
            f"API response: {message or payload}"
        )
    response.raise_for_status()

    bars = pd.DataFrame(payload["values"])
    required = ["datetime", "open", "high", "low", "close"]
    if not set(required).issubset(bars.columns):
        raise RuntimeError("Twelve Data response is missing datetime or OHLC price fields.")
    bars = bars[required].copy()
    bars[["open", "high", "low", "close"]] = bars[
        ["open", "high", "low", "close"]
    ].apply(pd.to_numeric, errors="coerce")
    bars["datetime"] = pd.to_datetime(bars["datetime"], utc=True, errors="coerce")
    bars = bars.dropna(subset=required)
    bars = bars.set_index("datetime")
    bars = bars.sort_index()

    # Intraday API timestamps mark the start of a candle; ignore an unfinished candle.
    if not bars.empty:
        latest_candle_close = bars.index[-1] + INTERVALS[interval]
        if latest_candle_close > pd.Timestamp.now(tz="UTC"):
            bars = bars.iloc[:-1]
    if len(bars) < 60:
        raise RuntimeError(
            f"Only {len(bars)} completed candles are available; at least 60 are needed."
        )
    return bars


def analyze(bars: pd.DataFrame) -> dict:
    close = bars["close"]
    high = bars["high"]
    low = bars["low"]

    ema_fast = close.ewm(span=20, adjust=False).mean()
    ema_slow = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.fillna(100).where(avg_loss != 0, 100)

    previous_close = close.shift(1)
    true_range = pd.concat(
        [(high - low), (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = true_range.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()

    price = float(close.iloc[-1])
    fast = float(ema_fast.iloc[-1])
    slow = float(ema_slow.iloc[-1])
    current_rsi = float(rsi.iloc[-1])
    current_atr = float(atr.iloc[-1])
    if not all(pd.notna(value) for value in (price, fast, slow, current_rsi, current_atr)):
        raise RuntimeError("Unable to calculate indicators from the returned price data.")
    if current_atr <= 0:
        raise RuntimeError("ATR is zero; entry levels cannot be calculated.")

    if fast > slow and price > fast and 50 <= current_rsi < 70:
        signal = "BUY"
        stop_loss = price - (1.5 * current_atr)
        take_profit = price + (3.0 * current_atr)
    elif fast < slow and price < fast and 30 < current_rsi <= 50:
        signal = "SELL"
        stop_loss = price + (1.5 * current_atr)
        take_profit = price - (3.0 * current_atr)
    else:
        signal = "WAIT"
        stop_loss = take_profit = None

    return {
        "signal": signal,
        "timestamp": bars.index[-1],
        "price": price,
        "ema20": fast,
        "ema50": slow,
        "rsi14": current_rsi,
        "atr14": current_atr,
        "entry": price if signal != "WAIT" else None,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
    }


def display_result(result: dict, interval: str, console: Console) -> None:
    signal_styles = {"BUY": "green", "SELL": "red", "WAIT": "yellow"}
    signal = result["signal"]
    signal_style = signal_styles[signal]

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("Indikator")
    table.add_column("Nilai", justify="right")
    table.add_row("Harga", f"{result['price']:.2f}")
    table.add_row("EMA 20", f"{result['ema20']:.2f}")
    table.add_row("EMA 50", f"{result['ema50']:.2f}")
    table.add_row("RSI 14", f"{result['rsi14']:.1f}")
    table.add_row("ATR 14", f"{result['atr14']:.2f}")
    if signal != "WAIT":
        table.add_row("Entry", f"{result['entry']:.2f}")
        table.add_row("Stop loss", f"{result['stop_loss']:.2f}")
        table.add_row("Take profit", f"{result['take_profit']:.2f}")
        table.add_row("Risk/reward", "1:2")
    else:
        table.add_row("Setup", "Belum ada; tunggu konfirmasi")

    candle_time = result["timestamp"].strftime("%Y-%m-%d %H:%M UTC")
    console.print(
        Panel(
            table,
            title=f"XAU/USD | {interval} | candle {candle_time}",
            border_style="blue",
        )
    )
    console.print(
        Panel.fit(signal, title="Sinyal", border_style=signal_style, style=f"bold {signal_style}")
    )
    console.print(
        "[dim]Sinyal teknikal bersifat probabilistik, bukan jaminan hasil atau rekomendasi finansial.[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyze XAU/USD with EMA, RSI, and ATR; this script does not place trades."
    )
    parser.add_argument("--interval", choices=INTERVALS, default="60min")
    parser.add_argument("--outputsize", choices=("compact", "full"), default="compact")
    args = parser.parse_args()

    key_file = Path(__file__).resolve().parent / "secrets" / "apikey.txt"
    api_key = os.getenv("TWELVEDATA_API_KEY")
    if not api_key and key_file.is_file():
        api_key = key_file.read_text(encoding="utf-8").strip()
    if not api_key:
        try:
            api_key = getpass.getpass("Masukkan Twelve Data API key: ").strip()
        except EOFError:
            print("Error: API key tidak diberikan.", file=sys.stderr)
            return 2
        if not api_key:
            print("Error: API key tidak boleh kosong.", file=sys.stderr)
            return 2

    try:
        result = analyze(fetch_bars(api_key, args.interval, args.outputsize))
    except (requests.RequestException, RuntimeError, ValueError) as error:
        Console(stderr=True).print(f"Error: {error}", style="bold red", markup=False)
        return 1

    display_result(result, args.interval, Console())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
