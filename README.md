# XAU/USD Analyzer

Analisis teknikal XAU/USD berbasis candle intraday Twelve Data. Terminal Rich menampilkan sinyal BUY/SELL atau WAIT, grafik harga teks, EMA20/EMA50, RSI14, ATR14, ADX14, MACD, Bollinger Bands, dan zona order block bullish/bearish (VOB-style). Zona dibentuk saat harga menembus pivot struktur terkonfirmasi, memakai rentang candle ekstrem sejak pivot, lalu dihapus saat candle ditutup melewati sisi invalidasinya. Ini deteksi zona struktur—bukan pengukuran order flow/volume nyata. Sinyal BUY/SELL mengikuti EMA/RSI dan hanya aktif saat ADX14 >= 20; ADX di bawah 20 dianggap sideways dan menghasilkan WAIT. MACD, Bollinger Bands, dan zona VOB adalah informasi tambahan, tidak mengubah sinyal atau aturan order. Entry sinyal memakai penutupan candle terakhir yang sudah lengkap; SL memakai 1,5x ATR dan TP memakai 3x ATR. Tampilan tidak mencantumkan rasio risk/reward.

Tampilan terminal memakai palet gelap cyan/emas dengan BUY hijau, SELL merah, dan WAIT kuning. Font CLI mengikuti pengaturan terminal yang digunakan dan tidak dapat diganti oleh Rich.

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

Uji koneksi Accurate Online secara terpisah memakai OAuth access token yang sudah Anda peroleh dari Accurate:

```bash
export ACCURATE_ACCESS_TOKEN="ACCESS_TOKEN_ANDA"
python xauusd_analyzer.py --test-accurate
```

Di PowerShell gunakan `$env:ACCURATE_ACCESS_TOKEN = "ACCESS_TOKEN_ANDA"`. Jika variabel belum diatur, aplikasi meminta token secara tersembunyi. Pemeriksaan memanggil endpoint daftar data usaha (`db-list.do`) dan hanya menampilkan jumlah data usaha yang dapat diakses; tidak membaca atau mengubah transaksi.

Untuk mengambil dan menampilkan ID serta nama/alias data usaha yang diizinkan token:

```bash
python xauusd_analyzer.py --accurate-databases
```

Perintah ini menggunakan GET `https://account.accurate.id/api/db-list.do` dan tidak membaca atau mengubah transaksi.

Jalankan:

```bash
python xauusd_analyzer.py
```

Timeframe default adalah 60 menit. Pilihan lain: `1min`, `5min`, `15min`, `30min`, atau `60min`. Secara default aplikasi meminta maksimal 5.000 candle (`--outputsize full`) dan memakai semua candle valid yang dikembalikan Twelve Data. API dapat membatasi jumlah aktual menurut instrumen, paket, atau kuota; jumlah dan waktu candle yang diterima tampil di ringkasan. Tidak ada retry otomatis jika batas API tercapai, agar kuota tidak terpakai berulang. Gunakan `--outputsize compact` untuk meminta 100 candle dan mengurangi pemakaian API.

```bash
python xauusd_analyzer.py --interval 15min
python xauusd_analyzer.py --interval 60min --outputsize full
python xauusd_analyzer.py --interval 60min --outputsize full --chart-bars 80
```

Laporan backtest diaktifkan dengan `--backtest`. Simulasi menggunakan aturan sinyal dan SL/TP strategi, masuk pada harga open candle berikutnya, dan menganggap SL tercapai lebih dulu jika SL dan TP tersentuh dalam candle yang sama. Laporan merangkum transaksi tertutup, win rate, return gabungan, drawdown, serta profit factor; posisi yang masih terbuka ditampilkan terpisah. Spread, komisi, swap, dan slippage tidak dihitung, sehingga hasil historis bukan prediksi performa ke depan.

```bash
python xauusd_analyzer.py --interval 60min --outputsize full --backtest
```

## MetaTrader 5

Eksekusi order MT5 opsional dan memerlukan Windows, Python yang kompatibel dengan paket MetaTrader5, serta terminal MT5 broker yang sudah terbuka dan login. Pasang paket di environment Python yang sama:

```bash
python -m pip install MetaTrader5
```

Mode analisis normal tidak mengirim order. `--execute-demo` mengizinkan pengujian order hanya pada akun MT5 DEMO; `--execute-live` mengirim order sungguhan hanya pada akun REAL. Kedua mode mengambil candle dari terminal MT5 untuk simbol broker yang sama dengan order (tidak memakai Twelve Data untuk sinyal eksekusi). Keduanya hanya berjalan saat perintah dipanggil dan sinyal terakhir BUY/SELL. Ukuran lot dihitung dari risiko maksimum 0,5% ekuitas, dengan batas maksimum `0.02` lot secara default; SL 1,5x ATR dan TP 3x ATR. Ubah batas lot dengan `--lot-size`; risiko per order dapat diturunkan dengan `--risk-percent` (maksimum 0,5%) dan rugi harian dengan `--max-daily-loss-percent` (maksimum 2%). Order ditolak jika sinyal/candle/harga MT5 kedaluwarsa, spread atau selisih harga terlalu besar, risiko melewati batas, ada posisi terbuka pada simbol, atau candle yang sama pernah dikirim.

Batas rugi harian memperhitungkan deal hari ini dan P/L berjalan dari posisi akun; P/L berjalan posisi yang dibuka sebelum hari ini ikut dihitung secara konservatif. Penghitungan risiko lot bergantung pada estimasi profit/loss MT5 untuk spesifikasi kontrak broker.

```bash
python xauusd_analyzer.py --interval 60min --execute-live
python xauusd_analyzer.py --interval 60min --execute-demo
python xauusd_analyzer.py --interval 60min --execute-live --symbol XAUUSDm --lot-size 0.02 --risk-percent 0.5 --max-daily-loss-percent 2
python xauusd_analyzer.py --positions --symbol XAUUSDm
```

Terminal MT5 harus tetap berjalan; `--positions` menampilkan posisi dan P/L yang dilaporkan broker. Fitur ini tidak memantau terus-menerus atau mengubah/menutup posisi. Uji terlebih dahulu dengan `--execute-demo`. Verifikasi akun, simbol, harga, lot, SL, dan TP sebelum `--execute-live`; transaksi live dapat menimbulkan kerugian dan tidak dijamin menguntungkan.

Jika Twelve Data tidak menyediakan data intraday XAU/USD untuk akun atau endpoint yang digunakan, script akan menampilkan respons kesalahan API.

## Catatan risiko

Sinyal teknikal berbasis aturan ini dapat keliru, tidak menjamin hasil, dan bukan rekomendasi finansial. Harga, spread, ukuran kontrak, dan eksekusi berbeda antarbroker. Tanpa `--execute-demo` atau `--execute-live`, script hanya menganalisis data; transaksi live hanya dapat dikirim lewat `--execute-live`.
