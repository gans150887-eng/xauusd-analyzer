# XAU/USD Analyzer

Analisis teknikal XAU/USD berbasis candle intraday Twelve Data. Terminal Rich menampilkan sinyal BUY/SELL atau WAIT, grafik harga teks, EMA20/EMA50, RSI14, ATR14, MACD, dan Bollinger Bands. Sinyal tetap mengikuti aturan EMA/RSI; MACD dan Bollinger Bands hanya informasi tambahan. Entry sinyal memakai penutupan candle terakhir yang sudah lengkap; SL memakai 1,5x ATR dan TP memakai 3x ATR (rasio risiko:imbalan 1:2).

## Persiapan

```bash
python -m pip install -r requirements.txt
```

Buat API key Twelve Data di situs resminya. Saat dijalankan, script meminta API key secara tersembunyi jika tidak menemukannya dari environment variable `TWELVEDATA_API_KEY` atau file lokal `secrets/apikey.txt` (satu baris berisi key). File key tersebut diabaikan Git dan tidak boleh di-commit:

```bash
export TWELVEDATA_API_KEY="API_KEY_ANDA"
```

Alternatifnya, masukkan key ke `secrets/apikey.txt`.

Uji koneksi API dan pastikan endpoint mengembalikan harga XAU/USD:

```bash
python xauusd_analyzer.py --test-connection
```

Opsi ini memakai key dari environment variable atau file key di atas; jika belum tersedia, key diminta secara tersembunyi. Jangan bagikan atau commit API key.

Jalankan:

```bash
python xauusd_analyzer.py
```

Timeframe default adalah 60 menit. Pilihan lain: `1min`, `5min`, `15min`, `30min`, atau `60min`. Opsi `--outputsize compact` meminta 100 candle, sedangkan `--outputsize full` meminta maksimal 5.000 candle dari Twelve Data.

```bash
python xauusd_analyzer.py --interval 15min
python xauusd_analyzer.py --interval 60min --outputsize full
python xauusd_analyzer.py --interval 60min --outputsize full --chart-bars 80
```

Laporan backtest diaktifkan dengan `--backtest`. Simulasi menggunakan aturan sinyal dan SL/TP strategi, masuk pada harga open candle berikutnya, dan menganggap SL tercapai lebih dulu jika SL dan TP tersentuh dalam candle yang sama. Laporan merangkum transaksi tertutup, win rate, return gabungan, drawdown, serta profit factor; posisi yang masih terbuka ditampilkan terpisah. Spread, komisi, swap, dan slippage tidak dihitung, sehingga hasil historis bukan prediksi performa ke depan.

```bash
python xauusd_analyzer.py --interval 60min --outputsize full --backtest
```

Jika Twelve Data tidak menyediakan data intraday XAU/USD untuk akun atau endpoint yang digunakan, script akan menampilkan respons kesalahan API.

## Catatan risiko

Sinyal teknikal berbasis aturan ini dapat keliru, tidak menjamin hasil, dan bukan rekomendasi finansial. Harga, spread, ukuran kontrak, dan eksekusi berbeda antarbroker. Script hanya menganalisis data dan tidak menempatkan order.
