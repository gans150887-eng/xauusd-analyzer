"""Optional MetaTrader 5 order execution and position lookup."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from importlib import import_module


MAGIC_NUMBER = 15088701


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


def _validate_volume(volume: float, symbol_info) -> float:
    amount = Decimal(str(volume))
    minimum = Decimal(str(symbol_info.volume_min))
    maximum = Decimal(str(symbol_info.volume_max))
    step = Decimal(str(symbol_info.volume_step))
    if amount < minimum or amount > maximum:
        raise RuntimeError(
            f"Lot {amount} di luar batas broker ({minimum} sampai {maximum})."
        )
    if step <= 0 or (amount - minimum) % step != 0:
        raise RuntimeError(f"Lot {amount} tidak sesuai kenaikan volume broker {step}.")
    return float(amount)


def execute_signal(
    symbol: str,
    signal: str,
    atr: float,
    candle_time: datetime,
    volume: float = 0.02,
) -> dict:
    if signal not in {"BUY", "SELL"}:
        raise RuntimeError(f"Order ditolak: sinyal {signal} bukan BUY atau SELL.")
    if atr <= 0:
        raise RuntimeError("Order ditolak: ATR harus lebih besar dari nol.")

    mt5 = _load_mt5()
    account = _initialize(mt5)
    try:
        if account.trade_mode != mt5.ACCOUNT_TRADE_MODE_REAL:
            raise RuntimeError("Order live hanya diizinkan saat terminal login ke akun REAL.")

        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            raise RuntimeError(f"Simbol broker tidak ditemukan: {symbol}.")
        if symbol_info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
            raise RuntimeError(f"Trading tidak diizinkan penuh untuk simbol {symbol}.")
        if not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Tidak dapat mengaktifkan simbol {symbol}: {mt5.last_error()}")
        volume = _validate_volume(volume, symbol_info)

        positions = mt5.positions_get(symbol=symbol)
        if positions is None:
            raise RuntimeError(f"Tidak dapat memeriksa posisi terbuka: {mt5.last_error()}")
        if positions:
            raise RuntimeError(
                f"Order ditolak: sudah ada posisi terbuka untuk {symbol}; "
                "tutup atau kelola posisi tersebut terlebih dahulu."
            )

        if candle_time.tzinfo is None:
            candle_time = candle_time.replace(tzinfo=timezone.utc)
        candle_time = candle_time.astimezone(timezone.utc)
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
        is_buy = signal == "BUY"
        order_type = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL
        price = tick.ask if is_buy else tick.bid
        stop_loss = price - (1.5 * atr) if is_buy else price + (1.5 * atr)
        take_profit = price + (3.0 * atr) if is_buy else price - (3.0 * atr)
        digits = symbol_info.digits
        point = symbol_info.point
        price = round(price, digits)
        stop_loss = round(stop_loss, digits)
        take_profit = round(take_profit, digits)
        min_stop_distance = symbol_info.trade_stops_level * point
        if min(abs(price - stop_loss), abs(take_profit - price)) < min_stop_distance:
            raise RuntimeError("Jarak SL/TP lebih dekat daripada batas minimum broker.")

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
            "order": result.order,
            "deal": result.deal,
            "comment": result.comment,
        }
    finally:
        mt5.shutdown()
