# ADR-0008: SMC Validation Engine (Tahap C)

## Status
Accepted

## Konteks
Audit mendalam multi-market (`docs/AUDIT_MULTI_MARKET.md` §5) menemukan
kesenjangan pengujian: test yang ada membuktikan konsistensi (golden
render, determinisme), tetapi tidak membuktikan *kebenaran algoritma* —
tidak ada satu pun test yang menunjukkan bahwa deret candle yang secara
konstruksi pasti menghasilkan FVG/OB/sweep tertentu memang menghasilkan
pola itu, atau bahwa definisi BOS/CHoCH yang dipakai konsisten. Tiga
temuan audit yang secara eksplisit harus divalidasi:

1. **Lifecycle OB (audit §2, P2):** base candle vs confirmation — sentuhan
   ke zona OB *sebelum* FVG selesai tidak boleh dihitung mitigasi; yang
   dihitung adalah sentuhan setelah konfirmasi.
2. **Outside bar (audit §2, P2):** candle yang sekaligus fractal high dan
   fractal low dikeluarkan dari skeleton swing.
3. **Ambiguitas first-touch SL/TP (audit §2, P2):** satu candle yang
   menyentuh SL dan TP1 sekaligus harus dilaporkan ambigu, bukan dipilih
   salah satu secara diam-diam.

Selain itu, definisi BOS dan CHoCH belum ada sebagai detektor eksplisit
di mana pun — hanya tersirat lewat `compute_level_status` (status level)
dan `classify_structure` (kelas struktur).

## Keputusan
1. **Modul baru `smc_prompt/validation.py`** — engine validasi yang
   membandingkan keluaran analyzer dengan ekspektasi skenario sintetis:
   - `detect_bos(candles, swings, *, confirm_closes=2)`: BOS = N close
     berurutan di luar swing protektif terakhir. Jendela pencarian per
     swing adalah (index swing, index swing berikutnya yang sejenis + 3):
     level lama tetap protektif sampai swing baru sejenis terkonfirmasi
     (center + 2 candle). Swing terakhir tiap jenis memakai jendela sampai
     akhir deret. Satu level hanya menghasilkan satu event.
   - `detect_choch(...)`: BOS yang menembus *melawan* struktur yang
     berlaku pada saat swing yang ditembus terbentuk (higher-low = bullish,
     lower-high = bearish; "unknown" bila data tidak cukup → bukan CHoCH).
   - `validate_scenario(scenario)`: menjalankan `analyze()` penuh lalu
     memeriksa ekspektasi yang ada di skenario (swings, structure, regime,
     range_box, fvgs, obs, equal levels, bos, choch, level_status,
     excursion, multi-timeframe alignment). `run_all_scenarios()` dan
     `main()` (exit 0/1) menjalankannya dari CLI:
     `python -m smc_prompt.validation`.
2. **Modul baru `smc_prompt/validation_scenarios.py`** — 15 skenario
   sintetis (crypto / FX / metal) yang hasilnya diketahui dari
   konstruksi: `uptrend_bos_crypto`, `downtrend_choch_fx`,
   `downtrend_continuation_fx` (kaki MTF), `range_metal`,
   `ob_lifecycle_tap`, `ob_lifecycle_pre_confirmation`, `outside_bar`,
   `ambiguous_touch_fx`, `ob_no_base`, `mtf_misaligned`, `mtf_aligned`,
   `sweep_wick`, `sweep_broken`, `fvg_filled`, `fvg_ce_touch`. Skenario
   multi-timeframe memakai field `multi` (HTF + LTF) dan memeriksa
   keselarasan `structure_class` kedua kaki.
3. **`OrderBlock.confirmation_time` (aditif, `models.py`)** — waktu close
   candle ketiga FVG (aktivasi OB), di samping `birth_time` (waktu open
   base candle). `detect_order_blocks` mengisinya dari
   `candles[fvg.index].close_time`. Loop mitigasi tetap mulai dari
   `fvg.index + 1` (perilaku tidak berubah, sesuai audit §2 P2): sentuhan
   antara birth dan confirmation tidak dihitung.
