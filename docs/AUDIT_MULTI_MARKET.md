# Audit Mendalam SMC-Prompt-CLI — Multi-market

Tanggal audit: 1 Desember 2026  
Basis: `smc-prompt-cli-main.zip` yang diunggah pengguna.  
Ruang lingkup: struktur kode, provider, normalisasi candle, algoritma SMC, trade-plan/review, dan test suite. Audit ini belum mengubah source code.

## 1. Baseline

- 93 entri file dalam arsip ZIP.
- 24 modul Python di `smc_prompt/`.
- 24 file test.
- 417 test berhasil dijalankan (`pytest -q`).
- Dukungan provider yang dideklarasikan: Binance Futures, Bitunix Futures, MEXC Futures, Gate.io Futures, Twelve Data, dan OANDA.
- Tidak dilakukan validasi API live seluruh provider; hasil test lokal tidak membuktikan kompatibilitas endpoint terkini.

## 2. Temuan prioritas kritis/tinggi

### P0 — Durasi candle salah pada sejumlah interval provider

`provider_base.candle_delta()` hanya memetakan `1m, 5m, 15m, 30m, 1h, 2h, 4h, 1d, 1w, 1M`. Interval lain jatuh ke fallback satu jam.

Namun provider tertentu menerima interval yang tidak ada di map tersebut:
- Bitunix: `6h`, `8h`, `12h`, `3d`.
- Gate.io: `3m`, `6h`, `8h`, `12h`, `7d`, `30d`.
- Twelve Data: `2h` tersedia (sudah terpetakan sebagai fallback satu jam, jadi durasinya juga salah).

Bitunix, MEXC, Gate.io, dan Twelve Data menggunakan `open_time + candle_delta` untuk menghitung `close_time` dan status `is_closed`. Dampak: candle yang sebenarnya masih terbuka bisa dianggap closed (contoh 6h/12h/3d), atau candle closed terlambat diakui (contoh 3m). Ini dapat memasukkan candle parsial ke analisis struktur dan menghasilkan sinyal yang tidak valid.

Rekomendasi: gunakan durasi provider-native yang lengkap, dan untuk interval kalender (`1M`, serta sesi harian/mingguan provider tertentu) gunakan aturan boundary spesifik provider, bukan durasi tetap generik. Tambahkan tes closure untuk setiap pasangan provider × interval yang didukung.

### P2 — Lifecycle OB perlu didefinisikan konsisten dengan FVG confirmation

Implementasi memulai pemeriksaan mitigasi dari candle setelah FVG selesai terbentuk (`fvg.index + 1`), bukan langsung setelah base candle. Ini dapat menjadi definisi yang benar jika OB baru dianggap POI aktif setelah displacement/FVG terkonfirmasi. Namun `birth_time` tetap menunjuk ke base candle, sehingga istilah "lahir" dan "aktif/terkonfirmasi" perlu dipisahkan secara eksplisit.

Rekomendasi: pertahankan mitigasi pasca-konfirmasi FVG, tetapi dokumentasikan dua timestamp (base/origin dan confirmation/activation) agar tidak disalahartikan sebagai bug atau sebagai POI aktif sebelum displacement selesai.

### P1 — Fallback OB menciptakan OB tanpa candle lawan arah

Jika tidak ditemukan candle bearish sebelum bullish FVG (atau bullish sebelum bearish FVG), fungsi tetap memilih candle dengan low terendah/high tertinggi sebagai base. Ini dapat memberi label OB pada candle yang tidak memenuhi definisi base candle dalam glossary README.

Rekomendasi: default konservatif adalah tidak menerbitkan OB bila tidak ada candle lawan arah yang valid. Jika fallback ingin dipertahankan, beri status/label terpisah dan jangan menyebutnya OB tervalidasi.

### P1 — Outside bar swing dapat kehilangan salah satu ekstrem

`detect_swings()` memakai `if is_high: ... elif is_low: ...`. Jika satu candle sekaligus menjadi fractal high dan fractal low, hanya swing high yang dicatat. Low ekstrem candle tersebut hilang tanpa peringatan.

