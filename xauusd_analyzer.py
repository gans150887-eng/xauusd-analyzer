#!/usr/bin/env python3
"""Technical XAU/USD signal analyzer using Twelve Data intraday data."""

import argparse
import getpass
import math
import os
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd
import requests
from rich.console import Console
from rich.panel import Panel
from rich.theme import Theme
from rich.text import Text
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
SIDEWAYS_ADX_THRESHOLD = 20.0
PREMIUM_THEME = Theme(
    {
        "primary": "bold cyan",
        "accent": "bold #D6A84F",
        "positive": "bold green",
        "negative": "bold red",
        "neutral": "bold yellow",
        "chart": "bright_cyan",
        "muted": "dim",
    }
)


def make_console(stderr: bool = False) -> Console:
    return Console(stderr=stderr, theme=PREMIUM_THEME, highlight=False)


def request_time_series(
    api_key: str,
    interval: str,
    outputsize: int,
) -> dict:
    try:
        with requests.Session() as s:
            response = s.get(
                API_URL,
                params={
                    "symbol": "XAU/USD",
                    "interval": interval,
                    "outputsize": outputsize,
                    "apikey": api_key,
                    "timezone": "UTC",
                },
                timeout=20,
            )
    except requests.RequestException as error:
        raise RuntimeError(
            f"Tidak dapat terhubung ke Twelve Data ({type(error).__name__})."
        ) from error

    try:
        payload = response.json()
    except ValueError:
        if response.status_code >= 400:
            raise RuntimeError(f"Twelve Data mengembalikan HTTP {response.status_code}.")
        raise RuntimeError("Twelve Data returned an invalid JSON response.")

    if not isinstance(payload, dict):
        raise RuntimeError("Twelve Data returned an unexpected response format.")
    if payload.get("status") == "error":
        message = payload.get("message") or "unknown API error"
        raise RuntimeError(f"Twelve Data API error: {message}")
    try:
        response.raise_for_status()
    except requests.RequestException as error:
        raise RuntimeError(f"Twelve Data mengembalikan HTTP {response.status_code}.") from error
    return payload


def test_api_connection(api_key: str) -> dict:
    payload = request_time_series(api_key, "1h", 1)
    values = payload.get("values")
    if not isinstance(values, list) or not values:
        raise RuntimeError("Twelve Data merespons, tetapi tidak mengirim candle XAU/USD.")
    candle = values[0]
    if not isinstance(candle, dict) or not candle.get("datetime") or not candle.get("close"):
        raise RuntimeError("Respons Twelve Data tidak berisi waktu dan harga penutupan candle.")
    return {
        "symbol": payload.get("meta", {}).get("symbol", "XAU/USD"),
        "timestamp": candle["datetime"],
        "price": candle["close"],
    }


def validate_bars(bars: pd.DataFrame, interval: str, min_count: int = 60) -> pd.DataFrame:
    required = ["open", "high", "low", "close"]
    if interval not in INTERVALS:
        raise RuntimeError(f"Unsupported candle interval: {interval}")
    if bars.empty or not set(required).issubset(bars.columns):
        raise RuntimeError("Price data is empty or missing OHLC fields.")

    result = bars[required].copy()
    result.index = pd.to_datetime(result.index, utc=True, errors="coerce")
    if result.index.isna().any():
        raise RuntimeError("Price data contains invalid candle timestamps.")
    if result.index.has_duplicates:
        raise RuntimeError("Price data contains duplicate candle timestamps.")

    result[required] = result[required].apply(pd.to_numeric, errors="coerce")
    if result[required].isna().any().any():
        raise RuntimeError("Price data contains missing or non-numeric OHLC values.")
    if not result[required].apply(lambda column: column.map(math.isfinite)).all().all():
        raise RuntimeError("Price data contains non-finite OHLC values.")
    if (result[required] <= 0).any().any():
        raise RuntimeError("Price data contains non-positive OHLC values.")
    invalid_ohlc = (
        (result["high"] < result[["open", "close"]].max(axis=1))
        | (result["low"] > result[["open", "close"]].min(axis=1))
        | (result["high"] < result["low"])
    )
    if invalid_ohlc.any():
        raise RuntimeError("Price data contains inconsistent OHLC ranges.")

    result = result.sort_index()
    if result.index[-1] > pd.Timestamp.now(tz="UTC"):
        raise RuntimeError("Price data contains a future candle timestamp.")
    if result.index[-1] + INTERVALS[interval] > pd.Timestamp.now(tz="UTC"):
        result = result.iloc[:-1]
    if len(result) < min_count:
        raise RuntimeError(
            f"Only {len(result)} valid completed candles are available; "
            f"at least {min_count} are needed."
        )
    return result


