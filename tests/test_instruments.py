"""Tests for the Universal Multi-market Instrument Registry (Tahap B).

Covers symbol resolution (including the BTCUSD != BTCUSDT distinction),
provider routing, volume semantics, benchmark mapping, acquisition wiring,
and the ``--list-instruments`` / ``--market-type`` CLI surface.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from click.testing import CliRunner

from smc_prompt import config as cfg
from smc_prompt import instruments as registry
from smc_prompt.cli import main as cli_main
from smc_prompt.errors import ConfigError
from smc_prompt.market_acquisition import acquire_market_snapshot
from smc_prompt.market_context import fetch_btc_benchmark_context
from smc_prompt.models import Candle
from smc_prompt.provider_base import SymbolMetadata
from tests.conftest import make_candle


# --------------------------------------------------------------------------
# Resolution
# --------------------------------------------------------------------------


def test_resolve_xauusd_metal_cfd():
    inst = registry.resolve_instrument("XAUUSD")
    assert inst is not None
    assert inst.asset_class is registry.AssetClass.METAL
    assert inst.market_type is registry.MarketType.CFD
    assert inst.base == "XAU" and inst.quote == "USD"
    assert inst.tick_size == Decimal("0.01")
    assert set(registry.providers_for(inst)) == {"twelvedata", "oanda"}


def test_resolve_forex_major_and_minor():
    eur = registry.resolve_instrument("EURUSD")
    assert eur is not None
    assert eur.asset_class is registry.AssetClass.FOREX
    assert eur.market_type is registry.MarketType.CFD
    assert eur.tick_size == Decimal("0.00001")
    jpy = registry.resolve_instrument("USDJPY")
    assert jpy is not None and jpy.tick_size == Decimal("0.001")
    cross = registry.resolve_instrument("EURJPY")
    assert cross is not None and cross.tick_size == Decimal("0.001")


def test_resolve_crypto_futures_default():
    btc = registry.resolve_instrument("BTCUSDT")
    assert btc is not None
    assert btc.market_type is registry.MarketType.FUTURES
    assert btc.contract_type == "USDT-M perpetual"
    assert set(registry.providers_for(btc)) == set(cfg.CRYPTO_FAILOVER_CHAIN)
    assert registry.benchmark_for(btc) is None  # BTC is its own benchmark
    eth = registry.resolve_instrument("ETHUSDT")
    assert eth is not None and registry.benchmark_for(eth) == "BTCUSDT"


def test_btcusd_is_not_btcusdt():
    """BTCUSD (COIN-M) dan BTCUSDT (USDT-M) adalah dua instrumen berbeda."""
    usd = registry.resolve_instrument("BTCUSD")
    usdt = registry.resolve_instrument("BTCUSDT")
    assert usd is not None and usdt is not None
    assert usd.canonical == "BTCUSD"
    assert usd.contract_type == "COIN-M perpetual"
    assert usd.market_type is registry.MarketType.FUTURES
    assert usdt.contract_type == "USDT-M perpetual"
    assert usd is not usdt
    # Belum ada adaptor COIN-M: routing harus menolak, bukan memetakan ke BTCUSDT.
    assert registry.providers_for(usd) == ()


def test_resolve_spot_variant_explicit():
    spot = registry.resolve_instrument("ETHUSDT", market_type="spot")
    assert spot is not None
    assert spot.market_type is registry.MarketType.SPOT
    assert registry.providers_for(spot) == ()
    futures = registry.resolve_instrument("ETHUSDT", market_type="futures")
    assert futures is not None and futures.market_type is registry.MarketType.FUTURES
    # Default tanpa market_type adalah futures (perilaku lama).
    assert registry.resolve_instrument("ETHUSDT") is futures


def test_resolve_unknown_symbol_returns_none():
    assert registry.resolve_instrument("TESTUSDT") is None
    assert registry.resolve_instrument("NOTAREALSYMBOL") is None
    assert registry.resolve_instrument("") is None


def test_resolve_normalizes_separators_and_case():
    assert registry.resolve_instrument("btcusdt") is registry.resolve_instrument("BTCUSDT")
    assert registry.resolve_instrument("BTC/USDT") is registry.resolve_instrument("BTCUSDT")
    assert registry.resolve_instrument("xau_usd") is registry.resolve_instrument("XAUUSD")


def test_resolve_wrong_market_type_raises_with_available_types():
    with pytest.raises(ConfigError, match="tidak tersedia sebagai spot"):
        registry.resolve_instrument("BTCUSD", market_type="spot")
    with pytest.raises(ConfigError, match="tidak tersedia sebagai futures"):
        registry.resolve_instrument("XAUUSD", market_type="futures")


def test_resolve_invalid_market_type_string():
    with pytest.raises(ValueError):
        registry.resolve_instrument("BTCUSDT", market_type="perpetual")


# --------------------------------------------------------------------------
# Provider symbols, volume, benchmark
# --------------------------------------------------------------------------


def test_provider_symbol_for_explicit_metal_codes():
    xau = registry.resolve_instrument("XAUUSD")
    assert xau is not None
    assert registry.provider_symbol_for(xau, "twelvedata") == "XAU/USD"
    assert registry.provider_symbol_for(xau, "oanda") == "XAU_USD"
    xag = registry.resolve_instrument("XAGUSD")
    assert xag is not None
    assert registry.provider_symbol_for(xag, "twelvedata") == "XAG/USD"
    assert registry.provider_symbol_for(xag, "oanda") == "XAG_USD"


def test_provider_symbol_for_falls_back_to_heuristic():
    btc = registry.resolve_instrument("BTCUSDT")
    assert btc is not None
    assert registry.provider_symbol_for(btc, "mexc") == "BTC_USDT"
    assert registry.provider_symbol_for(btc, "gate") == "BTC_USDT"
    assert registry.provider_symbol_for(btc, "binance") == "BTCUSDT"
    eur = registry.resolve_instrument("EURUSD")
    assert eur is not None
    assert registry.provider_symbol_for(eur, "twelvedata") == "EUR/USD"
    assert registry.provider_symbol_for(eur, "oanda") == "EUR_USD"


def test_volume_kinds_and_comparability():
    btc = registry.resolve_instrument("BTCUSDT")
    xau = registry.resolve_instrument("XAUUSD")
    assert btc is not None and xau is not None
    assert registry.volume_kind_for(btc, "binance") is registry.VolumeKind.TRADE
    assert registry.is_volume_comparable(btc, "binance") is True
    assert registry.volume_kind_for(xau, "oanda") is registry.VolumeKind.TICK
    assert registry.volume_kind_for(xau, "twelvedata") is registry.VolumeKind.NONE
    assert registry.is_volume_comparable(xau, "oanda") is False
    assert registry.is_volume_comparable(xau, "twelvedata") is False
    eur = registry.resolve_instrument("EURUSD")
    assert eur is not None
    assert registry.is_volume_comparable(eur, "oanda") is False


def test_benchmark_mapping():
    assert registry.benchmark_for(registry.resolve_instrument("ETHUSDT")) == "BTCUSDT"  # type: ignore[arg-type]
    assert registry.benchmark_for(registry.resolve_instrument("BTCUSDT")) is None  # type: ignore[arg-type]
    assert registry.benchmark_for(registry.resolve_instrument("XAUUSD")) is None  # type: ignore[arg-type]
    assert registry.benchmark_for(registry.resolve_instrument("EURUSD")) is None  # type: ignore[arg-type]
    assert registry.benchmark_for(registry.resolve_instrument("BTCUSD")) is None  # type: ignore[arg-type]


def test_list_instruments_filters():
    assert len(registry.list_instruments(asset_class="forex")) == 20
    assert len(registry.list_instruments(market_type="spot")) == 3
    assert len(registry.list_instruments(market_type="futures")) == 13
    assert len(registry.list_instruments(provider="binance")) == 12
    assert len(registry.list_instruments(provider="oanda")) == 22
    assert len(registry.list_instruments(asset_class="metal")) == 2
    assert registry.list_instruments(asset_class="crypto", market_type="spot")


def test_describe_all_lists_btcusd_warning():
    text = registry.describe_all()
    assert "XAUUSD" in text
    assert "BTCUSD" in text
    assert "BTCUSDT" in text
    assert "COIN-M" in text
    assert "belum ada adaptor" in text


def test_session_calendars():
    btc = registry.resolve_instrument("BTCUSDT")
    xau = registry.resolve_instrument("XAUUSD")
    assert btc is not None and xau is not None
    assert btc.session.timezone == "UTC"
    assert btc.session.trading_days == (0, 1, 2, 3, 4, 5, 6)
    assert xau.session.trading_days == (0, 1, 2, 3, 4)
    assert "DST" in xau.session.notes


# --------------------------------------------------------------------------
# Config wiring
# --------------------------------------------------------------------------


def test_build_config_market_type():
    config = cfg.build_config("ETHUSDT", market_type="spot")
    assert config.market_type == "spot"
    assert cfg.build_config("ETHUSDT").market_type is None
    with pytest.raises(ConfigError, match="--market-type must be one of"):
        cfg.build_config("ETHUSDT", market_type="perpetual")


# --------------------------------------------------------------------------
# Acquisition routing (stub fetcher, no network)
# --------------------------------------------------------------------------


class _StubFetcher:
    """Fetcher minimal untuk mode candles_only (tanpa jaringan)."""

    def __init__(self, config: cfg.Config) -> None:
        self._config = config

    @property
    def price_notes(self) -> tuple[str, ...]:
        return ()

    def validate_symbol(self) -> SymbolMetadata:
        return SymbolMetadata(symbol=self._config.symbol, status="TRADING")

    def fetch_server_time(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=timezone.utc)

    def with_now(self, moment: datetime) -> "_StubFetcher":
        return self

    def fetch_klines(self, interval: str, limit: int, *, symbol: str | None = None) -> list[Candle]:
        return [
            make_candle(i, high=str(100 + i), low=str(99 + i))
            for i in range(30)
        ]

    def fetch_current_price(
        self,
        *,
        reference_candle: Candle | None = None,
        tolerance: Decimal | None = None,
    ) -> Decimal:
        return Decimal("100")


def _stub_factory(provider_name: str, active_config: cfg.Config, **kwargs):  # type: ignore[no-untyped-def]
    return _StubFetcher(active_config)


def test_acquisition_rejects_btcusd_no_provider():
    config = cfg.build_config("BTCUSD", provider="binance")
    with pytest.raises(ConfigError, match="belum ada adaptor"):
        acquire_market_snapshot(
            config, mode="candles_only", single_interval="1h", single_candles=5,
            source_factory=_stub_factory,
        )


def test_acquisition_rejects_xauusd_on_binance():
    config = cfg.build_config("XAUUSD", provider="binance")
    with pytest.raises(ConfigError, match="tidak dilayani oleh provider"):
        acquire_market_snapshot(
            config, mode="candles_only", single_interval="1h", single_candles=5,
            source_factory=_stub_factory,
        )


def test_acquisition_rejects_spot_without_adaptor():
    config = cfg.build_config("ETHUSDT", provider="binance", market_type="spot")
    with pytest.raises(ConfigError, match="belum ada adaptor"):
        acquire_market_snapshot(
            config, mode="candles_only", single_interval="1h", single_candles=5,
            source_factory=_stub_factory,
        )


def test_acquisition_accepts_xauusd_on_twelvedata_and_gates_volume():
    # volume_available=True dipaksa untuk membuktikan registry mematikannya.
    config = cfg.build_config(
        "XAUUSD", provider="twelvedata", volume_available=True
    )
    snapshot = acquire_market_snapshot(
        config, mode="candles_only", single_interval="1h", single_candles=5,
        source_factory=_stub_factory,
    )
    assert snapshot.active_config.volume_available is False
    assert len(snapshot.selected_candles) == 5


def test_acquisition_unknown_symbol_passes_through_legacy():
    config = cfg.build_config("TESTUSDT", provider="binance")
    snapshot = acquire_market_snapshot(
        config, mode="candles_only", single_interval="1h", single_candles=5,
        source_factory=_stub_factory,
    )
    assert snapshot.active_config.volume_available is True
    assert len(snapshot.selected_candles) == 5


# --------------------------------------------------------------------------
# Benchmark wiring (no network: only the "" paths)
# --------------------------------------------------------------------------


def test_benchmark_context_empty_for_spot_and_btc():
    spot = cfg.build_config("ETHUSDT", provider="binance", market_type="spot")
    assert fetch_btc_benchmark_context(spot) == ""
    btc = cfg.build_config("BTCUSDT", provider="binance")
    assert fetch_btc_benchmark_context(btc) == ""
    fx = cfg.build_config("EURUSD", provider="oanda")
    assert fetch_btc_benchmark_context(fx) == ""
    offline = cfg.build_config("ETHUSDT", provider="binance")
    assert fetch_btc_benchmark_context(offline, offline_mode=True) == ""


# --------------------------------------------------------------------------
# CLI surface
# --------------------------------------------------------------------------


def test_cli_list_instruments():
    runner = CliRunner()
    result = runner.invoke(cli_main, ["--list-instruments"])
    assert result.exit_code == 0, result.output
    assert "XAUUSD" in result.output
    assert "BTCUSD" in result.output
    assert "COIN-M" in result.output
    assert "BTCUSDT" in result.output


def test_cli_market_type_invalid_choice():
    runner = CliRunner()
    result = runner.invoke(cli_main, ["BTCUSDT", "--market-type", "perpetual"])
    assert result.exit_code == 2
