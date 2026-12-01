# ADR-0007: Universal Multi-market Instrument Registry (Tahap B)

## Status
Accepted

## Konteks
Audit mendalam multi-market (`docs/AUDIT_MULTI_MARKET.md` §3, P1) menemukan
klaim target pasar lebih luas daripada cakupan provider saat ini, dengan tiga
lubang konkret:

1. **Simbol disamakan begitu saja.** Adapter Binance memakai endpoint
   Futures (`/fapi/...`), sehingga literal `BTCUSD` tidak otomatis berarti
   BTC/USD spot — tetapi tidak ada yang mencegah pengguna (atau LLM hilir)
   membacanya demikian. Pasangan yang jelas didukung jalur ini adalah
   kontrak seperti `BTCUSDT`.
2. **Tidak ada pemisah spot / CFD / futures.** Provider kripto yang ada
   adalah USDT-M futures; bukan cakupan universal seluruh spot altcoin.
   Forex generik dipetakan heuristik enam huruf, XAUUSD punya mapping
   eksplisit, tetapi tidak ada satu tempat pun yang menyatakan jenis pasar
   sebuah simbol.
3. **Volume dan benchmark dicampur.** OANDA menonaktifkan relative volume
   dengan benar (tick count), Twelve Data untuk logam melaporkan volume nol,
   tetapi tidak ada metadata semantik volume yang mencegah ambang yang sama
   dibandingkan lintas aset. Benchmark BTC di-hardcode ke `BTCUSDT` untuk
   semua altcoin tanpa label basis quote/venue.

## Keputusan
1. **Modul baru `smc_prompt/instruments.py`** — satu sumber kebenaran
   metadata instrumen, tanpa jaringan dan tanpa interpretasi pasar:
   - `AssetClass` (metal / forex / crypto), `MarketType` (spot / cfd /
     futures), `base`/`quote`, kode simbol per provider, jenis kontrak,
     `SessionCalendar` (timezone, hari perdagangan, jendela harian, catatan
     DST/rollover), `tick_size` fallback, `volume_kinds` per provider, dan
     `benchmark_symbol` per quote/market.
   - Katalog bawaan: XAUUSD + XAGUSD (CFD), 20 pasangan Forex major/minor/
     cross (CFD), 12 kontrak kripto USDT-M futures, `BTCUSD` (COIN-M
     perpetual — dikenal tetapi **belum ada adaptor**), dan 3 altcoin spot
     (dikenal tetapi **belum ada adaptor**).
2. **`BTCUSD` != `BTCUSDT`, secara eksplisit.** `BTCUSD` terdaftar sebagai
   COIN-M perpetual dengan `supported_providers` kosong. Routing menolak
   dengan pesan jelas ("belum ada adaptor") daripada diam-diam memetakan ke
   `BTCUSDT`. Melayaninya butuh adaptor COIN-M (`/dapi`) — di luar cakupan
   tahap ini.
3. **Spot dan futures adalah dua instrumen.** `ETHUSDT` punya dua entri
   registry; tanpa `--market-type` default-nya futures (perilaku lama).
   `--market-type spot` untuk varian spot saat ini ditolak dengan pesan
   jelas karena belum ada adaptor spot.
4. **Routing mengikuti registry** (`market_acquisition.py`): bila simbol
   dikenal registry, hanya provider yang melayaninya yang dicoba (failover
   tetap berjalan di antara yang melayani). Simbol yang tidak dikenal
   registry tetap lewat jalur lama (heuristik `config.provider_symbol`) —
   perilaku lama tidak berubah, termasuk `TESTUSDT` pada test suite.
5. **Semantik volume mengikuti registry** (`VolumeKind`: trade / quote /
   tick / none). Relative volume hanya dihitung untuk `trade`/`quote`;
   `tick` (OANDA) dan `none` (Twelve Data FX/logam) menonaktifkan fakta
   volume. Akuisisi hanya pernah *menonaktifkan* `volume_available`,
   tidak pernah mengaktifkannya kembali.
6. **Benchmark mengikuti quote/market** (`market_context.py`):
   `BTCUSDT` hanya untuk altcoin USDT-M futures; BTC sendiri, FX, logam,
   dan spot tidak mendapat baris benchmark. Simbol tak dikenal memakai
   perilaku lama (`BTCUSDT`).
7. **CLI baru (non-breaking):** `--list-instruments` mencetak katalog,
   `--market-type {spot,cfd,futures}` memilih varian simbol. `Config`
   mendapat field aditif `market_type: str | None = None`.

## Konsekuensi
- Pesan error routing sekarang menyebut jenis pasar dan provider yang
  melayani, sehingga pengguna langsung tahu kenapa `XAUUSD --provider
  binance` atau `BTCUSD` gagal — bukan lagi `SymbolNotFoundError` generik
  dari endpoint.
- Tick size registry adalah fallback dokumentasi; metadata live
  (`exchangeInfo`) tetap otoritatif bila tersedia.
- Kalender sesi FX/logam mendokumentasikan batasan DST secara eksplisit
  (rollover ~22:00 UTC bergeser saat DST tidak sinkron); pengujian DST dan
  boundary kalender tetap menjadi pekerjaan Tahap C.
- `docs/DESIGN_SPEC.md` tetap basi untuk area ini (kontrak Spot vs
  implementasi Futures); ADR ini — bersama README dan implementasi —
  adalah acuan yang berlaku, bukan DESIGN_SPEC.

## Test
`tests/test_instruments.py` (25 test): resolusi, pemisah BTCUSD/BTCUSDT,
varian spot/futures, routing akuisisi (stub fetcher, tanpa jaringan),
gating volume, benchmark, dan permukaan CLI. Total suite: 438 → 463 test.
