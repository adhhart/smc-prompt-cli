"""Universal Multi-market Instrument Registry (Tahap B).

Satu sumber kebenaran untuk "instrumen apa yang bisa dianalisis, di venue
mana, dan dengan semantik data apa". Registry ini menjawab temuan audit
``docs/AUDIT_MULTI_MARKET.md`` §3 (P1):

* Simbol tidak lagi disamakan begitu saja: ``BTCUSD`` dan ``BTCUSDT`` adalah
  dua instrumen berbeda (COIN-M perpetual vs USDT-M perpetual), dan altcoin
  ``spot`` berbeda dari altcoin ``futures`` meski kodenya sama.
* Setiap instrumen membawa ``asset_class``, ``market_type`` (spot / CFD /
  futures), ``base``/``quote``, kode simbol per provider, jenis kontrak,
  kalender sesi + timezone, tick size / presisi harga, semantik volume
  (``volume_kind``), dan benchmark yang sepadan dengan quote/market-nya.
* Provider routing mengikuti registry: akuisisi hanya mencoba provider yang
  benar-benar melayani instrumen tersebut; simbol yang tidak dikenal registry
  tetap lewat jalur lama (heuristik ``config.provider_symbol``) agar perilaku
  lama tidak berubah.

Prinsip yang dijaga: registry hanya menyimpan FAKTA metadata. Ia tidak
menafsirkan pasar, tidak mengubah hasil analisis, dan tidak pernah
memanggil jaringan. Tick size di sini adalah fallback dokumentasi; metadata
live (mis. ``exchangeInfo`` Binance) tetap otoritatif bila tersedia.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterable

from . import config as cfg
from .errors import ConfigError


class AssetClass(str, enum.Enum):
    """Kelas aset instrumen."""

    METAL = "metal"
    FOREX = "forex"
    CRYPTO = "crypto"


class MarketType(str, enum.Enum):
    """Jenis pasar tempat instrumen diperdagangkan."""

    SPOT = "spot"
    CFD = "cfd"
    FUTURES = "futures"


class VolumeKind(str, enum.Enum):
    """Semantik kolom volume pada satu seri candle.

    * ``TRADE`` — volume transaksi dalam satuan aset dasar (mis. klines
      Binance Futures: jumlah BTC yang diperdagangkan).
    * ``QUOTE`` — volume transaksi dalam satuan aset quote.
    * ``TICK`` — jumlah tick/kutipan, bukan volume transaksi (OANDA).
    * ``NONE`` — provider tidak melaporkan volume yang bermakna (mis.
      Twelve Data untuk FX/logam melaporkan 0).

    Relative volume hanya dihitung bila ``volume_kind`` termasuk
    ``TRADE``/``QUOTE`` (dan konsisten dalam satu seri); ``TICK``/``NONE``
    menonaktifkan fakta volume agar ambang yang sama tidak dibandingkan
    lintas semantik yang berbeda.
    """

    TRADE = "trade"
    QUOTE = "quote"
    TICK = "tick"
    NONE = "none"


#: Volume kinds yang boleh dipakai untuk relative volume.
COMPARABLE_VOLUME_KINDS: frozenset[VolumeKind] = frozenset(
    {VolumeKind.TRADE, VolumeKind.QUOTE}
)


@dataclass(frozen=True)
class SessionCalendar:
    """Kalender sesi perdagangan instrumen.

    ``timezone`` adalah zona waktu acuan sesi (nama IANA). ``trading_days``
    memakai konvensi ``datetime.weekday()`` (0=Senin .. 6=Minggu).
    ``daily_windows`` adalah daftar jendela ``("HH:MM", "HH:MM")`` dalam
    ``timezone`` tersebut. ``notes`` mencatat hal yang tidak bisa
    direpresentasikan sebagai jendela sederhana (mis. rollover harian dan DST).
    """

    timezone: str = "UTC"
    trading_days: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
    daily_windows: tuple[tuple[str, str], ...] = (("00:00", "24:00"),)
    notes: str = ""


#: Kalender 24/7 untuk crypto futures.
CRYPTO_SESSION = SessionCalendar(
    timezone="UTC",
    trading_days=(0, 1, 2, 3, 4, 5, 6),
    daily_windows=(("00:00", "24:00"),),
    notes="Crypto futures diperdagangkan 24/7 tanpa sesi harian.",
)

#: Kalender minggu FX/logam (OANDA / Twelve Data).
FX_SESSION = SessionCalendar(
    timezone="UTC",
    trading_days=(0, 1, 2, 3, 4),
    daily_windows=(("00:00", "24:00"),),
    notes=(
        "Minggu FX/logam berjalan Senin 00:00 UTC sampai Jumat 24:00 UTC "
        "(pasar buka Minggu ~22:00 UTC, tutup Jumat ~22:00 UTC). Rollover "
        "harian ~22:00 UTC (17:00 ET); jam UTC rollover bergeser saat DST "
        "Amerika/Eropa tidak sinkron — batas sesi harian tidak boleh "
        "diasumsikan tetap 24 jam untuk candle 1d/1w."
    ),
)


@dataclass(frozen=True)
class Instrument:
    """Satu instrumen yang dikenal registry.

    ``canonical`` adalah kode kanonik tanpa pemisah (mis. ``"XAUUSD"``,
    ``"BTCUSDT"``). ``provider_symbols`` hanya berisi kode yang TIDAK bisa
    diturunkan dari heuristik ``config.provider_symbol`` (mis. ``XAU/USD``);
    bila kosong untuk suatu provider, kode diturunkan dari heuristik tersebut.
    ``supported_providers`` adalah provider yang adaptornya saat ini bisa
    melayani instrumen ini — daftar KOSONG berarti instrumen dikenal tetapi
    belum ada adaptor yang melayaninya (routing menolak dengan pesan jelas,
    bukan diam-diam memetakan ke instrumen lain). ``tick_size`` adalah
    fallback dokumentasi; ``None`` berarti metadata live yang otoritatif.
    """

    canonical: str
    asset_class: AssetClass
    market_type: MarketType
    base: str
    quote: str
    contract_type: str
    supported_providers: tuple[str, ...] = ()
    provider_symbols: dict[str, str] = field(default_factory=dict)
    volume_kinds: dict[str, VolumeKind] = field(default_factory=dict)
    tick_size: Decimal | None = None
    session: SessionCalendar = CRYPTO_SESSION
    benchmark_symbol: str | None = None
    notes: str = ""


# --------------------------------------------------------------------------
# Katalog bawaan
# --------------------------------------------------------------------------

#: Provider kripto USDT-M Futures (rantai failover yang sama).
_CRYPTO_FUTURES_PROVIDERS: tuple[str, ...] = cfg.CRYPTO_FAILOVER_CHAIN

#: Provider FX/logam.
_FX_PROVIDERS: tuple[str, ...] = (cfg.PROVIDER_TWELVEDATA, cfg.PROVIDER_OANDA)

#: Volume klines crypto futures adalah volume transaksi aset dasar.
_CRYPTO_VOLUME: dict[str, VolumeKind] = {
    provider: VolumeKind.TRADE for provider in _CRYPTO_FUTURES_PROVIDERS
}

#: Volume FX/logam: OANDA = tick count, Twelve Data = tidak ada volume bermakna.
_FX_VOLUME: dict[str, VolumeKind] = {
    cfg.PROVIDER_TWELVEDATA: VolumeKind.NONE,
    cfg.PROVIDER_OANDA: VolumeKind.TICK,
}

#: Kode eksplisit yang tidak diturunkan heuristik (lihat config.PROVIDER_SYMBOLS).
_METAL_SYMBOLS: dict[str, dict[str, str]] = {
    "XAUUSD": {
        cfg.PROVIDER_TWELVEDATA: "XAU/USD",
        cfg.PROVIDER_OANDA: "XAU_USD",
    },
    "XAGUSD": {
        cfg.PROVIDER_TWELVEDATA: "XAG/USD",
        cfg.PROVIDER_OANDA: "XAG_USD",
    },
}


def _metal(
    canonical: str,
    base: str,
    *,
    tick_size: str,
) -> Instrument:
    return Instrument(
        canonical=canonical,
        asset_class=AssetClass.METAL,
        market_type=MarketType.CFD,
        base=base,
        quote="USD",
        contract_type="CFD",
        supported_providers=_FX_PROVIDERS,
        provider_symbols=dict(_METAL_SYMBOLS[canonical]),
        volume_kinds=dict(_FX_VOLUME),
        tick_size=Decimal(tick_size),
        session=FX_SESSION,
        benchmark_symbol=None,
        notes=(
            "Twelve Data melayani feed harga spot atas underlying yang sama; "
            "OANDA melayani CFD. Keduanya bukan venue yang sama — jangan "
            "mencampur harga spot dan CFD tanpa label."
        ),
    )


def _forex(canonical: str, base: str, quote: str) -> Instrument:
    tick = "0.001" if quote == "JPY" or base == "JPY" else "0.00001"
    return Instrument(
        canonical=canonical,
        asset_class=AssetClass.FOREX,
        market_type=MarketType.CFD,
        base=base,
        quote=quote,
        contract_type="CFD",
        supported_providers=_FX_PROVIDERS,
        provider_symbols={},
        volume_kinds=dict(_FX_VOLUME),
        tick_size=Decimal(tick),
        session=FX_SESSION,
        benchmark_symbol=None,
        notes=(
            "Pasangan FX generik dipetakan heuristik enam huruf "
            "(EURUSD -> EUR/USD / EUR_USD). Ketersediaan tetap bergantung "
            "pada katalog provider/akun."
        ),
    )


def _crypto_futures(canonical: str, base: str) -> Instrument:
    return Instrument(
        canonical=canonical,
        asset_class=AssetClass.CRYPTO,
        market_type=MarketType.FUTURES,
        base=base,
        quote="USDT",
        contract_type="USDT-M perpetual",
        supported_providers=_CRYPTO_FUTURES_PROVIDERS,
        provider_symbols={},
        volume_kinds=dict(_CRYPTO_VOLUME),
        tick_size=None,
        session=CRYPTO_SESSION,
        benchmark_symbol=None if base == "BTC" else "BTCUSDT",
        notes="",
    )


def _crypto_spot(canonical: str, base: str) -> Instrument:
    return Instrument(
        canonical=canonical,
        asset_class=AssetClass.CRYPTO,
        market_type=MarketType.SPOT,
        base=base,
        quote="USDT",
        contract_type="spot",
        supported_providers=(),
        provider_symbols={},
        volume_kinds={},
        tick_size=None,
        session=CRYPTO_SESSION,
        benchmark_symbol=None,
        notes=(
            "Instrumen spot dikenal registry tetapi belum ada adaptor spot; "
            "provider saat ini hanya melayani USDT-M futures. Jangan "
            "menggunakan data futures sebagai proksi spot tanpa label."
        ),
    )


def _build_catalog() -> tuple[Instrument, ...]:
    catalog: list[Instrument] = [
        _metal("XAUUSD", "XAU", tick_size="0.01"),
        _metal("XAGUSD", "XAG", tick_size="0.001"),
    ]
    # Forex majors.
    for pair in ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD"):
        catalog.append(_forex(pair, pair[:3], pair[3:]))
    # Forex minors.
    for pair in ("EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "EURAUD", "GBPCHF", "EURCHF"):
        catalog.append(_forex(pair, pair[:3], pair[3:]))
    # Forex crosses.
    for pair in ("AUDCAD", "NZDJPY", "CADJPY", "EURCAD", "AUDNZD", "GBPAUD"):
        catalog.append(_forex(pair, pair[:3], pair[3:]))
    # Crypto USDT-M futures.
    for base in (
        "BTC",
        "ETH",
        "SOL",
        "BNB",
        "XRP",
        "DOGE",
        "ADA",
        "LINK",
        "AVAX",
        "LTC",
        "DOT",
        "NEAR",
    ):
        catalog.append(_crypto_futures(f"{base}USDT", base))
    # BTCUSD adalah instrumen yang BERBEDA dari BTCUSDT: kontrak COIN-M
    # perpetual Binance. Adaptor saat ini memakai endpoint USDT-M (/fapi),
    # sehingga tidak ada provider yang bisa melayaninya — dicatat eksplisit
    # agar tidak pernah diam-diam dipetakan ke BTCUSDT.
    catalog.append(
        Instrument(
            canonical="BTCUSD",
            asset_class=AssetClass.CRYPTO,
            market_type=MarketType.FUTURES,
            base="BTC",
            quote="USD",
            contract_type="COIN-M perpetual",
            supported_providers=(),
            provider_symbols={cfg.PROVIDER_BINANCE: "BTCUSD_PERP"},
            volume_kinds={},
            tick_size=None,
            session=CRYPTO_SESSION,
            benchmark_symbol=None,
            notes=(
                "BTCUSD (COIN-M) BUKAN BTCUSDT (USDT-M) dan BUKAN BTC/USD "
                "spot. Melayaninya butuh adaptor COIN-M (/dapi), yang belum "
                "ada. Jangan memakai harga BTCUSDT sebagai proksi BTCUSD."
            ),
        )
    )
    # Altcoin spot (dikenal, belum dilayani).
    for base in ("BTC", "ETH", "SOL"):
        catalog.append(_crypto_spot(f"{base}USDT", base))
    return tuple(catalog)


#: Katalog bawaan (tidak berubah saat runtime).
CATALOG: tuple[Instrument, ...] = _build_catalog()

_BY_KEY: dict[tuple[str, MarketType], Instrument] = {
    (item.canonical, item.market_type): item for item in CATALOG
}

_BY_CANONICAL: dict[str, list[Instrument]] = {}
for _item in CATALOG:
    _BY_CANONICAL.setdefault(_item.canonical, []).append(_item)


# --------------------------------------------------------------------------
# Resolusi & routing
# --------------------------------------------------------------------------


def normalize_symbol(symbol: str) -> str:
    """Kanonikalisasi kode simbol (huruf besar, tanpa pemisah ``_/ -``)."""

    return (
        (symbol or "")
        .strip()
        .upper()
        .replace("_", "")
        .replace("/", "")
        .replace("-", "")
    )


def resolve_instrument(
    symbol: str,
    *,
    market_type: str | MarketType | None = None,
) -> Instrument | None:
    """Resolusi simbol ke :class:`Instrument`, atau ``None`` bila tak dikenal.

    Tanpa ``market_type``, simbol kripto yang punya varian spot dan futures
    default ke futures (perilaku CLI selama ini); FX/logam hanya punya satu
    varian. Bila ``market_type`` diminta tetapi simbol itu tidak tersedia
    pada jenis pasar tersebut, raise :class:`ConfigError` yang menyebut jenis
    pasar yang tersedia — ini kesalahan pengguna, bukan simbol tak dikenal.
    """

    canonical = normalize_symbol(symbol)
    variants = _BY_CANONICAL.get(canonical)
    if not variants:
        return None

    if market_type is None:
        for item in variants:
            if item.market_type is MarketType.FUTURES:
                return item
        return variants[0]

    wanted = (
        market_type
        if isinstance(market_type, MarketType)
        else MarketType(str(market_type).strip().lower())
    )
    for item in variants:
        if item.market_type is wanted:
            return item
    available = ", ".join(sorted(v.market_type.value for v in variants))
    raise ConfigError(
        f"Simbol '{canonical}' tidak tersedia sebagai {wanted.value}. "
        f"Jenis pasar yang tersedia: {available}."
    )


def providers_for(instrument: Instrument) -> tuple[str, ...]:
    """Provider yang adaptornya saat ini bisa melayani ``instrument``."""

    return tuple(instrument.supported_providers)


def provider_symbol_for(instrument: Instrument, provider: str) -> str:
    """Kode simbol provider untuk ``instrument``.

    Memakai tabel eksplisit registry bila ada; bila tidak, mendelegasikan ke
    heuristik ``config.provider_symbol`` agar simbol baru tetap bisa lewat.
    """

    explicit = instrument.provider_symbols.get(provider)
    if explicit is not None:
        return explicit
    return cfg.provider_symbol(provider, instrument.canonical)


def volume_kind_for(instrument: Instrument, provider: str) -> VolumeKind:
    """Semantik volume ``instrument`` pada ``provider`` tertentu."""

    if provider in instrument.volume_kinds:
        return instrument.volume_kinds[provider]
    if provider == cfg.PROVIDER_OANDA:
        return VolumeKind.TICK
    if provider == cfg.PROVIDER_TWELVEDATA:
        return VolumeKind.NONE
    return VolumeKind.TRADE


def is_volume_comparable(instrument: Instrument, provider: str) -> bool:
    """True bila relative volume boleh dihitung untuk pasangan ini.

    Hanya ``trade``/``quote`` yang sebanding; ``tick`` (OANDA) dan ``none``
    (Twelve Data FX/logam) menonaktifkan fakta volume.
    """

    return volume_kind_for(instrument, provider) in COMPARABLE_VOLUME_KINDS


def benchmark_for(instrument: Instrument) -> str | None:
    """Simbol benchmark BTC yang sepadan dengan quote/market instrumen.

    ``BTCUSDT`` hanya untuk altcoin USDT-M futures; BTC sendiri, FX, logam,
    dan spot tidak mendapat benchmark (``None``) — jangan memakai benchmark
    USDT-M untuk pasar yang quote/venue-nya berbeda.
    """

    return instrument.benchmark_symbol


def list_instruments(
    *,
    asset_class: str | AssetClass | None = None,
    market_type: str | MarketType | None = None,
    provider: str | None = None,
) -> tuple[Instrument, ...]:
    """Daftar instrumen katalog, difilter secara opsional."""

    wanted_class = (
        asset_class
        if isinstance(asset_class, AssetClass) or asset_class is None
        else AssetClass(str(asset_class).strip().lower())
    )
    wanted_market = (
        market_type
        if isinstance(market_type, MarketType) or market_type is None
        else MarketType(str(market_type).strip().lower())
    )
    out: list[Instrument] = []
    for item in CATALOG:
        if wanted_class is not None and item.asset_class is not wanted_class:
            continue
        if wanted_market is not None and item.market_type is not wanted_market:
            continue
        if provider is not None and provider not in item.supported_providers:
            continue
        out.append(item)
    return tuple(out)


def describe(instrument: Instrument) -> str:
    """Satu baris ringkasan instrumen untuk CLI (``--list-instruments``)."""

    providers = (
        ", ".join(cfg.provider_label(p) for p in instrument.supported_providers)
        or "— (belum ada adaptor)"
    )
    tick = (
        str(instrument.tick_size)
        if instrument.tick_size is not None
        else "live (exchangeInfo)"
    )
    benchmark = instrument.benchmark_symbol or "—"
    return (
        f"{instrument.canonical:<10} {instrument.asset_class.value:<6} "
        f"{instrument.market_type.value:<7} {instrument.contract_type:<16} "
        f"tick={tick:<18} benchmark={benchmark:<8} providers: {providers}"
    )


def describe_all() -> str:
    """Tabel katalog lengkap untuk CLI (``--list-instruments``)."""

    header = (
        f"{'SIMBOL':<10} {'ASET':<6} {'PASAR':<7} {'KONTRAK':<16} "
        f"{'TICK':<23} {'BENCHMARK':<17} PROVIDER"
    )
    lines = [header, "-" * len(header)]
    for item in CATALOG:
        lines.append(describe(item))
    lines.append("")
    lines.append(
        "Catatan: BTCUSD (COIN-M) dan altcoin spot dikenal tetapi belum ada "
        "adaptor yang melayaninya; routing menolak dengan pesan jelas "
        "daripada memetakan diam-diam ke BTCUSDT / futures."
    )
    return "\n".join(lines)


def supported_providers_for_symbol(
    symbol: str,
    *,
    market_type: str | MarketType | None = None,
) -> tuple[str, ...] | None:
    """Provider untuk simbol, atau ``None`` bila simbol tak dikenal registry."""

    instrument = resolve_instrument(symbol, market_type=market_type)
    if instrument is None:
        return None
    return providers_for(instrument)