def fetch_bars(api_key: str, interval: str, outputsize: str) -> pd.DataFrame:
    payload = request_time_series(
        api_key,
        TWELVE_DATA_INTERVALS[interval],
        TWELVE_DATA_OUTPUTSIZES[outputsize],
    )
    if "values" not in payload:
        raise RuntimeError("Twelve Data did not return an intraday time series.")

    bars = pd.DataFrame(payload["values"])
    required = ["datetime", "open", "high", "low", "close"]
    if not set(required).issubset(bars.columns):
        raise RuntimeError("Twelve Data response is missing datetime or OHLC price fields.")
    bars = bars[required].set_index("datetime")
    bars = validate_bars(bars, interval)
    bars.attrs["requested_outputsize"] = outputsize
    return bars


def add_indicators(bars: pd.DataFrame) -> pd.DataFrame:
    close = bars["close"]
    high = bars["high"]
    low = bars["low"]

    result = bars.copy()
    result["ema20"] = close.ewm(span=20, adjust=False).mean()
    result["ema50"] = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    result["rsi14"] = rsi.fillna(100).where(avg_loss != 0, 100)

    previous_close = close.shift(1)
    true_range = pd.concat(
        [(high - low), (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    result["atr14"] = true_range.ewm(
        alpha=1 / 14, min_periods=14, adjust=False
    ).mean()
    upward_move = high.diff()
    downward_move = -low.diff()
    positive_dm = upward_move.where(
        (upward_move > downward_move) & (upward_move > 0),
        0.0,
    )
    negative_dm = downward_move.where(
        (downward_move > upward_move) & (downward_move > 0),
        0.0,
    )
    smooth_positive_dm = positive_dm.ewm(
        alpha=1 / 14, min_periods=14, adjust=False
    ).mean()
    smooth_negative_dm = negative_dm.ewm(
        alpha=1 / 14, min_periods=14, adjust=False
    ).mean()
    positive_di = 100 * smooth_positive_dm / result["atr14"]
    negative_di = 100 * smooth_negative_dm / result["atr14"]
    di_sum = (positive_di + negative_di).replace(0, float("nan"))
    dx = (100 * (positive_di - negative_di).abs() / di_sum).fillna(0)
    result["adx14"] = dx.ewm(
        alpha=1 / 14, min_periods=14, adjust=False
    ).mean()
    result["macd"] = close.ewm(span=12, adjust=False).mean() - close.ewm(
        span=26, adjust=False
    ).mean()
    result["macd_signal"] = result["macd"].ewm(span=9, adjust=False).mean()
    bb_mid = close.rolling(window=20, min_periods=20).mean()
    bb_std = close.rolling(window=20, min_periods=20).std(ddof=0)
    result["bb_upper"] = bb_mid + (2 * bb_std)
    result["bb_lower"] = bb_mid - (2 * bb_std)
    return result


def signal_for(row: pd.Series) -> str:
    if pd.isna(row["adx14"]) or row["adx14"] < SIDEWAYS_ADX_THRESHOLD:
        return "WAIT"
    if (
        row["ema20"] > row["ema50"]
        and row["close"] > row["ema20"]
        and 50 <= row["rsi14"] < 70
    ):
        return "BUY"
    if (
        row["ema20"] < row["ema50"]
        and row["close"] < row["ema20"]
        and 30 < row["rsi14"] <= 50
    ):
        return "SELL"
    return "WAIT"


def detect_order_blocks(
    bars: pd.DataFrame,
    pivot_length: int = 5,
    max_zones: int = 5,
) -> dict[str, list[dict]]:
    if pivot_length < 1 or max_zones < 1:
        raise ValueError("pivot_length and max_zones must be positive.")
    required = {"high", "low", "close"}
    if not required.issubset(bars.columns):
        raise ValueError("Order block detection requires high, low, and close prices.")

    bullish: list[dict] = []
    bearish: list[dict] = []
    high_pivot = low_pivot = None
    high_pivot_index = low_pivot_index = None
    high_pivot_live = low_pivot_live = False

    for current_index in range(len(bars)):
        confirm_index = current_index - pivot_length
        if confirm_index >= pivot_length:
            left = confirm_index - pivot_length
            right = current_index + 1
            candidate_high = bars["high"].iloc[confirm_index]
            candidate_low = bars["low"].iloc[confirm_index]
            window_highs = bars["high"].iloc[left:right]
            window_lows = bars["low"].iloc[left:right]
            if candidate_high == window_highs.max() and (window_highs == candidate_high).sum() == 1:
                high_pivot = float(candidate_high)
                high_pivot_index = confirm_index
                high_pivot_live = True
            if candidate_low == window_lows.min() and (window_lows == candidate_low).sum() == 1:
                low_pivot = float(candidate_low)
                low_pivot_index = confirm_index
                low_pivot_live = True

        candle = bars.iloc[current_index]
        close = float(candle["close"])

        bullish = [
            zone for zone in bullish if close >= zone["bottom"]
        ]
        bearish = [
            zone for zone in bearish if close <= zone["top"]
        ]

        if high_pivot_live and close > high_pivot:
            extreme_index = bars["low"].iloc[high_pivot_index : current_index + 1].idxmin()
            extreme_position = bars.index.get_loc(extreme_index)
            origin = bars.iloc[extreme_position]
            bullish.append(
                {
                    "top": float(origin["high"]),
                    "bottom": float(origin["low"]),
                    "origin_time": extreme_index,
                    "created_time": bars.index[current_index],
                }
            )
            bullish = bullish[-max_zones:]
            high_pivot_live = False

        if low_pivot_live and close < low_pivot:
            extreme_index = bars["high"].iloc[low_pivot_index : current_index + 1].idxmax()
            extreme_position = bars.index.get_loc(extreme_index)
            origin = bars.iloc[extreme_position]
            bearish.append(
                {
                    "top": float(origin["high"]),
                    "bottom": float(origin["low"]),
                    "origin_time": extreme_index,
                    "created_time": bars.index[current_index],
                }
            )
            bearish = bearish[-max_zones:]
            low_pivot_live = False

    return {"bullish": bullish, "bearish": bearish}


def analyze(bars: pd.DataFrame) -> dict:
    data = add_indicators(bars)
    current = data.iloc[-1]
    price = float(current["close"])
    fast = float(current["ema20"])
    slow = float(current["ema50"])
    current_rsi = float(current["rsi14"])
    current_atr = float(current["atr14"])
    current_adx = float(current["adx14"])
    if not all(
        pd.notna(value)
        for value in (price, fast, slow, current_rsi, current_atr, current_adx)
    ):
        raise RuntimeError("Unable to calculate indicators from the returned price data.")
    if current_atr <= 0:
        raise RuntimeError("ATR is zero; entry levels cannot be calculated.")

    signal = signal_for(current)
    if signal == "BUY":
        stop_loss = price - (1.5 * current_atr)
        take_profit = price + (3.0 * current_atr)
    elif signal == "SELL":
        stop_loss = price + (1.5 * current_atr)
        take_profit = price - (3.0 * current_atr)
    else:
        stop_loss = take_profit = None
    signal_reason = (
        f"Sideways (ADX < {SIDEWAYS_ADX_THRESHOLD:g}); tunggu konfirmasi"
        if current_adx < SIDEWAYS_ADX_THRESHOLD
        else "Belum ada setup; tunggu konfirmasi"
        if signal == "WAIT"
        else None
    )
    order_blocks = detect_order_blocks(bars)

    return {
        "signal": signal,
        "timestamp": bars.index[-1],
        "price": price,
        "ema20": fast,
        "ema50": slow,
        "rsi14": current_rsi,
        "atr14": current_atr,
        "adx14": current_adx,
        "macd": float(current["macd"]),
        "macd_signal": float(current["macd_signal"]),
        "bb_upper": float(current["bb_upper"]),
        "bb_lower": float(current["bb_lower"]),
        "bar_count": len(bars),
        "first_bar_timestamp": bars.index[0],
        "entry": price if signal != "WAIT" else None,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "signal_reason": signal_reason,
        "order_blocks": order_blocks,
    }


def backtest(bars: pd.DataFrame) -> dict:
    data = add_indicators(bars)
    trades = []
    open_trade = None
    signal_index = 49

    while signal_index < len(data) - 1:
        row = data.iloc[signal_index]
        signal = signal_for(row)
        atr = float(row["atr14"])
        if signal == "WAIT" or pd.isna(atr) or atr <= 0:
            signal_index += 1
            continue

        entry_index = signal_index + 1
        entry_price = float(data["open"].iloc[entry_index])
        is_long = signal == "BUY"
        stop_loss = entry_price - 1.5 * atr if is_long else entry_price + 1.5 * atr
        take_profit = entry_price + 3.0 * atr if is_long else entry_price - 3.0 * atr
        exit_price = None
        exit_index = None
        exit_reason = None

        for candle_index in range(entry_index, len(data)):
            candle = data.iloc[candle_index]
            candle_open = float(candle["open"])
            candle_high = float(candle["high"])
            candle_low = float(candle["low"])
            if is_long:
                if candle_open <= stop_loss:
                    exit_price, exit_reason = candle_open, "SL (gap)"
                elif candle_open >= take_profit:
                    exit_price, exit_reason = candle_open, "TP (gap)"
                elif candle_low <= stop_loss:
                    exit_price, exit_reason = stop_loss, "SL"
                elif candle_high >= take_profit:
                    exit_price, exit_reason = take_profit, "TP"
            else:
                if candle_open >= stop_loss:
                    exit_price, exit_reason = candle_open, "SL (gap)"
                elif candle_open <= take_profit:
                    exit_price, exit_reason = candle_open, "TP (gap)"
                elif candle_high >= stop_loss:
                    exit_price, exit_reason = stop_loss, "SL"
                elif candle_low <= take_profit:
                    exit_price, exit_reason = take_profit, "TP"
            if exit_price is not None:
                exit_index = candle_index
                break

        if exit_price is None:
            last_close = float(data["close"].iloc[-1])
            pnl_pct = (last_close - entry_price) / entry_price
            if not is_long:
                pnl_pct = -pnl_pct
            open_trade = {
                "signal": signal,
                "entry_time": data.index[entry_index],
                "entry": entry_price,
                "mark": last_close,
                "pnl_pct": pnl_pct * 100,
            }
            break

        pnl_pct = (exit_price - entry_price) / entry_price
        if not is_long:
            pnl_pct = -pnl_pct
        trades.append({
            "signal": signal,
            "entry_time": data.index[entry_index],
            "exit_time": data.index[exit_index],
            "entry": entry_price,
            "exit": exit_price,
            "return_pct": pnl_pct * 100,
            "reason": exit_reason,
        })
        signal_index = exit_index

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for trade in trades:
        equity *= 1 + trade["return_pct"] / 100
        peak = max(peak, equity)
        if peak:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)

    winners = [trade for trade in trades if trade["return_pct"] > 0]
    losers = [trade for trade in trades if trade["return_pct"] < 0]
    gross_profit = sum(trade["return_pct"] for trade in winners)
    gross_loss = abs(sum(trade["return_pct"] for trade in losers))
    profit_factor = gross_profit / gross_loss if gross_loss else None
    return {
        "trades": trades,
        "open_trade": open_trade,
        "count": len(trades),
        "win_rate": (len(winners) / len(trades) * 100) if trades else 0.0,
        "total_return_pct": (equity - 1) * 100,
        "max_drawdown_pct": max_drawdown * 100,
        "profit_factor": profit_factor,
    }


def render_close_chart(bars: pd.DataFrame, points: int = 48, height: int = 10) -> str:
    closes = bars["close"].tail(points).tolist()
    low, high = min(closes), max(closes)
    price_range = high - low
    rows = [[" "] * len(closes) for _ in range(height)]

    positions = [
        0 if price_range == 0 else round((high - price) / price_range * (height - 1))
        for price in closes
    ]
    for x in range(len(positions) - 1):
        y1, y2 = positions[x], positions[x + 1]
        steps = max(abs(y2 - y1), 1)
        for step in range(steps + 1):
            y = round(y1 + (y2 - y1) * step / steps)
            rows[y][x] = "*"
    rows[positions[-1]][-1] = "*"

    chart = []
    for index, row in enumerate(rows):
        label = high - (price_range * index / (height - 1)) if height > 1 else high
        chart.append(f"{label:>10.2f} |{''.join(row)}")
    chart.append(f"{'':>10} +{'-' * len(closes)}")
    chart.append(f"{'':>10}  {len(closes)} candle terakhir")
    return "\n".join(chart)


def display_result(
    result: dict,
    interval: str,
    console: Console,
    source: str = "Twelve Data",
) -> None:
    signal_styles = {
        "BUY": "bold green",
        "SELL": "bold red",
        "WAIT": "bold yellow",
    }
    signal = result["signal"]
    signal_style = signal_styles[signal]

    table = Table(show_header=True, header_style="accent", border_style="cyan")
    table.add_column("Indikator")
    table.add_column("Nilai", justify="right")
    table.add_row("Harga", f"{result['price']:.2f}")
    table.add_row(
        "Candle tersedia",
        f"{result['bar_count']} (sejak {result['first_bar_timestamp']:%Y-%m-%d %H:%M UTC})",
    )
    table.add_row("EMA 20", f"{result['ema20']:.2f}")
    table.add_row("EMA 50", f"{result['ema50']:.2f}")
    table.add_row("RSI 14", f"{result['rsi14']:.1f}")
    table.add_row("ATR 14", f"{result['atr14']:.2f}")
    table.add_row("ADX 14", f"{result['adx14']:.1f}")
    table.add_row("MACD / signal", f"{result['macd']:.3f} / {result['macd_signal']:.3f}")
    table.add_row("Bollinger atas", f"{result['bb_upper']:.2f}")
    table.add_row("Bollinger bawah", f"{result['bb_lower']:.2f}")
    table.add_row(
        "VOB bullish",
        _format_order_block(result["order_blocks"]["bullish"]),
    )
    table.add_row(
        "VOB bearish",
        _format_order_block(result["order_blocks"]["bearish"]),
    )
    if signal != "WAIT":
        table.add_row("Entry", f"{result['entry']:.2f}")
        table.add_row("Stop loss", f"{result['stop_loss']:.2f}")
        table.add_row("Take profit", f"{result['take_profit']:.2f}")
    else:
        table.add_row("Setup", result["signal_reason"])

    candle_time = result["timestamp"].strftime("%Y-%m-%d %H:%M UTC")
    console.print(
        Panel(
            table,
            title=f"XAU/USD | {interval} | {source} | candle {candle_time}",
            border_style="accent",
        )
    )
    console.print(
        Panel(
            Text(render_close_chart(result["bars"]), style="chart"),
            title="Grafik penutupan",
            border_style="accent",
        )
    )
    console.print(
        Panel.fit(
            signal,
            title="[accent]SINYAL[/accent]",
            border_style=signal_style,
            style=signal_style,
        )
    )
    console.print(
        "[muted]Sinyal teknikal dapat keliru, tidak menjamin hasil, dan bukan rekomendasi finansial.[/muted]"
    )


def _format_order_block(zones: list[dict]) -> str:
    if not zones:
        return "Tidak ada zona aktif"
    zone = zones[-1]
    return (
        f"{zone['bottom']:.2f}–{zone['top']:.2f} "
        f"(asal {zone['origin_time']:%Y-%m-%d %H:%M UTC})"
    )


def display_backtest(result: dict, console: Console) -> None:
    profit_factor = (
        f"{result['profit_factor']:.2f}" if result["profit_factor"] is not None else "n/a"
    )
    summary = Table(show_header=False, box=None)
    summary.add_column("Metrik", style="primary")
    summary.add_column("Hasil", justify="right")
    summary.add_row("Closed trades", str(result["count"]))
    summary.add_row("Win rate", f"{result['win_rate']:.1f}%")
    summary.add_row("Total return (compounded)", f"{result['total_return_pct']:+.2f}%")
    summary.add_row("Maximum drawdown", f"{result['max_drawdown_pct']:.2f}%")
    summary.add_row("Profit factor", profit_factor)
    console.print(
        Panel(summary, title="[accent]BACKTEST HISTORIS[/accent]", border_style="accent")
    )

    if result["trades"]:
        trades = Table(title="[accent]Transaksi terakhir[/accent]", border_style="cyan")
        trades.add_column("Arah")
        trades.add_column("Masuk (UTC)")
        trades.add_column("Keluar (UTC)")
        trades.add_column("P/L")
        trades.add_column("Exit")
        for trade in result["trades"][-10:]:
            color = "positive" if trade["return_pct"] > 0 else "negative"
            trades.add_row(
                trade["signal"],
                trade["entry_time"].strftime("%m-%d %H:%M"),
                trade["exit_time"].strftime("%m-%d %H:%M"),
                f"[{color}]{trade['return_pct']:+.2f}%[/{color}]",
                trade["reason"],
            )
        console.print(trades)
    else:
        console.print("Belum ada transaksi tertutup pada rentang candle ini.")

    if result["open_trade"]:
        trade = result["open_trade"]
        color = "positive" if trade["pnl_pct"] >= 0 else "negative"
        console.print(
            f"Posisi belum tertutup: {trade['signal']} dari {trade['entry']:.2f}, "
            f"mark {trade['mark']:.2f}, P/L belum terealisasi "
            f"[{color}]{trade['pnl_pct']:+.2f}%[/{color}]"
        )
    console.print(
        "[muted]Simulasi masuk pada open candle berikutnya; SL dianggap lebih dulu jika SL dan TP tersentuh dalam candle yang sama. "
        "Tidak termasuk spread, komisi, swap, atau slippage.[/muted]"
    )


def display_positions(symbol: str, console: Console) -> None:
    from mt5_gateway import get_positions

    positions = get_positions(symbol)
    if not positions:
        console.print(
            Panel(f"Tidak ada posisi terbuka untuk {symbol}.", title="[accent]MT5[/accent]")
        )
        return
    table = Table(title=f"[accent]Posisi terbuka | {symbol}[/accent]", border_style="cyan")
    table.add_column("Arah")
    table.add_column("Lot", justify="right")
    table.add_column("Harga masuk", justify="right")
    table.add_column("Harga saat ini", justify="right")
    table.add_column("SL", justify="right")
    table.add_column("TP", justify="right")
    table.add_column("P/L", justify="right")
    for position in positions:
        side = "BUY" if position.type == 0 else "SELL"
        color = "positive" if position.profit >= 0 else "negative"
        table.add_row(
            side,
            f"{position.volume:g}",
            f"{position.price_open:.2f}",
            f"{position.price_current:.2f}",
            f"{position.sl:.2f}",
            f"{position.tp:.2f}",
            f"[{color}]{position.profit:+.2f}[/{color}]",
        )
    console.print(table)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze XAU/USD with EMA, RSI, and ATR. MT5 orders require an "
            "explicit --execute-demo or --execute-live option."
        )
    )
    parser.add_argument("--interval", choices=INTERVALS, default="60min")
    parser.add_argument(
        "--outputsize",
        choices=("compact", "full"),
        default="full",
        help="Permintaan data: full (maksimal 5.000 candle, default) atau compact (100).",
    )
    parser.add_argument(
        "--chart-bars",
        type=int,
        default=48,
        help="Jumlah candle pada grafik terminal.",
    )
    parser.add_argument(
        "--backtest",
        action="store_true",
        help="Tampilkan laporan backtest pada data yang diambil.",
    )
    parser.add_argument(
        "--test-connection",
        action="store_true",
        help="Uji koneksi API Twelve Data dan data XAU/USD.",
    )
    parser.add_argument(
        "--test-accurate",
        action="store_true",
        help="Uji token dan akses API Accurate Online.",
    )
    parser.add_argument(
        "--accurate-databases",
        action="store_true",
        help="Ambil dan tampilkan daftar data usaha dari Accurate Online.",
    )
    parser.add_argument(
        "--execute-live",
        action="store_true",
        help="Kirim order sungguhan ke akun REAL MT5 jika sinyal BUY/SELL.",
    )
    parser.add_argument(
        "--execute-demo",
        action="store_true",
        help="Kirim order simulasi broker hanya ke akun DEMO MT5.",
    )
    parser.add_argument(
        "--positions",
        action="store_true",
        help="Tampilkan posisi terbuka dari akun MetaTrader 5.",
    )
    parser.add_argument(
        "--symbol",
        default="XAUUSDm",
        help="Nama simbol XAU/USD persis seperti di Market Watch MT5.",
    )
    parser.add_argument(
        "--lot-size",
        type=float,
        default=0.02,
        help="Batas maksimum lot untuk eksekusi MT5 (default: 0.02).",
    )
    parser.add_argument(
        "--risk-percent",
        type=float,
        default=0.5,
        help="Risiko maksimum ekuitas per order MT5 (maksimum 0.5%%).",
    )
    parser.add_argument(
        "--max-daily-loss-percent",
        type=float,
        default=2.0,
        help="Batas rugi harian terhadap ekuitas untuk eksekusi MT5 (maksimum 2%%).",
    )
    args = parser.parse_args()
    if args.chart_bars < 2:
        parser.error("--chart-bars harus minimal 2.")
    if not math.isfinite(args.lot_size) or args.lot_size <= 0:
        parser.error("--lot-size harus lebih besar dari 0.")
    if not math.isfinite(args.risk_percent) or not 0 < args.risk_percent <= 0.5:
        parser.error("--risk-percent harus di atas 0 dan maksimum 0.5.")
    if (
        not math.isfinite(args.max_daily_loss_percent)
        or not 0 < args.max_daily_loss_percent <= 2
    ):
        parser.error("--max-daily-loss-percent harus di atas 0 dan maksimum 2.")
    execute_orders = args.execute_live or args.execute_demo
    if args.execute_live and args.execute_demo:
        parser.error("Pilih salah satu: --execute-demo atau --execute-live.")
    if args.positions and (args.test_connection or execute_orders or args.backtest):
        parser.error("--positions tidak bisa digabung dengan mode koneksi, live, atau backtest.")
    if execute_orders and args.backtest:
        parser.error("Mode eksekusi MT5 tidak bisa digabung dengan --backtest.")
    if execute_orders and args.test_connection:
        parser.error("Mode eksekusi MT5 tidak bisa digabung dengan --test-connection.")
    if args.test_accurate and args.accurate_databases:
        parser.error("--test-accurate dan --accurate-databases tidak bisa digunakan bersama.")
    if (args.test_accurate or args.accurate_databases) and (
        args.positions or args.test_connection or execute_orders or args.backtest
    ):
        parser.error("Mode Accurate harus dijalankan sendiri.")

    key_file = Path(__file__).resolve().parent / "secrets" / "apikey.txt"
    if args.test_accurate or args.accurate_databases:
        access_token = os.getenv("ACCURATE_ACCESS_TOKEN")
        if not access_token:
            try:
                access_token = getpass.getpass("Masukkan Accurate Online access token: ").strip()
            except EOFError:
                make_console(stderr=True).print(
                    "Error: Accurate access token tidak diberikan.",
                    style="bold red",
                )
                return 2
        if not access_token:
            make_console(stderr=True).print(
                "Error: Accurate access token tidak boleh kosong.",
                style="bold red",
            )
            return 2
        try:
            from accurate_gateway import get_databases, test_connection

            if args.accurate_databases:
                databases = get_databases(access_token)
            else:
                accurate_status = test_connection(access_token)
        except RuntimeError as error:
            make_console(stderr=True).print(
                f"Error: {error}",
                style="bold red",
                markup=False,
            )
            return 1
        if args.accurate_databases:
            table = Table(title="Data usaha Accurate Online")
            table.add_column("ID")
            table.add_column("Nama / alias")
            for database in databases:
                table.add_row(str(database["id"]), str(database["alias"]))
            make_console().print(table)
            make_console().print(f"Jumlah data usaha: {len(databases)}")
        else:
            make_console().print(
                Panel.fit(
                    "[bold green]Koneksi Accurate Online berhasil[/bold green]\n"
                    f"Data usaha yang dapat diakses: {accurate_status['database_count']}",
                    title="Uji koneksi Accurate",
                    border_style="green",
                )
            )
        return 0

    if args.positions:
        try:
            display_positions(args.symbol, make_console())
        except RuntimeError as error:
            make_console(stderr=True).print(f"Error: {error}", style="negative", markup=False)
            return 1
        return 0

    api_key = None
    if not execute_orders:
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
        if args.test_connection:
            connection = test_api_connection(api_key)
            make_console().print(
                Panel.fit(
                    f"[bold green]Koneksi Twelve Data berhasil[/bold green]\n"
                    f"Instrumen: {connection['symbol']}\n"
                    f"Data terakhir: {connection['timestamp']} UTC\n"
                    f"Harga penutupan: {connection['price']}",
                    title="Uji koneksi API",
                    border_style="green",
                )
            )
            return 0
        if execute_orders:
            from mt5_gateway import fetch_bars as fetch_mt5_bars

            bars = validate_bars(
                fetch_mt5_bars(
                    args.symbol,
                    args.interval,
                    TWELVE_DATA_OUTPUTSIZES[args.outputsize],
                ),
                args.interval,
            )
        else:
            bars = fetch_bars(api_key, args.interval, args.outputsize)
        result = analyze(bars)
        result["bars"] = bars.tail(args.chart_bars)
        test_result = backtest(bars) if args.backtest else None
    except (requests.RequestException, RuntimeError, ValueError) as error:
        make_console(stderr=True).print(f"Error: {error}", style="negative", markup=False)
        return 1

    display_result(result, args.interval, make_console(),
                   source="Broker MT5" if execute_orders else "Twelve Data")
    if test_result is not None:
        display_backtest(test_result, make_console())
    if execute_orders:
        if result["signal"] == "WAIT":
            make_console().print(
                Panel.fit("Tidak ada order dikirim karena sinyal WAIT.", title="MT5")
            )
        else:
            try:
                from mt5_gateway import execute_signal

                order = execute_signal(
                    args.symbol,
                    result["signal"],
                    result["atr14"],
                    result["timestamp"].to_pydatetime(),
                    args.lot_size,
                    interval=INTERVALS[args.interval],
                    reference_price=result["price"],
                    risk_percent=args.risk_percent,
                    max_daily_loss_percent=args.max_daily_loss_percent,
                    require_real_account=not args.execute_demo,
                )
            except RuntimeError as error:
                make_console(stderr=True).print(f"Order gagal: {error}", style="negative", markup=False)
                return 1
            make_console().print(
                Panel.fit(
                    f"[bold green]Order diterima broker "
                    f"({'DEMO' if args.execute_demo else 'REAL'})[/bold green]\n"
                    f"{order['signal']} {order['symbol']} | lot {order['volume']:g}\n"
                    f"Entry: {order['price']:.2f} | SL: {order['stop_loss']:.2f} | "
                    f"TP: {order['take_profit']:.2f} | Risiko est.: "
                    f"{order['risk_amount']:.2f} mata uang akun\n"
                    f"Order: {order['order']} | Deal: {order['deal']}",
                    title="MT5",
                    border_style="green",
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
