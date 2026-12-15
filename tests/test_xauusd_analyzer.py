import unittest
from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from rich.console import Console

import accurate_gateway
import mt5_gateway
from xauusd_analyzer import (
    add_indicators,
    backtest,
    display_result,
    detect_order_blocks,
    make_console,
    PREMIUM_THEME,
    render_close_chart,
    signal_for,
    test_api_connection,
    validate_bars,
)


class AnalyzerFeatureTests(unittest.TestCase):
    def test_signal_panel_renders_for_all_signal_styles(self):
        base_result = {
            "timestamp": pd.Timestamp.now(tz="UTC"),
            "price": 2300.0,
            "bar_count": 100,
            "first_bar_timestamp": pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=5),
            "ema20": 2298.0,
            "ema50": 2290.0,
            "rsi14": 55.0,
            "atr14": 2.0,
            "adx14": 25.0,
            "macd": 1.0,
            "macd_signal": 0.8,
            "bb_upper": 2310.0,
            "bb_lower": 2280.0,
            "entry": 2300.0,
            "stop_loss": 2297.0,
            "take_profit": 2306.0,
            "signal_reason": None,
            "order_blocks": {"bullish": [], "bearish": []},
            "bars": pd.DataFrame({"close": [2298.0, 2301.0, 2300.0]}),
        }

        for signal in ("BUY", "SELL", "WAIT"):
            result = {
                **base_result,
                "signal": signal,
                "signal_reason": (
                    "Sideways (ADX < 20); tunggu konfirmasi"
                    if signal == "WAIT"
                    else None
                ),
                "entry": None if signal == "WAIT" else base_result["entry"],
                "stop_loss": None if signal == "WAIT" else base_result["stop_loss"],
                "take_profit": None if signal == "WAIT" else base_result["take_profit"],
            }
            output = StringIO()
            console = Console(
                file=output,
                theme=PREMIUM_THEME,
                force_terminal=True,
                color_system="truecolor",
                width=120,
            )

            display_result(result, "60min", console)

            self.assertIn(signal, output.getvalue())
            self.assertNotIn("Risk/reward", output.getvalue())
            self.assertIn("VOB bullish", output.getvalue())

    def test_premium_theme_defines_gold_accent_and_signal_colors(self):
        console = make_console()

        accent = console.get_style("accent").color.get_truecolor()
        self.assertEqual((accent.red, accent.green, accent.blue), (214, 168, 79))
        self.assertEqual(console.get_style("positive").color.name, "green")
        self.assertEqual(console.get_style("negative").color.name, "red")
        self.assertEqual(console.get_style("neutral").color.name, "yellow")

    def test_sideways_adx_forces_wait_even_when_ema_rsi_indicate_buy(self):
        row = pd.Series(
            {
                "ema20": 101.0,
                "ema50": 100.0,
                "close": 102.0,
                "rsi14": 60.0,
                "adx14": 19.9,
            }
        )

        self.assertEqual(signal_for(row), "WAIT")

        row["adx14"] = 20.0
        self.assertEqual(signal_for(row), "BUY")

    def test_order_block_detection_finds_bullish_and_bearish_structure_breaks(self):
        index = pd.date_range("2026-01-01", periods=9, freq="h", tz="UTC")
        bullish_bars = pd.DataFrame(
            {
                "high": [100, 102, 110, 104, 103, 112, 111, 113, 114],
                "low": [98, 97, 96, 98, 97, 99, 100, 101, 102],
                "close": [99, 101, 105, 103, 102, 111, 110, 112, 113],
            },
            index=index,
        )
        bearish_bars = pd.DataFrame(
            {
                "high": [102, 103, 104, 101, 102, 100, 98, 97, 96],
                "low": [98, 97, 90, 96, 97, 95, 89, 90, 91],
                "close": [101, 99, 95, 99, 100, 96, 89, 90, 91],
            },
            index=index,
        )

        bullish = detect_order_blocks(bullish_bars, pivot_length=2)
        bearish = detect_order_blocks(bearish_bars, pivot_length=2)

        self.assertEqual(len(bullish["bullish"]), 1)
        self.assertEqual(bullish["bullish"][0]["bottom"], 96.0)
        self.assertEqual(len(bearish["bearish"]), 1)
        self.assertEqual(bearish["bearish"][0]["top"], 104.0)

    def test_order_block_is_removed_when_price_closes_through_zone(self):
        index = pd.date_range("2026-01-01", periods=7, freq="h", tz="UTC")
        bars = pd.DataFrame(
            {
                "high": [100, 102, 110, 104, 103, 112, 98],
                "low": [98, 97, 96, 98, 97, 99, 94],
                "close": [99, 101, 105, 103, 102, 111, 95],
            },
            index=index,
        )

        zones = detect_order_blocks(bars, pivot_length=2)

        self.assertEqual(zones["bullish"], [])

    def test_accurate_connection_reports_accessible_database_count(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "s": True,
            "d": [{"id": 123, "alias": "Example"}, {"id": 456, "alias": "Other"}],
        }

        with patch("accurate_gateway.requests.get", return_value=response) as get:
            result = accurate_gateway.test_connection("test-access-token")

        self.assertEqual(result["database_count"], 2)
        self.assertEqual(
            get.call_args.kwargs["headers"]["Authorization"],
            "Bearer test-access-token",
        )
        self.assertEqual(get.call_args.kwargs["timeout"], 20)

    def test_accurate_get_database_list_returns_ids_and_aliases(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "s": True,
            "d": [{"id": 123, "alias": "Example"}, {"id": 456, "alias": "Other"}],
        }

        with patch("accurate_gateway.requests.get", return_value=response):
            databases = accurate_gateway.get_databases("test-access-token")

        self.assertEqual(databases[0], {"id": 123, "alias": "Example"})
        self.assertEqual(len(databases), 2)

    def test_accurate_get_database_list_rejects_malformed_entries(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {"s": True, "d": [{"id": 123}]}

        with patch("accurate_gateway.requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "format tidak valid"):
                accurate_gateway.get_databases("test-access-token")

    def test_accurate_connection_rejects_invalid_token_without_echoing_it(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {"s": False, "d": ["Invalid access token"]}

        with patch("accurate_gateway.requests.get", return_value=response):
            with self.assertRaisesRegex(
                RuntimeError,
                "Invalid access token",
            ) as error:
                accurate_gateway.test_connection("secret-access-token")

        self.assertNotIn("secret-access-token", str(error.exception))

    def make_fake_mt5(self, history=(), trade_mode=2):
        fake = SimpleNamespace()
        fake.ACCOUNT_TRADE_MODE_REAL = 2
        fake.ACCOUNT_TRADE_MODE_DEMO = 0
        fake.SYMBOL_TRADE_MODE_FULL = 4
        fake.SYMBOL_FILLING_FOK = 1
        fake.SYMBOL_FILLING_IOC = 2
        fake.ORDER_FILLING_FOK = 0
        fake.ORDER_FILLING_IOC = 1
        fake.ORDER_FILLING_RETURN = 2
        fake.TRADE_ACTION_DEAL = 1
        fake.ORDER_TYPE_BUY = 0
        fake.ORDER_TYPE_SELL = 1
        fake.ORDER_TIME_GTC = 0
        fake.TRADE_RETCODE_DONE = 10009
        fake.TRADE_RETCODE_DONE_PARTIAL = 10010
        fake.TRADE_RETCODE_PLACED = 10008
        fake.initialize = lambda: True
        fake.shutdown = lambda: None
        fake.last_error = lambda: (0, "ok")
        fake.account_info = lambda: SimpleNamespace(
            trade_mode=trade_mode,
            trade_allowed=True,
            equity=10000.0,
        )
        fake.terminal_info = lambda: SimpleNamespace(
            connected=True,
            trade_allowed=True,
        )
        fake.symbol_info = lambda symbol: SimpleNamespace(
            trade_mode=fake.SYMBOL_TRADE_MODE_FULL,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            digits=2,
            point=0.01,
            trade_tick_size=0.01,
            trade_stops_level=10,
            filling_mode=fake.SYMBOL_FILLING_FOK,
        )
        fake.symbol_select = lambda symbol, selected: True
        fake.positions_get = lambda **kwargs: ()
        fake.history_orders_get = lambda start, end: history
        fake.symbol_info_tick = lambda symbol: SimpleNamespace(
            ask=2300.0,
            bid=2299.9,
            time=datetime.now(timezone.utc).timestamp(),
        )
        fake.order_calc_profit = lambda order_type, symbol, volume, entry, stop: (
            (stop - entry) * volume * 100
            if order_type == fake.ORDER_TYPE_BUY
            else (entry - stop) * volume * 100
        )
        fake.history_deals_get = lambda start, end: ()
        fake.order_check = lambda request: SimpleNamespace(retcode=0, comment="ok")
        fake.order_send = lambda request: SimpleNamespace(
            retcode=fake.TRADE_RETCODE_DONE,
            price=request["price"],
            order=123,
            deal=456,
            comment="done",
        )
        return fake

    def test_mt5_live_order_caps_volume_and_attaches_stop_and_target(self):
        fake = self.make_fake_mt5()
        candle_time = datetime.now(timezone.utc) - timedelta(hours=1, minutes=5)

        with patch("mt5_gateway._load_mt5", return_value=fake):
            result = mt5_gateway.execute_signal(
                "XAUUSDm",
                "BUY",
                atr=2.0,
                candle_time=candle_time,
                volume=0.02,
                reference_price=2300.0,
            )

        self.assertEqual(result["volume"], 0.02)
        self.assertEqual(result["price"], 2300.0)
        self.assertEqual(result["stop_loss"], 2297.0)
        self.assertEqual(result["take_profit"], 2306.0)

    def test_mt5_live_order_refuses_demo_account(self):
        fake = self.make_fake_mt5(trade_mode=0)

        with patch("mt5_gateway._load_mt5", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "akun REAL"):
                mt5_gateway.execute_signal(
                    "XAUUSDm",
                    "BUY",
                    atr=2.0,
                    candle_time=datetime.now(timezone.utc),
                    volume=0.02,
                )

    def test_mt5_live_order_prevents_duplicate_candle_order(self):
        candle_time = datetime.now(timezone.utc) - timedelta(hours=1, minutes=5)
        marker = f"XA{candle_time:%y%m%d%H%M}"
        old_order = SimpleNamespace(
            magic=mt5_gateway.MAGIC_NUMBER,
            comment=marker,
        )
        fake = self.make_fake_mt5(history=(old_order,))
        fake.order_send = lambda request: self.fail("duplicate order should not be sent")

        with patch("mt5_gateway._load_mt5", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "duplikasi dicegah"):
                mt5_gateway.execute_signal(
                    "XAUUSDm",
                    "BUY",
                    atr=2.0,
                    candle_time=candle_time,
                    volume=0.02,
                    reference_price=2300.0,
                )

    def test_mt5_demo_order_is_allowed_only_when_demo_mode_is_explicit(self):
        fake = self.make_fake_mt5(trade_mode=0)

        with patch("mt5_gateway._load_mt5", return_value=fake):
            result = mt5_gateway.execute_signal(
                "XAUUSDm",
                "BUY",
                atr=2.0,
                candle_time=datetime.now(timezone.utc) - timedelta(hours=1, minutes=5),
                volume=0.02,
                reference_price=2300.0,
                require_real_account=False,
            )

        self.assertEqual(result["volume"], 0.02)

    def test_mt5_live_order_rejects_stale_signal(self):
        fake = self.make_fake_mt5()

        with patch("mt5_gateway._load_mt5", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "kedaluwarsa"):
                mt5_gateway.execute_signal(
                    "XAUUSDm",
                    "BUY",
                    atr=2.0,
                    candle_time=datetime.now(timezone.utc) - timedelta(hours=2),
                    volume=0.02,
                    reference_price=2300.0,
                )

    def test_mt5_live_order_rejects_excessive_spread(self):
        fake = self.make_fake_mt5()
        fake.symbol_info_tick = lambda symbol: SimpleNamespace(
            ask=2300.0,
            bid=2299.0,
            time=datetime.now(timezone.utc).timestamp(),
        )

        with patch("mt5_gateway._load_mt5", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "Spread MT5"):
                mt5_gateway.execute_signal(
                    "XAUUSDm",
                    "BUY",
                    atr=2.0,
                    candle_time=datetime.now(timezone.utc) - timedelta(hours=1, minutes=5),
                    volume=0.02,
                    reference_price=2300.0,
                )

    def test_mt5_live_order_reduces_lot_to_risk_budget(self):
        fake = self.make_fake_mt5()
        fake.account_info = lambda: SimpleNamespace(
            trade_mode=fake.ACCOUNT_TRADE_MODE_REAL,
            trade_allowed=True,
            equity=1000.0,
        )
        candle_time = datetime.now(timezone.utc) - timedelta(hours=1, minutes=5)

        with patch("mt5_gateway._load_mt5", return_value=fake):
            result = mt5_gateway.execute_signal(
                "XAUUSDm",
                "BUY",
                atr=2.0,
                candle_time=candle_time,
                volume=0.02,
                reference_price=2300.0,
            )

        self.assertEqual(result["volume"], 0.01)
        self.assertLessEqual(result["risk_amount"], 5.0)

    def test_mt5_live_order_stops_when_daily_loss_limit_would_be_exceeded(self):
        fake = self.make_fake_mt5()
        fake.history_deals_get = lambda start, end: (
            SimpleNamespace(profit=-200.0, commission=0.0, swap=0.0, fee=0.0),
        )
        fake.order_send = lambda request: self.fail("daily loss guard should prevent order")
        candle_time = datetime.now(timezone.utc) - timedelta(hours=1, minutes=5)

        with patch("mt5_gateway._load_mt5", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "rugi harian"):
                mt5_gateway.execute_signal(
                    "XAUUSDm",
                    "BUY",
                    atr=2.0,
                    candle_time=candle_time,
                    volume=0.02,
                    reference_price=2300.0,
                )

    def test_mt5_candle_fetch_uses_requested_broker_symbol_and_timeframe(self):
        fake = self.make_fake_mt5()
        fake.TIMEFRAME_M5 = 5
        fake.copy_rates_from_pos = lambda symbol, timeframe, start, count: [
            {
                "time": int(datetime.now(timezone.utc).timestamp()) - 600,
                "open": 2300.0,
                "high": 2302.0,
                "low": 2298.0,
                "close": 2301.0,
            }
        ]

        with patch("mt5_gateway._load_mt5", return_value=fake):
            bars = mt5_gateway.fetch_bars("XAUUSDm", "5min", 5000)

        self.assertEqual(len(bars), 1)
        self.assertEqual(list(bars.columns), ["open", "high", "low", "close"])

    def test_api_connection_checks_xau_usd_price(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "meta": {"symbol": "XAU/USD"},
            "values": [{"datetime": "2026-12-14 15:00:00", "close": "2300.25"}],
        }
        session = unittest.mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response

        with patch("xauusd_analyzer.requests.Session", return_value=session):
            result = test_api_connection("test-api-key")

        self.assertEqual(result["symbol"], "XAU/USD")
        self.assertEqual(result["price"], "2300.25")
        self.assertTrue(session.get.call_args.args[0].startswith("https://"))
        self.assertEqual(session.get.call_args.kwargs["params"]["apikey"], "test-api-key")
        self.assertEqual(session.get.call_args.kwargs["params"]["outputsize"], 1)

    def test_api_error_does_not_expose_key_in_message(self):
        response = unittest.mock.Mock()
        response.status_code = 400
        response.json.return_value = {"status": "error", "message": "Invalid API key"}
        session = unittest.mock.MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response

        with patch("xauusd_analyzer.requests.Session", return_value=session):
            with self.assertRaisesRegex(RuntimeError, "Invalid API key") as error:
                test_api_connection("secret-test-key")

        self.assertNotIn("secret-test-key", str(error.exception))

    def test_analysis_reports_actual_available_bar_count(self):
        closes = pd.Series(range(100, 160), dtype=float)
        bars = pd.DataFrame(
            {
                "open": closes.to_list(),
                "high": (closes + 1).to_list(),
                "low": (closes - 1).to_list(),
                "close": closes.to_list(),
            },
            index=pd.date_range("2026-01-01", periods=len(closes), freq="h", tz="UTC"),
        )

        from xauusd_analyzer import analyze

        result = analyze(bars)

        self.assertEqual(result["bar_count"], len(bars))
        self.assertEqual(result["first_bar_timestamp"], bars.index[0])

    def test_candle_validation_rejects_duplicate_timestamps(self):
        timestamp = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=2)
        bars = pd.DataFrame(
            {
                "open": [100.0, 100.0],
                "high": [101.0, 101.0],
                "low": [99.0, 99.0],
                "close": [100.0, 100.0],
            },
            index=[timestamp, timestamp],
        )

        with self.assertRaisesRegex(RuntimeError, "duplicate"):
            validate_bars(bars, "60min", min_count=1)

    def test_candle_validation_rejects_inconsistent_ohlc(self):
        timestamp = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=2)
        bars = pd.DataFrame(
            {
                "open": [100.0],
                "high": [99.0],
                "low": [98.0],
                "close": [100.0],
            },
            index=[timestamp],
        )

        with self.assertRaisesRegex(RuntimeError, "inconsistent OHLC"):
            validate_bars(bars, "60min", min_count=1)

    def test_full_request_uses_provider_max_and_keeps_returned_data(self):
        values = []
        for offset in range(65):
            timestamp = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(hours=offset)
            values.append(
                {
                    "datetime": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                    "open": "2300",
                    "high": "2302",
                    "low": "2298",
                    "close": "2301",
                }
            )

        with patch(
            "xauusd_analyzer.request_time_series",
            return_value={"values": values},
        ) as request:
            from xauusd_analyzer import fetch_bars

            bars = fetch_bars("test-api-key", "60min", "full")

        request.assert_called_once_with("test-api-key", "1h", 5000)
        self.assertEqual(len(bars), 65)
        self.assertEqual(bars.attrs["requested_outputsize"], "full")

    def test_indicators_include_macd_and_bollinger_bands(self):
        closes = pd.Series(range(100, 160), dtype=float)
        bars = pd.DataFrame(
            {
                "open": closes.to_list(),
                "high": (closes + 1).to_list(),
                "low": (closes - 1).to_list(),
                "close": closes.to_list(),
            },
            index=pd.date_range("2026-01-01", periods=len(closes), freq="h", tz="UTC"),
        )

        result = add_indicators(bars)

        self.assertIn("macd_signal", result)
        self.assertIn("adx14", result)
        self.assertIn("bb_upper", result)
        self.assertIn("bb_lower", result)
        self.assertGreater(result["bb_upper"].iloc[-1], result["bb_lower"].iloc[-1])

    def test_chart_contains_price_axis_and_requested_recent_points(self):
        bars = pd.DataFrame({"close": [100.0, 101.0, 99.0, 102.0, 98.0]})

        chart = render_close_chart(bars, points=3)

        self.assertIn("102.00", chart)
        self.assertIn("3 candle terakhir", chart)
        self.assertTrue(chart.rstrip().endswith("3 candle terakhir"))

    def test_backtest_uses_stop_loss_when_same_candle_hits_stop_and_target(self):
        index = pd.date_range("2026-01-01", periods=52, freq="h", tz="UTC")
        rows = pd.DataFrame(
            {
                "open": [100.0] * 52,
                "high": [101.0] * 52,
                "low": [99.0] * 52,
                "close": [100.0] * 52,
                "ema20": [99.0] * 52,
                "ema50": [98.0] * 52,
                "rsi14": [60.0] * 52,
                "adx14": [25.0] * 52,
                "atr14": [2.0] * 52,
            },
            index=index,
        )
        rows.loc[index[50], ["high", "low"]] = [107.0, 96.0]
        rows.loc[index[50]:, "rsi14"] = 50.0

        with patch("xauusd_analyzer.add_indicators", return_value=rows):
            result = backtest(rows)

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["trades"][0]["reason"], "SL")
        self.assertAlmostEqual(result["trades"][0]["return_pct"], -3.0)


if __name__ == "__main__":
    unittest.main()
