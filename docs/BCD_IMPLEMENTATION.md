# Catatan Implementasi Tahap B / C / D

Rencana: `docs/AUDIT_MULTI_MARKET.md` §6 (Tahap A–C) dan §9 percakapan audit
(Tahap B → C → D). Prinsip yang dijaga di semua tahap: engine memisahkan
fakta harga hasil komputasi dari interpretasi; prompt generator tetap seperti
sekarang. `docs/DESIGN_SPEC.md` sudah basi (Spot vs USDT-M Futures) dan
bukan acuan; yang berlaku adalah implementasi + README + ADR.

## Tahap A — Correctness Gate (selesai, 1 Des 2026)
- Baseline commit `2a7a871` ("Baseline Tahap A: remediasi audit multi-market").
- 417 → 438 test lulus (terverifikasi independen sebelum tahap B dimulai).
- Perbaikan: pemetaan durasi candle lengkap per provider + `1M` kalender;
  OB ditolak bila tanpa base candle lawan arah; outside bar fractal high+low
  diabaikan; first-touch SL/TP satu candle → `ambiguous_same_candle`.

## Tahap B — Universal Multi-market Instrument Registry (SELESAI)
- Modul baru `smc_prompt/instruments.py` (36 instrumen katalog).
- Wiring: `config.Config.market_type` (aditif), routing + gating volume di
  `market_acquisition.py`, benchmark per quote/market di
  `market_context.py`, CLI `--list-instruments` dan `--market-type`.
- Dokumen: `docs/adr/0007-instrument-registry.md`, README § "Instrument
  Registry (Tahap B)", glossary (Instrument Registry, Volume Kind,
  BTCUSD vs BTCUSDT).
- Test: `tests/test_instruments.py` (25 test baru). Suite: 438 → **463**,
  exit 0.
- Dibatasi: `BTCUSD` (COIN-M) dan altcoin spot dikenal tetapi belum ada
  adaptor; kalender sesi FX/logam mendokumentasikan batasan DST (belum ada
  pengujian DST — lihat Tahap C).

## Tahap C — SMC Validation Engine (SELESAI, 1 Des 2026)
- Modul baru `smc_prompt/validation.py` (detektor BOS/CHoCH mekanis +
  ValidationEngine + CLI `python -m smc_prompt.validation`, exit 0/1) dan
  `smc_prompt/validation_scenarios.py` (15 skenario sintetis: crypto/FX/
  metal, hasil diketahui dari konstruksi).
- `OrderBlock` mendapat field aditif `confirmation_time` (close candle
  ketiga FVG = aktivasi) di samping `birth_time` (open base candle);
  loop mitigasi tetap mulai `fvg.index + 1` (perilaku tidak berubah).
- Dokumen: `docs/adr/0008-smc-validation-engine.md`, README § "SMC
  Validation Engine (Tahap C)", glossary (BOS, CHoCH, OB Birth vs
  Confirmation).
- Test: `tests/test_validation.py` (26 test baru: 15 skenario 89/89
  checks + 6 kontrol negatif + unit test BOS/CHoCH, lifecycle OB,
  outside bar, first-touch ambigu, OB tanpa base, invariansi skala).
  Suite: 463 → **489**, exit 0.
- **Temuan (tidak diperbaiki di tahap ini):** toleransi equal-levels
  (0.1xATR) < radius merge swing (0.5xATR) → EQH/EQL tidak pernah
  terbentuk dari skeleton utama; sentuhan berulang hanya tercatat lewat
  Range Box. Mengubah toleransi akan memecahkan golden fixture —
  tindak lanjut butuh keputusan eksplisit + regenerasi golden (ADR-0008).
  → **Diperbaiki di ADR-0010** (branch `eqh-eql-tolerance`): klaster
  EQH/EQL dibaca dari range swings, toleransi 0.1xATR tidak berubah,
  golden fixture terverifikasi byte-identik (tidak diregenerasi).
- Dibatasi: validasi memakai fixture sintetis (bukan data live); tidak ada
  pengujian DST/boundary kalender dengan data provider riil.

## Tahap D — Backtesting & Evaluasi Performa (SELESAI, 1 Des 2026)
- Modul baru `smc_prompt/backtest.py` (harness offline: strategi
  OB-retest mekanis, CostModel, metrik, walk-forward, CLI
  `python -m smc_prompt.backtest`) + fixture sintetis deterministik di
  `tests/fixtures/backtest/` (generator seed 20261201, 2.880 bar 5m per
  kelas market) + `tests/fixtures/backtest/generate_fixtures.py`.
- Strategi: sinyal tap OB (unmitigated → tapped), entry open bar
  berikut, SL batas jauh OB, TP1 = 1R, maks 48 bar, satu posisi;
  filter risk minimum 0,25×ATR(14); ambiguous SL+TP1 → −1R konservatif.
- Laporan: `docs/backtest/REPORT_2026-12-01.md` — metrik apa adanya:
  expectancy −0,40 s.d. −1,82 R/trade, profit factor 0,02–0,47, gross
  ≈ 0 (−20 s.d. +6 R) vs biaya 4–310 R; walk-forward 42/45 segmen
  negatif. **Bukan bukti profitabilitas; strategi tidak menunjukkan
  edge pada data sintetis, kalah karena biaya.**
- Dokumen: `docs/adr/0009-backtesting-harness.md`, README §
  "Backtesting (Tahap D)".
- Test: `tests/test_backtest.py` (24 test baru). Suite: 489 → **513**,
  exit 0.
- Dibatasi: data sintetis (bukan historis riil); satu strategi naif
  tanpa filter tren/regime; tanpa model gap/antrean order; sampel 1h
  kecil (14–16 trade); tidak ada validasi live/paper; harness lambat
  pada 5m (~20 dtk/run, ~2 mnt untuk `--all`).