Rekomendasi: tetapkan kebijakan eksplisit untuk outside bar (dua pivot dengan urutan deterministik, atau tandai sebagai ambiguous dan keluarkan dari skeleton). Tambahkan test khusus.

### P1 — First-touch SL/TP dalam candle yang sama tidak dapat diketahui urutannya

`compute_excursion()` memeriksa high/low OHLC per candle. Jika satu candle menyentuh SL dan TP, kode memasukkan kedua event pada timestamp candle yang sama, lalu urutan stabil mengikuti urutan append (SL lebih dahulu). OHLC tidak menyediakan urutan intrabar.

Dampak: status stopped-out/TP dan first-touch sequence dapat tampak pasti padahal urutan sebenarnya tidak diketahui.

Rekomendasi: keluarkan status `AMBIGUOUS_SAME_CANDLE` jika SL dan TP tersentuh pada candle yang sama; untuk resolusi lebih akurat, gunakan data timeframe lebih rendah atau trade/tick data. Jangan mengasumsikan SL atau TP lebih dahulu.

## 3. Temuan desain multi-market

### P1 — Klaim target pasar lebih luas daripada cakupan provider saat ini

- Crypto providers yang tersedia adalah USDT-M futures; bukan cakupan universal seluruh spot altcoin.
- Binance adapter memakai endpoint Futures (`/fapi/...`), sehingga `BTCUSD` literal tidak otomatis berarti BTC/USD spot. Pasangan yang paling jelas didukung pada jalur ini adalah kontrak seperti `BTCUSDT`.
- Forex generik dipetakan memakai heuristik enam huruf (contoh `EURUSD`), sedangkan XAUUSD memiliki mapping eksplisit. Ketersediaan instrumen tetap bergantung pada katalog masing-masing provider/account.

Rekomendasi: buat registry instrumen dengan `asset_class`, `market_type`, `base`, `quote`, provider symbol, contract type, session calendar, volume semantics, dan tick size. Nyatakan secara eksplisit apakah simbol adalah spot, CFD, atau futures; jangan menyamakan BTCUSD dengan BTCUSDT.

### P1 — Normalisasi waktu masih berbasis durasi sederhana

OANDA menggunakan flag `complete` sebagai sumber kebenaran candle closure, yang baik. Tetapi `close_time` masih diturunkan dari durasi tetap. Untuk candle harian/mingguan/bulanan, batas sesi provider dan kalender dapat berbeda dari durasi 24 jam/7 hari/30 hari. `review_renderer` menggunakan `close_time` sebagai akhir sesi.

Rekomendasi: simpan boundary/close time aktual bila provider menyediakannya; pisahkan `is_closed` dari perkiraan `close_time`; uji DST dan candle calendar-boundary.

### P2 — Volume lintas aset harus tetap dipisahkan semantiknya

OANDA secara benar menonaktifkan relative volume karena field volumenya berupa tick count, bukan volume transaksi. Twelve Data untuk metal juga melaporkan volume nol. Namun provider crypto/FX tidak boleh dibandingkan dengan satu ambang volume yang sama tanpa metadata unit/semantik.

Rekomendasi: gunakan `volume_kind` (trade/base/quote/tick/none) dan hanya hitung relative volume bila jenis data valid dan konsisten dalam satu seri.

### P2 — Benchmark BTC hardcoded ke BTCUSDT

Konteks benchmark altcoin dibangun dengan simbol BTCUSDT. Ini dapat berguna untuk pasar altcoin USDT-M, tetapi perlu label basis quote/venue dan validasi bahwa benchmark sepadan dengan market yang dianalisis.

Rekomendasi: konfigurasi benchmark berdasarkan quote/market type, misalnya BTCUSDT untuk USDT-M; tampilkan sumber, timestamp, dan fallback bila tidak tersedia.

## 4. Temuan metodologi / kualitas fakta

