import unittest
from unittest.mock import patch

import pandas as pd

from xauusd_analyzer import (
    add_indicators,
    backtest,
    render_close_chart,
    test_api_connection,
)


class AnalyzerFeatureTests(unittest.TestCase):
    def test_api_connection_checks_xau_usd_price(self):
        response = unittest.mock.Mock()
        response.status_code = 200
        response.json.return_value = {
            "meta": {"symbol": "XAU/USD"},
            "values": [{"datetime": "2026-12-14 15:00:00", "close": "2300.25"}],
        }

        with patch("xauusd_analyzer.requests.get", return_value=response) as get:
            result = test_api_connection("test-api-key")

        self.assertEqual(result["symbol"], "XAU/USD")
        self.assertEqual(result["price"], "2300.25")
        self.assertEqual(get.call_args.kwargs["params"]["apikey"], "test-api-key")
        self.assertEqual(get.call_args.kwargs["params"]["outputsize"], 1)

    def test_api_error_does_not_expose_key_in_message(self):
        response = unittest.mock.Mock()
        response.status_code = 400
        response.json.return_value = {"status": "error", "message": "Invalid API key"}

        with patch("xauusd_analyzer.requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "Invalid API key") as error:
                test_api_connection("secret-test-key")

        self.assertNotIn("secret-test-key", str(error.exception))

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
