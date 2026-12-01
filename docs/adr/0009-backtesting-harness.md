# ADR-0009: Backtesting Harness (Tahap D)

## Status
Accepted

## Konteks
Audit mendalam multi-market (`docs/AUDIT_MULTI_MARKET.md` §9) menutup
rencana dengan Tahap D: evaluasi performa strategi SMC secara offline.
Tiga batasan membentuk desain: tidak ada data historis riil yang
tersedia offline (tanpa API key), tidak ada parameter strategi yang
boleh dioptimasi diam-diam lalu dilaporkan sebagai hasil, dan biaya
harus eksplisit — strategi yang terlihat menang sebelum biaya sering
kalah sesudahnya. Prompt generator sendiri tidak berubah; harness
memakai mesin yang sama (`analyze`, `build_trade_plan`,
`compute_excursion`) untuk satu strategi mekanis.

## Keputusan
1. **Modul baru `smc_prompt/backtest.py`** — harness offline:
   - **Strategi OB-retest** (satu-satunya strategi): sinyal saat OB
     belum termitigasi baru diketuk (`unmitigated` -> `tapped`), entry
     di open bar berikutnya searah OB, SL di batas jauh OB, TP1 = entry
     ± 1R, keluar di TP1/SL/close terakhir (maksimum 48 bar), satu
     posisi dalam satu waktu. Tidak ada filter tren/regime — sengaja,
     supaya baseline-nya murni.
   - **Filter risk minimum 0,25 × ATR(14)** (`compute_atr` dari mesin
     yang sama): sinyal dilewati bila risk lebih kecil dari itu.
     Ditemukan saat debugging — tanpa filter, segelintir trade dengan
     risk ~$0,07 menghasilkan biaya >1.000 R dan mendominasi total
     (artefak aritmetika, bukan sinyal pasar). Jumlah sinyal yang
     dilewati dilaporkan (`skipped_signals`).
   - **Ambigu diselesaikan konservatif:** candle yang menyentuh SL dan
     TP1 sekaligus dihitung −1R dan dicatat terpisah (`n_ambiguous`),
     sesuai audit §2 P2.
   - **Jendela geser 150 bar** untuk `analyze()` per bar (OB yang lebih
     tua dianggap basi). Jendela tanpa swing (`InsufficientDataError`)
     dilewati tanpa sinyal, dan status OB di-reset agar OB yang muncul
     lagi tidak dianggap baru diketuk.
2. **Model biaya eksplisit** (`CostModel`, dalam bps notional):
   spread sekali (entry), komisi + slippage dua kali (entry+exit),
   funding per 8 jam (crypto futures), swap per hari (FX/logam).
   Dikonversi ke R dengan membagi jarak risk. Default per kelas market
   dinyatakan di `default_costs()` dan bisa di-override lewat CLI.
3. **Fixture sintetis deterministik** (`tests/fixtures/backtest/`):
   generator seed `20261201`, candle 5 menit, 10 hari (2.880 bar) per
   kelas market (BTCUSDT 60000 / EURUSD 1.0800 / XAUUSD 2650), random
   walk bersegmen drift + impuls displacement berkala. Regenerasi
   menghasilkan CSV yang identik.
4. **Preset = interval entry.** Preset memilih LTF dari
   `TIMEFRAME_PRESETS` (sniper/scalp 5m, intraday/balanced 15m, swing
   1h); deret 5m di-resample secara mekanis ke interval tersebut.
   Konsekuensi yang dinyatakan jujur: intraday = balanced dan sniper =
   scalp menghasilkan angka identik, karena strategi hanya bergantung
   pada interval entry.
5. **Walk-forward = evaluasi OOS tersegmentasi, bukan optimasi
   train/test.** Tidak ada parameter yang dioptimasi di strategi ini,
   jadi `--walk-forward N` hanya memeriksa konsistensi metrik antar
   segmen waktu.
6. **Metrik** (`BacktestResult`): trade count, win rate (net), profit
   factor, expectancy (R) + CI 95% (aproksimasi normal, dilaporkan
   bersama n), total net (R), gross vs biaya terpisah, max drawdown
   (R), rata-rata holding, jumlah ambiguous/timeout/skipped.
7. **CLI** `python -m smc_prompt.backtest --fixture crypto|fx|metal
   --preset <nama> [--walk-forward N] [--spread-bps ..]
   [--commission-bps ..] [--slippage-bps ..] [--funding-8h ..]
   [--swap-per-day-bps ..] [--all]`. Banner selalu menyatakan data
   sintetis.

## Hasil (apa adanya, 1 Des 2026)
Detail penuh: `docs/backtest/REPORT_2026-12-01.md`. Ringkasnya:
expectancy −0,40 sampai −1,82 R/trade di semua run penuh; profit
factor 0,02–0,47; gross ≈ 0 (−20 sampai +6 R) sementara biaya
4–310 R — strategi tidak menunjukkan edge pada data sintetis dan
kalah karena biaya. Interval 5m kalah lebih besar daripada 15m/1h.
Walk-forward: 42/45 segmen negatif; 3 segmen positif hanya berisi
2–4 trade (noise). **Tidak ada klaim profitabilitas.**

## Konsekuensi
- Baseline metodologi tersedia untuk iterasi strategi berikutnya
  (mis. filter regime/tren, TP parsial, risk minimum yang berbeda) —
  tiap varian baru dapat dibandingkan apel-dengan-apel pada fixture
  dan biaya yang sama.
- Harness lambat pada interval halus (~20 detik per run 5m, ~2 menit
  untuk `--all`) karena `analyze()` dijalankan per bar pada jendela
  geser; cukup untuk evaluasi offline, bukan untuk optimasi grid.
- Angka-angka ini TIDAK boleh dikutip sebagai kinerja strategi di pasar
  riil: data sintetis, satu strategi naif, tanpa model gap/antrean
  order, sampel 1h kecil.

## Test
`tests/test_backtest.py` (24 test): model biaya, load/resample
fixture (2.880 bar, deterministik), first-touch (SL/TP1/ambigu/tidak
ada), metrik pada trade buatan tangan, strategi end-to-end pada deret
kecil (termasuk trade ambiguous −1R konservatif + determinisme),
walk-forward, dan CLI. Total suite: 489 → 513 test.
