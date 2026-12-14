"""Optional MetaTrader 5 order execution and position lookup."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN
from importlib import import_module
import math

import pandas as pd


MAGIC_NUMBER = 15088701
TIMEFRAME_NAMES = {
    "1min": "TIMEFRAME_M1",
    "5min": "TIMEFRAME_M5",
    "15min": "TIMEFRAME_M15",
    "30min": "TIMEFRAME_M30",
    "60min": "TIMEFRAME_H1",
}


def _load_mt5():
    try:
        return import_module("MetaTrader5")
    except ImportError as error:
        raise RuntimeError(
            "MetaTrader5 package is missing. Install it in the Windows MT5 Python environment."
        ) from error


def _initialize(mt5):
    if not mt5.initialize():
        raise RuntimeError(f"MetaTrader 5 initialize failed: {mt5.last_error()}")
    account = mt5.account_info()
    if account is None:
        mt5.shutdown()
        raise RuntimeError(f"Cannot read MetaTrader 5 account: {mt5.last_error()}")
    terminal = mt5.terminal_info()
    if terminal is None or not terminal.connected:
        mt5.shutdown()
        raise RuntimeError("MetaTrader 5 terminal is not connected to the broker.")
    if not terminal.trade_allowed or not account.trade_allowed:
        mt5.shutdown()
        raise RuntimeError("Trading is disabled in the MetaTrader 5 terminal or account.")
    return account


def get_positions(symbol: str) -> list:
    mt5 = _load_mt5()
    _initialize(mt5)
    try:
        positions = mt5.positions_get(symbol=symbol)
        if positions is None:
            raise RuntimeError(f"Could not read MT5 positions: {mt5.last_error()}")
        return list(positions)
    finally:
        mt5.shutdown()


def fetch_bars(symbol: str, interval: str, count: int) -> pd.DataFrame:
    if interval not in TIMEFRAME_NAMES:
        raise RuntimeError(f"Unsupported MT5 candle interval: {interval}")
    mt5 = _load_mt5()
    _initialize(mt5)
    try:
        if not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Tidak dapat mengaktifkan simbol {symbol}: {mt5.last_error()}")
        timeframe = getattr(mt5, TIMEFRAME_NAMES[interval])
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, count)
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"Tidak ada candle MT5 untuk {symbol}: {mt5.last_error()}")
        bars = pd.DataFrame(rates)
        if "time" not in bars:
            raise RuntimeError("Respons candle MT5 tidak memiliki timestamp.")
        bars.index = pd.to_datetime(bars.pop("time"), unit="s", utc=True)
        return bars[["open", "high", "low", "close"]]
    finally:
        mt5.shutdown()


def _risk_limited_volume(mt5, symbol: str, order_type: int, entry: float, stop: float,
                         equity: float, max_volume: float, risk_percent: float,
                         symbol_info) -> tuple[float, float]:
    if (
        not math.isfinite(equity)
        or not math.isfinite(max_volume)
        or not math.isfinite(risk_percent)
        or equity <= 0
        or max_volume <= 0
        or risk_percent <= 0
        or risk_percent > 0.5
    ):
        raise RuntimeError("Ekuitas atau batas risiko per transaksi tidak valid (maksimum 0,5%).")
    one_lot_loss = mt5.order_calc_profit(order_type, symbol, 1.0, entry, stop)
    if one_lot_loss is None or not math.isfinite(one_lot_loss) or one_lot_loss >= 0:
        raise RuntimeError(f"Tidak dapat menghitung risiko SL dalam mata uang akun: {mt5.last_error()}")
    risk_budget = equity * risk_percent / 100
    raw_volume = min(max_volume, risk_budget / abs(one_lot_loss))
    minimum = Decimal(str(symbol_info.volume_min))
    maximum = Decimal(str(symbol_info.volume_max))
    step = Decimal(str(symbol_info.volume_step))
    requested = min(Decimal(str(raw_volume)), maximum)
    if (
        not minimum.is_finite()
        or not maximum.is_finite()
        or not step.is_finite()
        or minimum <= 0
        or maximum < minimum
        or step <= 0
    ):
        raise RuntimeError("Broker melaporkan kenaikan lot yang tidak valid.")
    steps = ((requested - minimum) / step).to_integral_value(rounding=ROUND_DOWN)
    volume = minimum + (steps * step)
    if volume > requested or volume < minimum:
        raise RuntimeError(
            "Batas risiko terlalu kecil untuk memenuhi lot minimum broker; order dibatalkan."
        )
    volume = float(volume)
    actual_loss = mt5.order_calc_profit(order_type, symbol, volume, entry, stop)
    if actual_loss is None or not math.isfinite(actual_loss) or actual_loss >= 0:
        raise RuntimeError("Tidak dapat memverifikasi risiko order pada SL.")
    if abs(actual_loss) > risk_budget + 1e-8:
        raise RuntimeError("Ukuran order melampaui batas risiko yang diizinkan.")
    return volume, abs(actual_loss)


def execute_signal(
    symbol: str,
    signal: str,
    atr: float,
    candle_time: datetime,
    volume: float = 0.02,
    interval: timedelta = timedelta(hours=1),
    reference_price: float | None = None,
    risk_percent: float = 0.5,
    max_daily_loss_percent: float = 2.0,
    max_spread_atr: float = 0.1,
    max_entry_deviation_atr: float = 0.1,
    require_real_account: bool = True,
) -> dict:
    if signal not in {"BUY", "SELL"}:
        raise RuntimeError(f"Order ditolak: sinyal {signal} bukan BUY atau SELL.")
    if not math.isfinite(atr) or atr <= 0:
        raise RuntimeError("Order ditolak: ATR harus lebih besar dari nol.")
    if (
        not math.isfinite(risk_percent)
        or not 0 < risk_percent <= 0.5
        or not math.isfinite(max_daily_loss_percent)
        or not 0 < max_daily_loss_percent <= 2
    ):
        raise RuntimeError("Batas risiko harus di atas 0; maksimum 0,5% per order dan 2% harian.")
    if (
        not math.isfinite(max_spread_atr)
        or max_spread_atr <= 0
        or not math.isfinite(max_entry_deviation_atr)
        or max_entry_deviation_atr <= 0
    ):
        raise RuntimeError("Batas spread dan deviasi harga harus lebih besar dari nol.")

    mt5 = _load_mt5()
    account = _initialize(mt5)
    try:
        expected_trade_mode = (
            mt5.ACCOUNT_TRADE_MODE_REAL
            if require_real_account
            else mt5.ACCOUNT_TRADE_MODE_DEMO
        )
        expected_account = "REAL" if require_real_account else "DEMO"
        if account.trade_mode != expected_trade_mode:
            raise RuntimeError(
                f"Mode order ini hanya diizinkan saat terminal login ke akun {expected_account}."
            )

        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            raise RuntimeError(f"Simbol broker tidak ditemukan: {symbol}.")
        if symbol_info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
            raise RuntimeError(f"Trading tidak diizinkan penuh untuk simbol {symbol}.")
        if not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Tidak dapat mengaktifkan simbol {symbol}: {mt5.last_error()}")
        if interval <= timedelta(0):
            raise RuntimeError("Timeframe sinyal tidak valid.")
        if candle_time.tzinfo is None:
            candle_time = candle_time.replace(tzinfo=timezone.utc)
        candle_time = candle_time.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        candle_close_time = candle_time + interval
        if candle_close_time > now:
            raise RuntimeError("Candle sinyal belum selesai; order dibatalkan.")
        if now - candle_close_time > interval:
            raise RuntimeError("Sinyal sudah kedaluwarsa; order dibatalkan.")

        positions = mt5.positions_get(symbol=symbol)
        if positions is None:
            raise RuntimeError(f"Tidak dapat memeriksa posisi terbuka: {mt5.last_error()}")
        if positions:
            raise RuntimeError(
                f"Order ditolak: sudah ada posisi terbuka untuk {symbol}; "
                "tutup atau kelola posisi tersebut terlebih dahulu."
            )

        marker = f"XA{candle_time:%y%m%d%H%M}"
        history = mt5.history_orders_get(
            candle_time - timedelta(minutes=2),
            datetime.now(timezone.utc),
        )
        if history is None:
            raise RuntimeError(f"Tidak dapat memeriksa riwayat order: {mt5.last_error()}")
        if any(
            getattr(order, "magic", None) == MAGIC_NUMBER
            and getattr(order, "comment", None) == marker
            for order in history
        ):
            raise RuntimeError(
                "Order untuk candle sinyal ini sudah pernah dikirim; duplikasi dicegah."
            )

        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise RuntimeError(f"Tidak dapat membaca harga broker untuk {symbol}.")
        if not math.isfinite(tick.time):
            raise RuntimeError("Timestamp harga MT5 tidak valid.")
        tick_age = now - datetime.fromtimestamp(tick.time, timezone.utc)
        if tick_age > timedelta(seconds=30) or tick_age < timedelta(seconds=-5):
            raise RuntimeError("Harga MT5 sudah usang; tidak ada order yang dikirim.")
        is_buy = signal == "BUY"
        order_type = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL
        price = tick.ask if is_buy else tick.bid
        spread = tick.ask - tick.bid
        if (
            not math.isfinite(tick.ask)
            or not math.isfinite(tick.bid)
            or tick.bid <= 0
            or tick.ask < tick.bid
            or spread > max_spread_atr * atr
        ):
            raise RuntimeError("Spread MT5 melebihi batas; order dibatalkan.")
        if (
            reference_price is None
            or not math.isfinite(reference_price)
            or reference_price <= 0
        ):
            raise RuntimeError("Harga referensi candle tidak valid.")
        if abs(price - reference_price) > max_entry_deviation_atr * atr:
            raise RuntimeError("Harga broker terlalu jauh dari harga sinyal; order dibatalkan.")
        stop_loss = price - (1.5 * atr) if is_buy else price + (1.5 * atr)
        take_profit = price + (3.0 * atr) if is_buy else price - (3.0 * atr)
        digits = symbol_info.digits
        point = symbol_info.point
        tick_size = Decimal(str(symbol_info.trade_tick_size))
        if not tick_size.is_finite() or tick_size <= 0:
            raise RuntimeError("Broker melaporkan ukuran tick yang tidak valid.")
        price = round(price, digits)
        if is_buy:
            stop_rounding, target_rounding = ROUND_DOWN, ROUND_CEILING
        else:
            stop_rounding, target_rounding = ROUND_CEILING, ROUND_DOWN
        stop_units = (Decimal(str(stop_loss)) / tick_size).to_integral_value(
            rounding=stop_rounding
        )
        target_units = (Decimal(str(take_profit)) / tick_size).to_integral_value(
            rounding=target_rounding
        )
        stop_loss = round(float(stop_units * tick_size), digits)
        take_profit = round(float(target_units * tick_size), digits)
        min_stop_distance = symbol_info.trade_stops_level * point
        if min(abs(price - stop_loss), abs(take_profit - price)) < min_stop_distance:
            raise RuntimeError("Jarak SL/TP lebih dekat daripada batas minimum broker.")

        volume, risk_amount = _risk_limited_volume(
            mt5,
            symbol,
            order_type,
            price,
            stop_loss,
            account.equity,
            volume,
            risk_percent,
            symbol_info,
        )
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        deals = mt5.history_deals_get(day_start, now)
        if deals is None:
            raise RuntimeError(f"Tidak dapat memeriksa rugi hari ini: {mt5.last_error()}")
        realized_today = sum(
            float(getattr(deal, "profit", 0.0))
            + float(getattr(deal, "commission", 0.0))
            + float(getattr(deal, "swap", 0.0))
            + float(getattr(deal, "fee", 0.0))
            for deal in deals
        )
        account_positions = mt5.positions_get()
        if account_positions is None:
            raise RuntimeError(f"Tidak dapat memeriksa P/L posisi akun: {mt5.last_error()}")
        floating_today = sum(
            float(getattr(position, "profit", 0.0))
            + float(getattr(position, "swap", 0.0))
            for position in account_positions
        )
        if not math.isfinite(realized_today) or not math.isfinite(floating_today):
            raise RuntimeError("Data P/L akun tidak valid; order dibatalkan.")
        daily_loss_limit = account.equity * max_daily_loss_percent / 100
        if realized_today + floating_today - risk_amount < -daily_loss_limit:
            raise RuntimeError("Batas rugi harian tercapai; order baru dibatalkan.")

        if symbol_info.filling_mode & mt5.SYMBOL_FILLING_FOK:
            filling_type = mt5.ORDER_FILLING_FOK
        elif symbol_info.filling_mode & mt5.SYMBOL_FILLING_IOC:
            filling_type = mt5.ORDER_FILLING_IOC
        else:
            filling_type = mt5.ORDER_FILLING_RETURN
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": stop_loss,
            "tp": take_profit,
            "deviation": 20,
            "magic": MAGIC_NUMBER,
            "comment": marker,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_type,
        }
        check = mt5.order_check(request)
        if check is None or check.retcode != 0:
            detail = mt5.last_error() if check is None else check.comment
            raise RuntimeError(f"MetaTrader 5 menolak pemeriksaan order: {detail}")

        result = mt5.order_send(request)
        accepted_codes = {
            mt5.TRADE_RETCODE_DONE,
            mt5.TRADE_RETCODE_DONE_PARTIAL,
            mt5.TRADE_RETCODE_PLACED,
        }
        if result is None or result.retcode not in accepted_codes:
            detail = mt5.last_error() if result is None else result.comment
            raise RuntimeError(f"MetaTrader 5 gagal mengirim order: {detail}")
        return {
            "signal": signal,
            "symbol": symbol,
            "volume": volume,
            "price": result.price or price,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "risk_amount": risk_amount,
            "order": result.order,
            "deal": result.deal,
            "comment": result.comment,
        }
    finally:
        mt5.shutdown()
