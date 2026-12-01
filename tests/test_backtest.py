"""Tests untuk backtesting harness (Tahap D).

Lapisan: model biaya, resample, metrik pada trade buatan tangan,
deteksi first-touch, strategi OB-retest end-to-end pada deret sintetis
kecil (termasuk kasus ambigu SL+TP1 satu candle), walk-forward, dan CLI.
Semua data sintetis/offline — tanpa jaringan, tanpa API key.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from smc_prompt.backtest import (
    BacktestResult,
    BacktestTrade,
    CostModel,
    _first_touch_index,
    default_costs,
    load_fixture,
    resample,
    run_backtest,
    walk_forward,
    main,
)
from smc_prompt.models import Candle

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "backtest"

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _candle(index: int, open_: str, high: str, low: str, close: str) -> Candle:
    open_time = BASE + index * timedelta(hours=1)
    return Candle(
        open_time=open_time,
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("100"),
        close_time=open_time + timedelta(hours=1),
        is_closed=True,
    )


def _flat(count: int, price: str = "100") -> list[Candle]:
    return [
        _candle(i, price, "100.1", "99.9", price) for i in range(count)
    ]


# ---------------------------------------------------------------------------
# Model biaya
# ---------------------------------------------------------------------------


def test_cost_model_entry_exit_bps() -> None:
    costs = CostModel(
        spread_bps=Decimal("2"),
        commission_bps=Decimal("4"),
        slippage_bps=Decimal("2"),
    )
    # Spread sekali + komisi 2x + slippage 2x.
    assert costs.entry_exit_bps() == Decimal("14")


def test_default_costs_per_market_class() -> None:
    crypto = default_costs("crypto")
    assert crypto.funding_rate_8h_bps > 0
    assert crypto.swap_per_day_bps == 0
    fx = default_costs("fx")
    assert fx.funding_rate_8h_bps == 0
    assert fx.swap_per_day_bps > 0
    assert fx.commission_bps == 0
    metal = default_costs("metal")
    assert metal.spread_bps > fx.spread_bps


# ---------------------------------------------------------------------------
# Load + resample
# ---------------------------------------------------------------------------


def test_load_fixture_shape() -> None:
    for market in ("crypto", "fx", "metal"):
        candles = load_fixture(FIXTURES / f"{market}.csv")
        assert len(candles) == 2880
        assert candles[0].open_time == BASE
        assert candles[-1].open_time == BASE + 2879 * timedelta(minutes=5)
        assert all(c.is_closed for c in candles)


def test_load_fixture_deterministic() -> None:
    first = load_fixture(FIXTURES / "crypto.csv")
    second = load_fixture(FIXTURES / "crypto.csv")
    assert [(c.open, c.high, c.low, c.close) for c in first] == [
        (c.open, c.high, c.low, c.close) for c in second
    ]
    # Harga awal fixture crypto adalah 60000 (lihat generator).
    assert first[0].open == Decimal("60000")


def test_resample_identity_5m() -> None:
    candles = load_fixture(FIXTURES / "fx.csv")[:50]
    assert resample(candles, 5) == candles


def test_resample_15m_aggregates_ohlc() -> None:
    candles = load_fixture(FIXTURES / "fx.csv")[:6]
    bars = resample(candles, 15)
    assert len(bars) == 2
    first = bars[0]
    assert first.open == candles[0].open
    assert first.high == max(c.high for c in candles[:3])
    assert first.low == min(c.low for c in candles[:3])
    assert first.close == candles[2].close
    assert first.volume == sum((c.volume for c in candles[:3]), Decimal(0))


def test_resample_rejects_non_multiple_of_5() -> None:
    candles = load_fixture(FIXTURES / "fx.csv")[:10]
    with pytest.raises(ValueError):
        resample(candles, 7)


# ---------------------------------------------------------------------------
# First-touch
# ---------------------------------------------------------------------------


def test_first_touch_long_sl_first() -> None:
    candles = [
        _candle(0, "100", "101", "99", "100"),
        _candle(1, "100", "101", "97", "99"),  # SL 98 tersentuh
        _candle(2, "99", "103", "99", "102"),
    ]
    index, touched = _first_touch_index(
        candles, direction="long", sl=Decimal("98"), tp1=Decimal("102")
    )
    assert (index, touched) == (1, "sl")


def test_first_touch_long_tp1_first() -> None:
    candles = [
        _candle(0, "100", "101", "99", "100"),
        _candle(1, "100", "103", "100", "102"),  # TP1 102 tersentuh
        _candle(2, "102", "102", "97", "98"),
    ]
    index, touched = _first_touch_index(
        candles, direction="long", sl=Decimal("98"), tp1=Decimal("102")
    )
    assert (index, touched) == (1, "tp1")


def test_first_touch_ambiguous_same_candle() -> None:
    candles = [
        _candle(0, "100", "101", "99", "100"),
        _candle(1, "100", "103", "97", "100"),  # SL dan TP1 sekaligus
    ]
    index, touched = _first_touch_index(
        candles, direction="long", sl=Decimal("98"), tp1=Decimal("102")
    )
    assert (index, touched) == (1, "ambiguous")


def test_first_touch_none() -> None:
    candles = [_candle(0, "100", "101", "99", "100")]
    assert _first_touch_index(
        candles, direction="long", sl=Decimal("98"), tp1=Decimal("102")
    ) == (None, None)


# ---------------------------------------------------------------------------
# Metrik pada trade buatan tangan
# ---------------------------------------------------------------------------


def _trade(net_r: str, outcome: str = "tp1") -> BacktestTrade:
    return BacktestTrade(
        entry_time=BASE,
        exit_time=BASE,
        direction="long",
        entry=Decimal("100"),
        sl=Decimal("99"),
        tp1=Decimal("101"),
        exit_price=Decimal("101"),
        gross_r=Decimal(net_r),
        cost_r=Decimal("0"),
        funding_r=Decimal("0"),
        net_r=Decimal(net_r),
        holding_bars=2,
        outcome=outcome,
    )


def test_metrics_hand_built() -> None:
    result = BacktestResult(
        fixture="test",
        preset="balanced",
        interval_minutes=15,
        bars=100,
        trades=[_trade("1"), _trade("1"), _trade("-1"), _trade("-1"), _trade("-1")],
    )
    assert result.n_trades == 5
    assert result.wins == 2
    assert result.win_rate == pytest.approx(0.4)
    assert result.gross_win_r == Decimal("2")
    assert result.gross_loss_r == Decimal("3")
    assert result.profit_factor == pytest.approx(2 / 3)
    assert result.expectancy_r == pytest.approx(-0.2)
    assert result.total_net_r == Decimal("-1")
    # Equity: +1, +2, +1, 0, -1 -> peak 2, trough -1 -> DD 3.
    assert result.max_drawdown_r == Decimal("3")


def test_metrics_empty_result() -> None:
    result = BacktestResult(
        fixture="test", preset="balanced", interval_minutes=15, bars=100
    )
    assert result.n_trades == 0
    assert result.win_rate is None
    assert result.profit_factor is None
    assert result.expectancy_r is None
    assert result.expectancy_ci95 is None
    assert result.max_drawdown_r == Decimal("0")
    assert result.avg_holding_bars is None


def test_metrics_profit_factor_infinite_without_losses() -> None:
    result = BacktestResult(
        fixture="test",
        preset="balanced",
        interval_minutes=15,
        bars=100,
        trades=[_trade("1"), _trade("2")],
    )
    assert result.profit_factor == float("inf")


# ---------------------------------------------------------------------------
# Strategi end-to-end pada deret kecil
# ---------------------------------------------------------------------------


def _ambiguous_series() -> list[Candle]:
    """V kecil (agar analyze() punya swing HIGH+LOW sejak awal), lalu
    OB bullish [98,101] diketuk, lalu satu candle menyentuh SL 98 dan
    TP1 106 sekaligus -> trade ambiguous (-1R).

    V di depan penting: deret yang sepenuhnya datar membuat analyze()
    gagal (tanpa swing) sampai bar 29, sehingga harness tidak pernah
    melihat OB dalam keadaan unmitigated dan sinyal tap-nya hilang.
    """

    rows = [
        _candle(0, "100", "100.2", "99.8", "99.9"),
        _candle(1, "99.9", "100", "99.6", "99.7"),
        _candle(2, "99.7", "99.8", "99.4", "99.5"),
        _candle(3, "99.5", "99.6", "99.2", "99.3"),
        _candle(4, "99.3", "99.4", "99.0", "99.1"),  # L
        _candle(5, "99.1", "99.3", "99.1", "99.2"),
        _candle(6, "99.2", "99.5", "99.2", "99.4"),
        _candle(7, "99.4", "99.8", "99.3", "99.7"),
        _candle(8, "99.7", "100.1", "99.5", "100.0"),
        _candle(9, "100.0", "100.4", "99.8", "100.3"),  # H
        _candle(10, "100.3", "100.3", "100.0", "100.1"),
        _candle(11, "100.1", "100.2", "99.9", "100.0"),
    ]
    rows += [_candle(i, "100", "100.1", "99.9", "100") for i in range(12, 25)]
    rows += [
        _candle(25, "100", "101", "98", "99"),  # base bearish
        _candle(26, "99", "104", "99", "103.5"),  # displacement
        _candle(27, "103.5", "106", "102", "105"),  # FVG [101,102]
        _candle(28, "105", "105.5", "103", "104"),
        _candle(29, "104", "104.5", "100.5", "102"),  # tap OB
        _candle(30, "102", "102.5", "101.5", "102.2"),  # entry (open 102)
        _candle(31, "102.2", "106.5", "97.5", "102"),  # SL+TP1 sekaligus
        _candle(32, "102", "102.5", "101.5", "102"),
        _candle(33, "102", "102.5", "101.5", "102"),
        _candle(34, "102", "102.5", "101.5", "102"),
        _candle(35, "102", "102.5", "101.5", "102"),
        _candle(36, "102", "102.5", "101.5", "102"),
        _candle(37, "102", "102.5", "101.5", "102"),
        _candle(38, "102", "102.5", "101.5", "102"),
        _candle(39, "102", "102.5", "101.5", "102"),
    ]
    return rows


def test_ambiguous_trade_is_conservative_loss() -> None:
    result = run_backtest(
        _ambiguous_series(),
        fixture="synthetic",
        preset="swing",
        market_class="crypto",
    )
    assert result.n_trades == 1
    trade = result.trades[0]
    assert trade.outcome == "ambiguous"
    assert trade.ambiguous is True
    assert trade.gross_r == Decimal("-1")
    assert trade.entry == Decimal("102")
    assert trade.sl == Decimal("98")
    assert trade.direction == "long"
    assert result.n_ambiguous == 1


def test_backtest_is_deterministic() -> None:
    series = _ambiguous_series()
    first = run_backtest(
        series, fixture="synthetic", preset="swing", market_class="crypto"
    )
    second = run_backtest(
        series, fixture="synthetic", preset="swing", market_class="crypto"
    )
    assert [(t.entry, t.net_r, t.outcome) for t in first.trades] == [
        (t.entry, t.net_r, t.outcome) for t in second.trades
    ]


def test_backtest_on_fixture_head_produces_trades() -> None:
    raw = load_fixture(FIXTURES / "crypto.csv")[:600]  # 50 jam pertama
    series = resample(raw, 15)
    result = run_backtest(
        series, fixture="crypto", preset="balanced", market_class="crypto"
    )
    assert result.n_trades >= 5, "fixture head harus menghasilkan trade"
    # Filter risk minimum: tidak ada trade dengan biaya yang meledak.
    assert all(t.cost_r < Decimal("5") for t in result.trades)
    assert result.skipped_signals >= 0


def test_backtest_flat_series_has_no_trades() -> None:
    result = run_backtest(
        _flat(60), fixture="synthetic", preset="swing", market_class="crypto"
    )
    assert result.n_trades == 0
    assert result.win_rate is None


# ---------------------------------------------------------------------------
# Walk-forward
# ---------------------------------------------------------------------------


def test_walk_forward_splits_segments() -> None:
    raw = load_fixture(FIXTURES / "fx.csv")[:900]
    series = resample(raw, 15)
    results = walk_forward(
        series, fixture="fx", preset="balanced", market_class="fx", folds=3
    )
    assert len(results) == 3
    assert [r.fixture for r in results] == ["fx#wf1", "fx#wf2", "fx#wf3"]
    assert sum(r.bars for r in results) == len(series)
    # Tiap segmen dievaluasi mandiri: jumlah trade total <= run penuh
    # (batas segmen memotong trade yang melewati batas).
    full = run_backtest(
        series, fixture="fx", preset="balanced", market_class="fx"
    )
    assert sum(r.n_trades for r in results) <= full.n_trades + 3


def test_walk_forward_rejects_folds_lt_2() -> None:
    series = load_fixture(FIXTURES / "fx.csv")[:100]
    with pytest.raises(ValueError):
        walk_forward(
            series, fixture="fx", preset="balanced", market_class="fx", folds=1
        )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_single_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--fixture", "metal", "--preset", "swing"]) == 0
    out = capsys.readouterr().out
    assert "Backtest metal / swing" in out
    assert "DATA SINTETIS" in out


def test_cli_walk_forward(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(["--fixture", "fx", "--preset", "balanced", "--walk-forward", "2"]) == 0
    )
    out = capsys.readouterr().out
    assert "fx#wf1" in out
    assert "fx#wf2" in out


def test_cli_missing_fixture_file_returns_2(tmp_path: Path) -> None:
    assert (
        main(["--fixture", "crypto", "--preset", "balanced", "--fixtures-dir", str(tmp_path)])
        == 2
    )


def test_cli_invalid_preset_exits_2() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--preset", "tidak-ada"])
    assert exc.value.code == 2