4. **Engine memakai detektor yang sama dengan analyzer** untuk FVG/OB/
   sweep/regime — engine membandingkan keluarannya dengan ekspektasi,
   bukan mengimplementasikan ulang deteksinya. Pengecualian: BOS/CHoCH
   yang memang belum ada sebagai detektor eksplisit.
5. **Aturan iterasi skenario:** bila hasil engine berbeda dari ekspektasi,
   perbaiki *deretnya* dulu (deret harus mengekspresikan maksudnya);
   ekspektasi hanya diperbaiki bila perilaku kode sudah sesuai definisi
   terdokumentasinya. Dua koreksi ekspektasi pada tahap ini: BOS H1 pada
   uptrend (close 16 & 17 di atas 60300 sebelum H2 terkonfirmasi adalah
   BOS yang sah), dan base OB bullish pada downtrend (base = candle 16,
   bearish terakhir di window look-back, bukan candle 18 yang bullish).

## Temuan — inkonsistensi toleransi EQH/EQL (tidak diperbaiki di tahap ini)
Validasi membuktikan bahwa **equal-levels praktis tidak pernah terbentuk
dari skeleton swing utama** pada konfigurasi default:

- Toleransi equal-levels: `0.1 x ATR`.
- Radius merge swing: `0.5 x ATR` (`detect_swings`, `merge_mult=0.5`).
- Dua swing sejenis yang bertahan selalu berbeda >= `0.5 x ATR` >
  `0.1 x ATR`, sehingga tidak pernah masuk satu klaster equal-levels.

Skenario `range_metal` mendokumentasikan ini: tiga sentuhan 2660/2640
tercatat lewat Range Box (range swings, tanpa merge ATR) dan
`equal_highs == []` / `equal_lows == []` — dan test
`test_range_equal_levels_empty_documents_tolerance_finding` mengunci
perilaku tersebut. **Tidak diperbaiki di Tahap C** karena mengubah salah
satu toleransi akan mengubah output render dan memecahkan golden fixture
(`GOLDEN_SHA256`). Rekomendasi tindak lanjut: klaster equal-levels dari
range swings (bukan skeleton utama), atau naikkan toleransi equal di atas
radius merge — keduanya butuh keputusan eksplisit dan regenerasi golden
fixture.

**Tindak lanjut — diselesaikan oleh ADR-0010** (branch
`eqh-eql-tolerance`): klaster EQH/EQL dibaca dari range swings dengan
toleransi `0.1 × ATR` yang tidak berubah; cabang `EQUAL_LEVELS` pada
`classify_structure` memakai sumber yang sama. Golden fixture
terverifikasi byte-identik sehingga tidak diregenerasi. Test pengunci
perilaku lama diganti dengan test perilaku baru.

## Konsekuensi
- BOS/CHoCH kini punya definisi mekanis yang dapat diuji dan dipakai
  ulang (mis. oleh Tahap D), bukan hanya tersirat lewat status level.
- `OrderBlock` membawa dua timestamp yang membedakan asal (`birth_time`)
  dari aktivasi (`confirmation_time`); prompt generator tidak berubah
  (fakta baru ini belum dirender — keputusan rendering ditunda).
- Skenario sintetis menjadi spesifikasi hidup: bila perilaku analyzer
  berubah, skenario yang gagal menunjukkan persis definisi mana yang
  bergeser.
- Pengujian DST dan boundary kalender sesi (catatan ADR-0007) masih
  belum dikerjakan — tetap menjadi pekerjaan tindak lanjut.

## Test
`tests/test_validation.py` (26 test): 15 skenario lolos penuh (89/89
checks), 6 kontrol negatif (ekspektasi yang dirusak harus gagal), unit
test BOS/CHoCH pada swing list buatan tangan, lifecycle OB, outside bar,
first-touch ambigu, OB tanpa base, invariansi skala (bentuk uptrend yang
sama pada tiga skala harga menghasilkan struktur/BOS yang sama), dan
multi-timeframe alignment. Total suite: 463 → 489 test.
