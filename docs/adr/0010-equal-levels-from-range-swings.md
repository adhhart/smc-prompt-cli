# ADR-0010: Equal Levels (EQH/EQL) dibaca dari range swings

## Status
Accepted (branch `eqh-eql-tolerance`, dari main `3f39532`)

## Konteks
ADR-0008 mendokumentasikan inkonsistensi laten: toleransi equal-levels
(`0.1 × ATR`) lebih kecil dari radius merge swing (`0.5 × ATR`), sehingga
klaster EQH/EQL praktis tidak pernah terbentuk dari skeleton utama.
Penyebabnya bukan sekadar angka toleransi yang terlalu kecil, melainkan
kehilangan informasi: merge pass di `detect_swings` menggabungkan dua
swing sejenis yang berjarak < `0.5 × ATR` menjadi satu swing *sebelum*
`detect_equal_levels` sempat melihat pasangannya. Double top yang
tekstbook — dua puncak pada harga yang persis sama — dihapus oleh merge
dan tidak bisa dipulihkan oleh pengaturan toleransi apa pun pada skeleton.

Skenario `range_metal` (Tahap C) mengunci perilaku ini: tiga sentuhan
identik 2660/2640 hanya tercatat lewat Range Box, sementara
`equal_highs == []` dan `equal_lows == []`.

## Keputusan
1. **Klaster equal-levels dibaca dari range swings, bukan skeleton
   utama.** `analyze()` kini memanggil `detect_equal_levels` dengan
   `range_swings_with_status`. Toleransi `0.1 × ATR` TIDAK berubah —
   "equal" tetap berarti "hampir identik harganya". Range swings sudah
   dihitung di `analyze()` untuk Range Box dan regime, dan memang
   dirancang untuk mempertahankan sentuhan berulang (ADR-0006): ia
   menyimpan setiap pantulan bergantian yang leg-nya `>= 0.5 × ATR`,
   tanpa merge antar swing sejenis.
2. **Cabang `EQUAL_LEVELS` di `classify_structure` memakai sumber yang
   sama.** Parameter baru `equal_swings: Sequence[SwingPoint] | None =
   None` (default: swing yang diberikan, jadi pemanggil langsung dan
   test lama tidak berubah). `analyze()` mengisinya dengan range swings.
   Pemeriksaan equal kini berjalan *sebelum* guard minimum-swings pada
   skeleton: di range datar, skeleton bisa hanya berisi dua swing
   (semua sentuhan berulang tergabung) sementara range swings membawa
   enam sentuhan bergantian — kriteria kecukupan cabang equal adalah
   miliknya sendiri (minimal dua high dan dua low yang belum broken di
   sumber equal). Swing berstatus `broken` / `pending_break` diabaikan
   dalam pemeriksaan equal, selaras dengan `_equal_clusters`, sehingga
   level yang sudah tertembus tidak pernah dihitung sebagai "equal".
3. **Satu sumber kebenaran untuk fakta level/sentuhan.** Range Box,
   regime, EQH/EQL, dan cabang `EQUAL_LEVELS` semuanya diturunkan dari
   range swings; skeleton utama tetap menjadi sumber untuk struktur
   HH/HL, referensi, BOS, dan tabel swing yang dirender.

## Alternatif yang ditolak
- **Menaikkan toleransi equal di atas radius merge (mis. `0.6 × ATR`).**
  Tidak memperbaiki akar masalah: pasangan yang berjarak < `0.5 × ATR`
  sudah dihapus merge sebelum clustering, jadi double top sejati tetap
  tidak terlihat. Yang tertangkap hanyalah pasangan pada pita sempit
  [`0.5`, `0.6`] `× ATR` — level yang berbeda setengah ATR bukan
  "equal" dalam pengertian ICT mana pun, dan pada tren merangkak yang
  lambat pasangan seperti itu rutin muncul (false positive). Makna
  "equal" juga menjadi artefak radius noise-filter, sehingga menyetel
  satu parameter diam-diam mendefinisikan ulang parameter lainnya.
- **Merge yang "sadar equal-levels" (mempertahankan pasangan yang
  hampir sama).** Bertentangan dengan invarian skeleton: dua HIGH
  berurutan akan diruntuhkan lagi oleh `enforce_alternation`. Satu-satunya
  bentuk yang koheren — menganotasi swing tergabung dengan jumlah
  sentuhan — adalah perubahan representasi yang jauh lebih invasif dan
  tidak diperlukan selama range swings sudah membawa informasi itu.

## Konsekuensi
- `range_metal` kini menghasilkan `equal_highs = [2660 ×3]` dan
  `equal_lows = [2640 ×3]`, kelas struktur `Equal Highs/Lows`, regime
  tetap `Horizontal Range`. Skenario baru `double_top_crypto`: dua
  puncak 60300 membentuk klaster EQH (count 2) sementara skeleton hanya
  menyimpan satu puncak — bukti end-to-end bahwa informasi yang dulu
  hilang kini pulih — tanpa EQL (low naik) dan kelas tetap
  `Ranging/Mixed`.
- Golden fixture TIDAK berubah (terverifikasi, bukan diasumsikan):
  render offline byte-identik (`06055b8b...`, 24655 byte). Pasangan
  range swing sejenis terdekat pada data fixture berjarak 0,745–9,1
  `× ATR` — jauh di luar toleransi `0,1 × ATR` — jadi tidak ada klaster
  baru yang terbentuk. Regenerasi golden tidak diperlukan.
- Test: 513 → 517 (skenario validasi 15 → 16, checks 89 → 95).
  Test lama `test_range_equal_levels_empty_documents_tolerance_finding`
  diganti dengan test perilaku baru; ditambah test regresi batas
  toleransi (tepat di tol = klaster, di luar tol = bukan), klasifikasi
  via range swings, dan pengabaian swing broken.

## Test
`tests/test_validation.py` (skenario `range_metal` + `double_top_crypto`
baru), `tests/test_structure_analyzer.py` (batas toleransi, `classify_structure`
dengan `equal_swings`, swing broken). Full suite hijau, exit 0.
