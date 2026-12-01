"""Skenario validasi sintetis untuk SMC Validation Engine (Tahap C).

Setiap skenario adalah deret candle buatan yang HASILNYA SUDAH DIKETAHUI
dari konstruksinya — mis. deret yang pasti menghasilkan satu FVG bullish
di index tertentu, atau yang pasti TIDAK menghasilkan BOS. Engine
(:mod:`smc_prompt.validation`) membandingkan keluaran analyzer dengan
ekspektasi ini, sehingga validasi membuktikan kebenaran algoritma, bukan
sekadar konsistensi dengan test lama.

Aturan konstruksi yang dipakai di semua skenario:

* ``swing_lookback`` default 5 (fractal butuh 2 candle di tiap sisi);
  sebuah swing high/low hanya dihitung bila harganya *strictly* ekstrem
  terhadap 2 tetangga di tiap sisi, dan bukan outside bar (tidak boleh
  sekaligus fractal high dan low).
* Skeleton swing hasil ``detect_swings`` selalu bergantian (H/L/H/L) dan
  difilter ATR (``merge_mult=0.5``): swing sejenis yang jaraknya
  ``< 0.5 x ATR`` dari swing sejenis terakhir akan digabung/dibuang.
  Karena itu jarak antar swing sejenis selalu dibuat jauh di atas ambang
  tersebut, dan pullback selalu membentuk fractal low sebelum breakout
  berikutnya (kalau tidak, swing high yang ditembus akan hilang dari
  skeleton).
* FVG hanya terbentuk bila ada gap 3-candle yang sesungguhnya; deret
  datar/overlap tidak menghasilkan FVG. Ukuran gap minimum adalah
  ``0.1 x ATR`` — gap yang lebih kecil dari itu dibuang analyzer.
* Semua deret punya >= 28 candle tertutup (minimum analisis 25).

Skenario yang ada:

* ``uptrend_bos_crypto`` — uptrend BTCUSDT: HH/HL, BOS bullish, FVG+OB.
* ``downtrend_choch_fx`` — downtrend EURUSD lalu CHoCH bullish.
* ``range_metal`` — range XAUUSD: equal highs/lows, Horizontal Range.
  (Tiga sentuhan identik 2660/2640 membentuk klaster EQH/EQL count 3 dari
  range swings, ADR-0010; kelas struktur menjadi Equal Highs/Lows.)
* ``double_top_crypto`` — double top BTCUSDT: dua puncak 60300 membentuk
  klaster EQH (count 2) dari range swings, tanpa EQL (low naik); kelas
  struktur tetap Ranging/Mixed (ADR-0010).
* ``ob_lifecycle_tap`` — OB diketuk SETELAH konfirmasi FVG -> tapped.
* ``ob_lifecycle_pre_confirmation`` — sentuhan SEBELUM konfirmasi FVG
  tidak dihitung -> tetap unmitigated (birth vs confirmation).
* ``outside_bar`` — outside bar (fractal high+low sekaligus) dikeluarkan
  dari skeleton.
* ``ambiguous_touch_fx`` — SL dan TP1 tersentuh pada candle yang sama ->
  ``ambiguous_same_candle``.
* ``ob_no_base`` — FVG tanpa candle lawan arah -> tidak ada OB.
* ``mtf_misaligned`` / ``mtf_aligned`` — keselarasan struktur HTF vs LTF.
* ``sweep_wick`` — wick sweep (bukan BOS).
* ``sweep_broken`` — 2 close di luar level (BOS).
* ``fvg_filled`` / ``fvg_ce_touch`` — fill penuh vs sentuhan CE saja.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from .models import Candle

BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Scenario:
    """Satu skenario validasi: deret candle + ekspektasi yang diketahui."""

    name: str
    market_class: str  # "crypto" | "fx" | "metal"
    symbol: str
    timeframe: str
    candles: tuple[Candle, ...]
    swing_lookback: int = 5
    config_overrides: dict[str, Any] = field(default_factory=dict)
    expected: dict[str, Any] = field(default_factory=dict)
    #: Skenario multi-timeframe: {"htf": Scenario, "ltf": Scenario}.
    multi: dict[str, "Scenario"] | None = None


def _candles(
    rows: list[tuple[str, str, str, str]],
    *,
    base: datetime = BASE_TIME,
    step: timedelta = timedelta(hours=1),
    volume: str = "100",
) -> tuple[Candle, ...]:
    """Bangun deret candle dari daftar (open, high, low, close)."""

    out: list[Candle] = []
    for index, (open_, high, low, close) in enumerate(rows):
        open_time = base + index * step
        out.append(
            Candle(
                open_time=open_time,
                open=Decimal(open_),
                high=Decimal(high),
                low=Decimal(low),
                close=Decimal(close),
                volume=Decimal(volume),
                close_time=open_time + step,
                is_closed=True,
            )
        )
    return tuple(out)


def _flat(
    count: int,
    *,
    open_: str = "100",
    high: str = "100.1",
    low: str = "99.9",
    close: str = "100",
) -> list[tuple[str, str, str, str]]:
    return [(open_, high, low, close) for _ in range(count)]


# --------------------------------------------------------------------------
# S1 — uptrend + BOS (crypto)
# --------------------------------------------------------------------------

_UPTREND_ROWS: list[tuple[str, str, str, str]] = [
    ("60000", "60040", "59980", "60010"),
    ("60010", "60060", "59990", "60030"),
    ("60030", "60050", "60000", "60020"),
    ("60020", "60040", "59960", "59980"),
    ("59980", "60000", "59900", "59950"),  # L1
    ("59950", "60030", "59980", "60010"),
    ("60010", "60060", "60000", "60040"),
    ("60040", "60280", "60020", "60250"),
    ("60250", "60300", "60060", "60270"),  # H1
    ("60270", "60260", "60190", "60200"),
    ("60200", "60220", "60180", "60190"),
    ("60190", "60190", "60160", "60170"),
    ("60170", "60180", "60150", "60160"),  # L2
    ("60190", "60200", "60170", "60175"),  # base candle (bearish)
    ("60175", "60200", "60160", "60190"),
    ("60260", "60300", "60260", "60290"),  # displacement
    ("60310", "60500", "60300", "60480"),  # H2 + FVG
    ("60480", "60490", "60280", "60350"),  # base candle (bearish)
    ("60350", "60420", "60250", "60400"),  # L3
    ("60400", "60520", "60270", "60510"),  # break #1
    ("60510", "60560", "60500", "60550"),  # break #2 (BOS) + FVG
    ("60550", "60600", "60540", "60590"),  # FVG
    ("60590", "60650", "60580", "60630"),  # H3 + FVG
    ("60630", "60620", "60590", "60600"),
    ("60600", "60610", "60600", "60605"),
    ("60605", "60610", "60580", "60595"),  # L4
    ("60595", "60630", "60610", "60620"),
    ("60620", "60640", "60605", "60635"),
]


def uptrend_bos_crypto() -> Scenario:
    return Scenario(
        name="uptrend_bos_crypto",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(_UPTREND_ROWS),
        expected={
            "swings": [
                (4, "LOW", "59900"),
                (8, "HIGH", "60300"),
                (12, "LOW", "60150"),
                (16, "HIGH", "60500"),
                (18, "LOW", "60250"),
                (22, "HIGH", "60650"),
                (25, "LOW", "60580"),
            ],
            "structure": "Bullish",
            "regime": "Trending",
            "fvgs": [
                ("BULLISH", "60200", "60260", False),
                ("BULLISH", "60200", "60300", False),
                ("BULLISH", "60420", "60500", False),
                ("BULLISH", "60520", "60540", False),
                ("BULLISH", "60560", "60580", False),
            ],
            "obs": [
                ("BULLISH", "60170", "60200", "unmitigated", 13, 15),
                ("BULLISH", "60280", "60490", "unmitigated", 17, 20),
            ],
            "ob_birth_before_confirmation": True,
            # H1 juga tertembus lebih dulu (close 16 & 17 di atas 60300)
            # sebelum H2 terkonfirmasi — itu BOS yang sah, bukan artefak.
            "bos": [("bullish", "60300", 8), ("bullish", "60500", 16)],
            "choch": [],
            "level_status": {
                16: ("60500", "HIGH", "broken"),
                12: ("60150", "LOW", "untested"),
            },
        },
    )


# --------------------------------------------------------------------------
# S2 — downtrend + CHoCH (fx)
# --------------------------------------------------------------------------

_DOWNTREND_ROWS: list[tuple[str, str, str, str]] = [
    ("1.0800", "1.0804", "1.0798", "1.0801"),
    ("1.0801", "1.0806", "1.0799", "1.0803"),
    ("1.0803", "1.0805", "1.0800", "1.0802"),
    ("1.0802", "1.0808", "1.0801", "1.0806"),
    ("1.0806", "1.0810", "1.0803", "1.0807"),  # H1
    ("1.0807", "1.0805", "1.0800", "1.0802"),
    ("1.0802", "1.0803", "1.0795", "1.0798"),
    ("1.0798", "1.0800", "1.0790", "1.0792"),
    ("1.0792", "1.0795", "1.0780", "1.0785"),  # L1
    ("1.0785", "1.0792", "1.0788", "1.0790"),
    ("1.0790", "1.0793", "1.0789", "1.0791"),
    ("1.0791", "1.0794", "1.0790", "1.0792"),
    ("1.0792", "1.0795", "1.0790", "1.0793"),  # H2 (base OB bearish)
    ("1.0793", "1.0790", "1.0785", "1.0786"),
    ("1.0786", "1.0788", "1.0780", "1.0782"),  # FVG bearish
    ("1.0775", "1.0778", "1.0770", "1.0772"),  # FVG bearish
    ("1.0770", "1.0775", "1.0760", "1.0765"),  # L2 + FVG bearish
    ("1.0765", "1.0772", "1.0768", "1.0770"),
    ("1.0770", "1.0775", "1.0772", "1.0774"),  # base OB bullish
    ("1.0774", "1.0798", "1.0770", "1.0796"),  # break #1
    ("1.0796", "1.0800", "1.0794", "1.0799"),  # break #2 (CHoCH) + FVG
    ("1.0799", "1.0802", "1.0797", "1.0801"),
    ("1.0801", "1.0805", "1.0800", "1.0803"),  # H3
    ("1.0803", "1.0803", "1.0798", "1.0800"),
    ("1.0800", "1.0801", "1.0796", "1.0798"),
    ("1.0798", "1.0799", "1.0795", "1.0796"),  # L3
    ("1.0796", "1.0800", "1.0797", "1.0799"),
    ("1.0799", "1.0801", "1.0798", "1.0800"),
]


def downtrend_choch_fx() -> Scenario:
    return Scenario(
        name="downtrend_choch_fx",
        market_class="fx",
        symbol="EURUSD",
        timeframe="1h",
        candles=_candles(_DOWNTREND_ROWS),
        expected={
            "swings": [
                (4, "HIGH", "1.0810"),
                (8, "LOW", "1.0780"),
                (12, "HIGH", "1.0795"),
                (16, "LOW", "1.0760"),
                (22, "HIGH", "1.0805"),
                (25, "LOW", "1.0795"),
            ],
            "structure": "Bullish",
            "regime": "Trending",
            "fvgs": [
                ("BEARISH", "1.0788", "1.0790", True),
                ("BEARISH", "1.0778", "1.0785", True),
                ("BEARISH", "1.0775", "1.0780", True),
                ("BULLISH", "1.0775", "1.0794", False),
            ],
            "obs": [
                ("BEARISH", "1.0790", "1.0795", "invalidated", 12, 14),
                # Base = candle 16 (bearish terakhir di window [16..18]);
                # candle 18 bullish, jadi bukan base.
                ("BULLISH", "1.0760", "1.0775", "unmitigated", 16, 20),
            ],
            "ob_birth_before_confirmation": True,
            "bos": [("bearish", "1.0780", 8), ("bullish", "1.0795", 12)],
            "choch": [("bullish", "1.0795", 12)],
            "level_status": {
                12: ("1.0795", "HIGH", "broken"),
                8: ("1.0780", "LOW", "broken"),
            },
        },
    )


def downtrend_continuation_fx() -> Scenario:
    """Variasi S2: downtrend berlanjut tanpa CHoCH (untuk MTF misaligned)."""

    rows = list(_DOWNTREND_ROWS[:17])
    rows += [
        # Low 17/18 dijaga DI ATAS 1.0760 agar L2@16 tetap fractal low.
        # Candle 17 dibuat bounce high (1.0782) supaya skeleton tetap
        # bergantian H/L — tanpa high perantara, L@19 akan menggantikan
        # L@16 lewat enforce_alternation (dua LOW berurutan).
        ("1.0765", "1.0782", "1.0762", "1.0780"),  # 17: H (bounce)
        ("1.0780", "1.0781", "1.0761", "1.0764"),
        ("1.0752", "1.0755", "1.0740", "1.0745"),  # L3
        ("1.0745", "1.0748", "1.0742", "1.0746"),
        ("1.0746", "1.0749", "1.0743", "1.0747"),
        ("1.0747", "1.0752", "1.0745", "1.0750"),  # H3 (LH)
        ("1.0750", "1.0751", "1.0748", "1.0749"),
        ("1.0749", "1.0750", "1.0746", "1.0748"),
        ("1.0748", "1.0749", "1.0744", "1.0745"),
        ("1.0745", "1.0747", "1.0743", "1.0746"),
        ("1.0746", "1.0748", "1.0744", "1.0747"),
    ]
    return Scenario(
        name="downtrend_continuation_fx",
        market_class="fx",
        symbol="EURUSD",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "swings": [
                (4, "HIGH", "1.0810"),
                (8, "LOW", "1.0780"),
                (12, "HIGH", "1.0795"),
                (16, "LOW", "1.0760"),
                (17, "HIGH", "1.0782"),
                (19, "LOW", "1.0740"),
                (22, "HIGH", "1.0752"),
            ],
            "structure": "Bearish",
            "bos": [("bearish", "1.0780", 8), ("bearish", "1.0760", 16)],
            "choch": [],
        },
    )


# --------------------------------------------------------------------------
# S3 — range (metal)
# --------------------------------------------------------------------------

# Wick diperlebar (+2 high / -2 low; +1 di samping sentuhan high) supaya
# candle berurutan selalu overlap dan tidak terbentuk FVG kecil artifisial.
# Sentuhan 2640/2660 tetap eksak; tetangga sentuhan dijaga < 2660 / > 2640.
_RANGE_ROWS: list[tuple[str, str, str, str]] = [
    ("2650", "2654", "2646", "2651"),
    ("2651", "2655", "2647", "2650"),
    ("2650", "2653", "2645", "2648"),
    ("2648", "2651", "2642", "2645"),
    ("2645", "2646", "2640", "2642"),  # L1
    ("2642", "2648", "2641", "2645"),
    ("2645", "2651", "2642", "2648"),
    ("2648", "2656", "2645", "2652"),
    ("2652", "2659", "2649", "2656"),
    ("2656", "2660", "2655", "2658"),  # H1
    ("2658", "2658", "2650", "2654"),
    ("2654", "2655", "2646", "2650"),
    ("2650", "2653", "2643", "2646"),
    ("2646", "2647", "2640", "2643"),  # L2
    ("2643", "2650", "2642", "2647"),
    ("2647", "2654", "2644", "2651"),
    ("2651", "2658", "2648", "2655"),
    ("2655", "2660", "2654", "2658"),  # H2
    ("2658", "2658", "2649", "2653"),
    ("2653", "2654", "2645", "2649"),
    ("2649", "2652", "2642", "2645"),
    ("2645", "2646", "2640", "2642"),  # L3
    ("2642", "2649", "2641", "2646"),
    ("2646", "2653", "2643", "2650"),
    ("2650", "2657", "2647", "2654"),
    ("2654", "2660", "2653", "2658"),  # H3
    ("2658", "2658", "2650", "2654"),
    ("2654", "2655", "2647", "2651"),
    ("2651", "2654", "2646", "2650"),
    ("2650", "2653", "2647", "2650"),
]


def range_metal() -> Scenario:
    return Scenario(
        name="range_metal",
        market_class="metal",
        symbol="XAUUSD",
        timeframe="1h",
        candles=_candles(_RANGE_ROWS),
        expected={
            # Skeleton utama menggabungkan sentuhan berulang (merge 0.5xATR):
            # hanya sentuhan pertama tiap sisi yang bertahan.
            "swings": [(4, "LOW", "2640"), (9, "HIGH", "2660")],
            # ADR-0010: klaster EQH/EQL dibaca dari range swings — tiga
            # sentuhan identik 2660/2640 kini membentuk pool (count 3).
            # Kelas struktur ikut menjadi Equal Highs/Lows karena dua high
            # dan dua low terakhir range swings sama persis.
            "structure": "Equal Highs/Lows",
            "regime": "Horizontal Range",
            "range_box": {"present": True, "high_touches_min": 2, "low_touches_min": 2},
            "equal_highs": ["2660"],
            "equal_lows": ["2640"],
            "fvgs": [],
            "bos": [],
            "choch": [],
        },
    )


# --------------------------------------------------------------------------
# S3b — double top: EQH tanpa EQL (ADR-0010)
# --------------------------------------------------------------------------

_DOUBLE_TOP_ROWS: list[tuple[str, str, str, str]] = [
    ("59800", "59850", "59780", "59820"),
    ("59820", "59880", "59800", "59860"),
    ("59860", "59920", "59840", "59900"),
    ("59900", "59980", "59880", "59960"),
    ("59960", "60020", "59940", "60000"),
    ("60000", "60080", "59980", "60060"),
    ("60060", "60150", "60040", "60130"),
    ("60130", "60220", "60110", "60200"),
    ("60200", "60300", "60180", "60280"),  # H1 = 60300
    ("60280", "60290", "60220", "60240"),
    ("60240", "60250", "60180", "60200"),
    ("60200", "60210", "60150", "60170"),  # L1 = 60150
    ("60170", "60230", "60160", "60210"),
    ("60210", "60280", "60200", "60260"),
    ("60260", "60300", "60240", "60290"),  # H2 = 60300 (double top)
    ("60290", "60295", "60230", "60250"),
    ("60250", "60260", "60200", "60220"),  # L2 = 60200 (higher low)
    ("60220", "60240", "60210", "60230"),
    ("60230", "60250", "60220", "60240"),
    ("60240", "60260", "60230", "60250"),
]


def double_top_crypto() -> Scenario:
    return Scenario(
        name="double_top_crypto",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(_DOUBLE_TOP_ROWS),
        expected={
            # Dua puncak pada harga yang persis sama (60300): skeleton utama
            # menggabungkannya menjadi satu swing (merge 0.5xATR), tetapi
            # range swings mempertahankan keduanya -> klaster EQH count 2.
            # Low naik (60150 -> 60200) sehingga tidak ada klaster EQL dan
            # kelas struktur bukan Equal Highs/Lows.
            "equal_highs": ["60300"],
            "equal_lows": [],
            "structure": "Ranging/Mixed",
            "bos": [],
            "choch": [],
        },
    )


# --------------------------------------------------------------------------
# S4 — lifecycle OB (birth vs confirmation)
# --------------------------------------------------------------------------


def _ob_base_rows() -> list[tuple[str, str, str, str]]:
    rows = _flat(12)
    rows += [
        ("100", "101", "98", "99"),  # 12: base candle (bearish)
        ("99", "104", "99", "103.5"),  # 13: displacement
        ("103.5", "106", "102", "105"),  # 14: FVG [101,102]
    ]
    return rows


def ob_lifecycle_tap() -> Scenario:
    rows = _ob_base_rows()
    rows += [
        ("105", "105.5", "103", "104"),  # 15
        ("104", "104.5", "100.5", "102"),  # 16: tap OB (low<=101, close>98)
        ("102", "103", "101.5", "102.5"),  # 17
        ("102.5", "103.5", "102", "103"),  # 18
        ("103", "103.5", "102.5", "103.2"),  # 19
        ("103.2", "103.8", "102.8", "103.5"),  # 20
        ("103.5", "104", "103", "103.8"),  # 21
        ("103.8", "104.2", "103.2", "104"),  # 22
        ("104", "104.5", "103.5", "104.2"),  # 23
        ("104.2", "104.6", "103.8", "104.4"),  # 24
        ("104.4", "104.8", "104", "104.6"),  # 25
        ("104.6", "105", "104.2", "104.8"),  # 26
        ("104.8", "105.2", "104.5", "105"),  # 27
    ]
    return Scenario(
        name="ob_lifecycle_tap",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "fvgs": [("BULLISH", "101", "102", True)],
            "obs": [("BULLISH", "98", "101", "tapped", 12, 14)],
            "ob_birth_before_confirmation": True,
        },
    )


def ob_lifecycle_pre_confirmation() -> Scenario:
    rows = _flat(12)
    rows += [
        ("100", "101", "98", "99"),  # 12: base candle (bearish)
        ("99", "104", "99.5", "103.5"),  # 13: displacement, DIP ke zona OB
        ("103.5", "106", "102", "105"),  # 14: FVG [101,102]
        ("105", "105.5", "103", "104"),  # 15
        ("104", "104.5", "103", "104.2"),  # 16
        ("104.2", "104.6", "103.2", "104.4"),  # 17
        ("104.4", "104.8", "103", "104.5"),  # 18
        ("104.5", "105", "103.5", "104.8"),  # 19
        ("104.8", "105", "101.5", "103"),  # 20: fractal low, tanpa tap
        ("103", "104", "102.5", "103.5"),  # 21
        ("103.5", "104", "103", "103.8"),  # 22
        ("103.8", "104.2", "103.2", "104"),  # 23
        ("104", "104.5", "103.5", "104.2"),  # 24
        ("104.2", "104.6", "103.8", "104.4"),  # 25
        ("104.4", "104.8", "104", "104.6"),  # 26
        ("104.6", "105", "104.2", "104.8"),  # 27
    ]
    return Scenario(
        name="ob_lifecycle_pre_confirmation",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "fvgs": [("BULLISH", "101", "102", False)],
            "obs": [("BULLISH", "98", "101", "unmitigated", 12, 14)],
            "ob_birth_before_confirmation": True,
        },
    )


# --------------------------------------------------------------------------
# S5 — outside bar
# --------------------------------------------------------------------------


def outside_bar() -> Scenario:
    rows = _flat(12)
    rows += [
        ("100", "105", "95", "100"),  # 12: outside bar (high+low fraktal)
    ]
    rows += _flat(7)
    rows += [
        # Low 20 dijaga = 99.9 (level flat) agar tidak jadi fractal low baru.
        ("100", "100.5", "99.9", "100.2"),  # 20
        ("100.2", "101", "100", "100.8"),  # 21
        ("100.8", "102", "100.5", "101.5"),  # 22: H
        ("101.5", "101.8", "101", "101.2"),  # 23
        ("101.2", "101.5", "100.8", "101"),  # 24
        ("101", "101.2", "100.2", "100.5"),  # 25: L
        ("100.5", "100.8", "100.3", "100.6"),  # 26
        ("100.6", "100.9", "100.4", "100.7"),  # 27
    ]
    return Scenario(
        name="outside_bar",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "no_swing_at": [12],
            "swing_indices": [22, 25],
            "fvgs": [],
        },
    )


# --------------------------------------------------------------------------
# S6 — first-touch ambigu (SL + TP1 satu candle)
# --------------------------------------------------------------------------

_AMBIGUOUS_ROWS: list[tuple[str, str, str, str]] = [
    ("1.0790", "1.0792", "1.0788", "1.0791"),
    ("1.0791", "1.0794", "1.0790", "1.0793"),
    ("1.0793", "1.0795", "1.0792", "1.0794"),
    ("1.0794", "1.0796", "1.0793", "1.0795"),
    ("1.0795", "1.0797", "1.0794", "1.0796"),
    ("1.0796", "1.0798", "1.0795", "1.0797"),
    ("1.0797", "1.0799", "1.0796", "1.0798"),
    ("1.0798", "1.0800", "1.0797", "1.0799"),
    ("1.0799", "1.0802", "1.0798", "1.0801"),
    ("1.0801", "1.0804", "1.0800", "1.0803"),  # H @9
    ("1.0803", "1.0803", "1.0801", "1.0802"),
    ("1.0802", "1.0802", "1.0800", "1.0801"),
    ("1.0801", "1.0802", "1.0799", "1.0800"),
    ("1.0800", "1.0801", "1.0798", "1.0799"),
    ("1.0799", "1.0802", "1.0795", "1.0800"),  # 14: entry fill
    ("1.0800", "1.0825", "1.0785", "1.0810"),  # 15: SL+TP1 satu candle
    ("1.0810", "1.0815", "1.0800", "1.0812"),
    ("1.0812", "1.0812", "1.0805", "1.0810"),
    ("1.0810", "1.0811", "1.0808", "1.0809"),
    ("1.0809", "1.0810", "1.0806", "1.0807"),
    ("1.0807", "1.0808", "1.0802", "1.0803"),  # L @20
    ("1.0803", "1.0806", "1.0803", "1.0804"),  # 21: high dijaga >= low[19]
    ("1.0804", "1.0806", "1.0803", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
    ("1.0805", "1.0806", "1.0804", "1.0805"),
]


def ambiguous_touch_fx() -> Scenario:
    return Scenario(
        name="ambiguous_touch_fx",
        market_class="fx",
        symbol="EURUSD",
        timeframe="1h",
        candles=_candles(_AMBIGUOUS_ROWS),
        expected={
            "swings": [(9, "HIGH", "1.0804"), (20, "LOW", "1.0802")],
            "fvgs": [],
            "plan": {
                "direction": "long",
                "entry1": "1.0800",
                "sl": "1.0790",
                "tp1": "1.0820",
            },
            "order_status": "filled",
            "excursion": {
                "ambiguous_same_candle": True,
                "first_touch_sequence": ["ambiguous_same_candle"],
                "sl_touched": True,
                "tp1_touched": True,
            },
        },
    )


# --------------------------------------------------------------------------
# S7 — FVG tanpa base candle lawan arah -> tanpa OB
# --------------------------------------------------------------------------


def ob_no_base() -> Scenario:
    rows = _flat(12)
    rows += [
        # Low 13/14 diturunkan agar tidak membentuk FVG kecil artifisial
        # (low[i] harus <= high[i-2] bila tidak ada gap yang disengaja).
        ("100", "100.5", "99.8", "100.4"),  # 12 bullish
        ("100.4", "101", "100.1", "100.8"),  # 13 bullish
        ("100.8", "101.5", "100.5", "101.2"),  # 14 bullish
        ("101.2", "103", "101", "102.5"),  # 15 displacement
        ("102.5", "104", "102", "103.5"),  # 16: FVG [101.5,102]
        ("103.5", "104", "103", "103.8"),
        ("103.8", "104.2", "103.5", "104"),
        ("104", "104.3", "103.8", "104.1"),
        ("104.1", "104.5", "103.9", "104.3"),
        ("104.3", "104.6", "104", "104.5"),
        ("104.5", "104.8", "104.2", "104.6"),  # 22: H
        ("104.6", "104.7", "104.3", "104.4"),
        ("104.4", "104.6", "104.2", "104.5"),
        ("104.5", "104.7", "104.3", "104.6"),
        ("104.6", "104.8", "104.4", "104.7"),
        ("104.7", "104.9", "104.5", "104.8"),
    ]
    return Scenario(
        name="ob_no_base",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "fvgs": [("BULLISH", "101.5", "102", False)],
            "obs": [],
            "swings": [(12, "LOW", "99.8"), (22, "HIGH", "104.8")],
        },
    )


# --------------------------------------------------------------------------
# S8 — alignment multi-timeframe
# --------------------------------------------------------------------------


def mtf_misaligned() -> Scenario:
    htf = uptrend_bos_crypto()
    ltf = downtrend_continuation_fx()
    return Scenario(
        name="mtf_misaligned",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=htf.candles,
        multi={"htf": htf, "ltf": ltf},
        expected={
            "htf_structure": "Bullish",
            "ltf_structure": "Bearish",
            "aligned": False,
        },
    )


def mtf_aligned() -> Scenario:
    htf = uptrend_bos_crypto()
    ltf = uptrend_bos_crypto()
    return Scenario(
        name="mtf_aligned",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=htf.candles,
        multi={"htf": htf, "ltf": ltf},
        expected={
            "htf_structure": "Bullish",
            "ltf_structure": "Bullish",
            "aligned": True,
        },
    )


# --------------------------------------------------------------------------
# S9 — sweep vs BOS
# --------------------------------------------------------------------------

_SWEEP_BASE: list[tuple[str, str, str, str]] = [
    ("98", "98.2", "97.8", "98.1"),
    ("98.1", "98.4", "98.0", "98.3"),
    ("98.3", "98.6", "98.2", "98.5"),
    ("98.5", "98.8", "98.4", "98.7"),
    ("98.7", "99.0", "98.6", "98.9"),
    ("98.9", "99.3", "98.8", "99.2"),
    # Low 6/7/8 diturunkan ke high[i-2] agar leg naik tidak membentuk
    # FVG kecil artifisial (hanya gap yang disengaja yang dihitung).
    ("99.2", "99.6", "99.0", "99.5"),
    ("99.5", "99.9", "99.3", "99.8"),
    ("99.8", "100", "99.6", "99.9"),  # 8: H
    ("99.9", "99.9", "99.6", "99.7"),
    ("99.7", "99.8", "99.5", "99.6"),
    ("99.6", "99.7", "99.4", "99.5"),  # 11: L
]


def sweep_wick() -> Scenario:
    rows = list(_SWEEP_BASE)
    rows += [
        ("99.5", "101", "99.6", "99.5"),  # 12: wick sweep (H)
        ("99.5", "99.8", "99.5", "99.6"),
        ("99.6", "99.7", "99.5", "99.6"),
        ("99.6", "99.7", "99.4", "99.5"),  # 15: L (digabung dgn L@11)
        ("99.5", "99.6", "99.5", "99.5"),
        ("99.5", "99.6", "99.5", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
        ("99.5", "99.6", "99.4", "99.5"),
    ]
    return Scenario(
        name="sweep_wick",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "swings": [(8, "HIGH", "100"), (11, "LOW", "99.4"), (12, "HIGH", "101")],
            "fvgs": [],
            "bos": [],
            "choch": [],
            "level_status": {8: ("100", "HIGH", "wick_sweep")},
        },
    )


def sweep_broken() -> Scenario:
    rows = list(_SWEEP_BASE)
    rows += [
        ("99.5", "100.6", "99.6", "100.5"),  # 12: break #1
        ("100.5", "101", "100.4", "100.8"),  # 13: break #2 (BOS) + H + FVG
        ("100.8", "100.9", "100.5", "100.8"),  # 14
        ("100.8", "100.9", "100.6", "100.7"),  # 15
        ("100.7", "100.8", "100.4", "100.6"),  # 16: L
        ("100.6", "100.7", "100.6", "100.6"),  # 17
        ("100.6", "100.7", "100.6", "100.6"),  # 18
        ("100.6", "100.7", "100.5", "100.6"),  # 19
        ("100.6", "100.7", "100.5", "100.6"),  # 20
        ("100.6", "100.7", "100.5", "100.6"),  # 21
        ("100.6", "100.7", "100.5", "100.6"),  # 22
        ("100.6", "100.7", "100.5", "100.6"),  # 23
        ("100.6", "100.7", "100.5", "100.6"),  # 24
        ("100.6", "100.7", "100.5", "100.6"),  # 25
        ("100.6", "100.7", "100.5", "100.6"),  # 26
        ("100.6", "100.7", "100.5", "100.6"),  # 27
    ]
    return Scenario(
        name="sweep_broken",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "swings": [
                (8, "HIGH", "100"),
                (11, "LOW", "99.4"),
                (13, "HIGH", "101"),
                (16, "LOW", "100.4"),
            ],
            "fvgs": [("BULLISH", "99.7", "100.4", False)],
            "obs": [("BULLISH", "99.4", "99.7", "unmitigated", 11, 13)],
            "bos": [("bullish", "100", 8)],
            "choch": [],
            "level_status": {8: ("100", "HIGH", "broken")},
        },
    )


# --------------------------------------------------------------------------
# S10 — FVG filled vs CE touch
# --------------------------------------------------------------------------


def _fvg_base_rows() -> list[tuple[str, str, str, str]]:
    rows = _flat(12)
    rows += [
        ("100", "100.2", "99.9", "100.1"),  # 12
        ("100.1", "100.3", "100", "100.2"),  # 13
        ("100.2", "102.5", "100.1", "102"),  # 14: displacement
        ("102", "103", "102", "102.8"),  # 15: FVG [100.3,102]
        ("102.8", "103.2", "102.5", "103"),  # 16
        ("103", "103.5", "102.8", "103.2"),  # 17: H
    ]
    return rows


def fvg_filled() -> Scenario:
    rows = _fvg_base_rows()
    rows += [
        ("103.2", "103.4", "99.5", "100"),  # 18: fill penuh (L)
        # High 19 dijaga >= low[17] agar tidak terbentuk FVG bearish
        # artifisial di candle pemulihan.
        ("100", "102.8", "99.8", "100.5"),  # 19
        ("100.5", "101.5", "100.2", "101"),  # 20
        ("101", "101.5", "100.8", "101.2"),  # 21
        ("101.2", "101.8", "101", "101.5"),  # 22
        ("101.5", "101.9", "101.2", "101.7"),  # 23
        ("101.7", "102", "101.5", "101.8"),  # 24
        ("101.8", "102.1", "101.6", "102"),  # 25
        ("102", "102.2", "101.8", "102.1"),  # 26
        ("102.1", "102.3", "102", "102.2"),  # 27
    ]
    return Scenario(
        name="fvg_filled",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "fvgs": [("BULLISH", "100.3", "102", True)],
            "swings": [(17, "HIGH", "103.5"), (18, "LOW", "99.5")],
        },
    )


def fvg_ce_touch() -> Scenario:
    rows = _fvg_base_rows()
    rows += [
        ("103.2", "103.4", "101", "102"),  # 18: sentuh CE (101.15), bukan fill (L)
        # High 19 dijaga >= low[17] agar tidak terbentuk FVG bearish
        # artifisial di candle pemulihan.
        ("102", "102.8", "101.8", "102.2"),  # 19
        ("102.2", "102.6", "102", "102.4"),  # 20
        ("102.4", "102.8", "102.2", "102.6"),  # 21
        ("102.6", "103", "102.4", "102.8"),  # 22
        ("102.8", "103.2", "102.6", "103"),  # 23
        ("103", "103.4", "102.8", "103.2"),  # 24
        ("103.2", "103.6", "103", "103.4"),  # 25
        ("103.4", "103.8", "103.2", "103.6"),  # 26
        ("103.6", "104", "103.4", "103.8"),  # 27
    ]
    return Scenario(
        name="fvg_ce_touch",
        market_class="crypto",
        symbol="BTCUSDT",
        timeframe="1h",
        candles=_candles(rows),
        expected={
            "fvgs": [("BULLISH", "100.3", "102", False)],
            "swings": [(17, "HIGH", "103.5"), (18, "LOW", "101")],
        },
    )


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------


def all_scenarios() -> list[Scenario]:
    """Seluruh skenario validasi (urutan deterministik)."""

    return [
        uptrend_bos_crypto(),
        downtrend_choch_fx(),
        downtrend_continuation_fx(),
        range_metal(),
        double_top_crypto(),
        ob_lifecycle_tap(),
        ob_lifecycle_pre_confirmation(),
        outside_bar(),
        ambiguous_touch_fx(),
        ob_no_base(),
        mtf_misaligned(),
        mtf_aligned(),
        sweep_wick(),
        sweep_broken(),
        fvg_filled(),
        fvg_ce_touch(),
    ]


SCENARIOS: list[Scenario] = all_scenarios()
