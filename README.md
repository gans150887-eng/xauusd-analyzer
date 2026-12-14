# XAU/USD Analyzer

Analisis teknikal XAU/USD berbasis candle intraday Alpha Vantage. Script menghitung EMA20/EMA50, RSI14, dan ATR14, lalu mencetak sinyal BUY/SELL atau WAIT. Entry menggunakan harga penutupan candle terakhir yang sudah lengkap; SL memakai 1,5x ATR dan TP memakai 3x ATR (rasio risiko:imbalan 1:2).

## Persiapan

```bash
python -m pip install -r requirements.txt
```

Buat API key Alpha Vantage di situs resminya. Saat dijalankan, script meminta API key secara tersembunyi jika tidak menemukannya dari environment variable `ALPHAVANTAGE_API_KEY` atau file lokal `secrets/apikey.txt` (satu baris berisi key). File key tersebut diabaikan Git dan tidak boleh di-commit:

```bash
export ALPHAVANTAGE_API_KEY="API_KEY_ANDA"
```

Alternatifnya, masukkan key ke `secrets/apikey.txt`.

Jalankan:

```bash
python xauusd_analyzer.py
```

Timeframe default adalah 60 menit. Pilihan lain: `1min`, `5min`, `15min`, `30min`, atau `60min`.

```bash
python xauusd_analyzer.py --interval 15min
python xauusd_analyzer.py --interval 60min --outputsize full
```

Jika Alpha Vantage tidak menyediakan data intraday XAU/USD untuk akun atau endpoint yang digunakan, script akan menampilkan respons kesalahan API.

## Catatan risiko

Ini adalah sinyal teknikal berbasis aturan, bukan jaminan akurasi maupun rekomendasi finansial. Harga, spread, ukuran kontrak, dan eksekusi berbeda antarbroker. Script hanya menganalisis data dan tidak menempatkan order.