- ATR memakai konversi `Decimal -> float -> pandas float64 -> Decimal`, lalu membulatkan 10 desimal. Ini cukup praktis, tetapi tidak sepenuhnya Decimal-exact dan dapat memengaruhi ambang swing/FVG pada kasus dekat batas.
- `compute_relative_volume()` memasukkan candle terakhir ke rata-rata pembanding. Ini sesuai docstring saat ini, tetapi bukan baseline historis murni; spike dapat teredam oleh candle yang sedang diuji. Pertimbangkan membandingkan volume terakhir dengan mean candle sebelumnya.
- FVG `filled` berarti harga telah menyentuh batas distal gap (bullish low <= lower; bearish high >= upper). Partial mitigation/CE touch tidak direpresentasikan sebagai status terpisah. Ini harus dijelaskan agar LLM tidak menganggap semua sentuhan parsial sama dengan fill penuh.
- `DESIGN_SPEC.md` masih memuat kontrak Binance Spot/orientasi lama dan non-goal OB, sedangkan implementasi/README sudah berkembang ke Futures, provider FX, dan FVG-linked OB. Dokumen desain perlu diberi status superseded atau diperbarui melalui ADR.

## 5. Kesenjangan pengujian

417 test lulus, tetapi beberapa area penting belum diuji memadai:
1. Matriks `provider × interval` untuk penentuan candle closed.
2. OB yang sudah disentuh/invalidated sebelum FVG completion.
3. OB tanpa candle lawan arah yang valid.
4. Outside bar yang menjadi fractal high sekaligus fractal low.
5. Candle yang menyentuh SL dan TP dalam bar yang sama.
6. DST, daily session close, weekly/monthly boundary.
7. Validasi live provider dan metadata instrumen per kelas aset.
8. Backtest out-of-sample, spread, slippage, fee, funding, dan survivorship bias.

## 6. Urutan implementasi yang direkomendasikan

### Tahap A — Correctness Gate
1. Perbaiki candle duration/closure dan tambahkan matriks test provider-interval.
2. Perbaiki lifecycle OB (base candle, no-fallback invalid, mitigation sejak OB birth).
3. Perbaiki outside-bar swing policy.
4. Tandai first-touch same-candle sebagai ambiguous.
5. Perbarui spesifikasi dan glossary agar konsisten dengan perilaku aktual.

### Tahap B — Multi-market Data Contract
1. Tambahkan instrument registry dan market metadata.
2. Pisahkan spot, CFD, dan futures; jangan mencampur simbol/proxy tanpa label.
3. Tambahkan volume semantics, session calendar, tick/price precision, dan timestamp provenance.
4. Definisikan benchmark BTC berdasarkan quote/market type.

### Tahap C — Validation & Backtesting
1. Tambahkan historical data fixtures per market class.
2. Walk-forward / out-of-sample tests.
3. Model spread, commission, slippage, funding, swap/rollover, dan sesi.
4. Laporkan expectancy, profit factor, win rate, max drawdown, trade count, dan confidence interval.
5. Hindari klaim profitabilitas sebelum pengujian live/paper yang memadai.

## 7. Remediasi correctness awal

Perubahan awal telah diterapkan pada salinan kerja source (bukan pada ZIP asli):
- Lengkapi pemetaan durasi candle fixed-interval dan hitung `1M` sebagai bulan kalender.
- Tolak OB jika tidak ada candle base berlawanan arah yang memenuhi definisi.
- Abaikan outside bar yang sekaligus fractal high dan low karena urutan intrabar tidak dapat diketahui dari OHLC.
- Tandai first-touch SL dan TP1 dalam candle yang sama sebagai `ambiguous_same_candle`, bukan memaksakan urutan SL/TP.
- Tambahkan tes regresi untuk interval, bulan kalender, outside bar, OB tanpa base candle valid, dan first-touch ambigu.

Baseline test awal 417; setelah remediasi awal dan pengujian status setup ambigu, 438 test lulus. Golden render fixture diperbarui karena kebijakan outside-bar yang lebih konservatif mengubah sebagian struktur yang dirender.

## 8. Batas audit

Audit ini bersumber dari kode dan test dalam ZIP yang diunggah. Belum ada perubahan file, belum ada permintaan API live, dan belum ada backtest historis lintas provider. Rekomendasi implementasi harus dimulai dengan Tahap A, bukan menambahkan indikator atau membuat sinyal trading baru.
