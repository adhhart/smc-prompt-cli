"""Tests untuk SMC Validation Engine (Tahap C).

Dua lapis pengujian:

1. **Skenario sintetis** (:mod:`smc_prompt.validation_scenarios`): deret
   candle buatan yang hasilnya sudah diketahui dari konstruksi. Engine
   harus lolos semuanya — ini membuktikan kebenaran algoritma, bukan
   sekadar konsistensi dengan test lama.
2. **Kontrol negatif**: ekspektasi yang sengaja dirusak HARUS gagal —
   membuktikan engine benar-benar membedakan (bukan selalu PASS).
3. **Unit test** untuk detektor BOS/CHoCH dan kasus-kasus audit
   (lifecycle OB, outside bar, first-touch ambigu, OB tanpa base).
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from smc_prompt import config as cfg
from smc_prompt.models import SwingType
from smc_prompt.structure_analyzer import analyze
from smc_prompt.trade_plan import build_trade_plan, compute_excursion
from smc_prompt.validation import (
    StructureBreak,
    detect_bos,
    detect_choch,
    main,
    run_all_scenarios,
    validate_scenario,
)
from smc_prompt.validation_scenarios import (
    SCENARIOS,
    ambiguous_touch_fx,
    double_top_crypto,
    downtrend_choch_fx,
    fvg_ce_touch,
    fvg_filled,
    mtf_misaligned,
    ob_lifecycle_pre_confirmation,
    ob_lifecycle_tap,
    ob_no_base,
    outside_bar,
    range_metal,
    sweep_broken,
    sweep_wick,
    uptrend_bos_crypto,
)

from tests.conftest import make_candle, make_swing


def _analyze_scenario(scenario):
    """Jalankan analyze() penuh untuk satu skenario (mirror _analyze_leg)."""

    config = cfg.build_config(
        scenario.symbol,
        swing_lookback=scenario.swing_lookback,
        **scenario.config_overrides,
    )
    candles = list(scenario.candles)
    return analyze(
        candles,
        timeframe=scenario.timeframe,
        requested=len(candles),
        current_price=candles[-1].close,
        config=config,
    )


# ---------------------------------------------------------------------------
# Skenario sintetis
# ---------------------------------------------------------------------------


def test_all_scenarios_pass() -> None:
    reports = run_all_scenarios()
    failed = [r.scenario for r in reports if r.failed]
    assert not failed, f"scenarios failed: {failed}"
    assert len(reports) == len(SCENARIOS) == 16


def test_each_scenario_has_checks() -> None:
    for report in run_all_scenarios():
        assert len(report.checks) >= 1, report.scenario


def test_scenarios_cover_all_market_classes() -> None:
    classes = {s.market_class for s in SCENARIOS}
    assert classes == {"crypto", "fx", "metal"}
    names = [s.name for s in SCENARIOS]
    assert len(names) == len(set(names)), "scenario names must be unique"


def test_validation_cli_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "16/16 scenarios PASS" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Kontrol negatif — ekspektasi rusak harus gagal
# ---------------------------------------------------------------------------


def _corrupted(scenario, **overrides):
    expected = dict(scenario.expected)
    expected.update(overrides)
    return dataclasses.replace(scenario, expected=expected)


def test_corrupted_structure_expectation_fails() -> None:
    report = validate_scenario(_corrupted(uptrend_bos_crypto(), structure="Bearish"))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "structure" in failed_names


def test_corrupted_bos_expectation_fails() -> None:
    report = validate_scenario(_corrupted(uptrend_bos_crypto(), bos=[]))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "bos" in failed_names


def test_corrupted_swing_expectation_fails() -> None:
    wrong_swings = [(4, "LOW", "59901")] + list(uptrend_bos_crypto().expected["swings"][1:])
    report = validate_scenario(_corrupted(uptrend_bos_crypto(), swings=wrong_swings))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "swings" in failed_names


def test_corrupted_regime_expectation_fails() -> None:
    report = validate_scenario(_corrupted(range_metal(), regime="Trending"))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "regime" in failed_names


def test_corrupted_mtf_alignment_fails() -> None:
    report = validate_scenario(_corrupted(mtf_misaligned(), aligned=True))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "aligned" in failed_names


def test_corrupted_ob_expectation_fails() -> None:
    report = validate_scenario(_corrupted(ob_lifecycle_tap(), obs=[]))
    assert report.failed >= 1
    failed_names = {c.name for c in report.checks if not c.passed}
    assert "obs" in failed_names


# ---------------------------------------------------------------------------
# BOS / CHoCH — unit test pada swing list buatan tangan
# ---------------------------------------------------------------------------


def _closes(closes: list[str]) -> list:
    """Deret candle dengan close yang diberikan (high/low longgar)."""

    candles = []
    for index, close in enumerate(closes):
        value = Decimal(close)
        candles.append(
            make_candle(
                index,
                high=str(value + 1),
                low=str(value - 1),
                open_=close,
                close=close,
            )
        )
    return candles


def test_detect_bos_two_consecutive_closes() -> None:
    candles = _closes(["98", "99", "100", "99", "98", "101", "102", "101", "100", "99"])
    swings = [
        make_swing(2, "100", SwingType.HIGH),
        make_swing(4, "95", SwingType.LOW),
    ]
    events = detect_bos(candles, swings)
    assert events == [
        StructureBreak(
            kind="BOS",
            direction="bullish",
            level=Decimal("100"),
            swing_index=2,
            break_index=5,
            confirm_index=6,
        )
    ]


def test_detect_bos_wick_only_is_not_bos() -> None:
    candles = _closes(["98", "99", "100", "99", "98", "99", "99.5", "99", "99", "99"])
    # Candle 5 menembus 100 lewat wick (high 101) tapi close 99.
    candles[5] = make_candle(5, high="101", low="98", open_="99", close="99")
    swings = [
        make_swing(2, "100", SwingType.HIGH),
        make_swing(4, "95", SwingType.LOW),
    ]
    assert detect_bos(candles, swings) == []


def test_detect_bos_single_close_with_confirm_closes_1() -> None:
    candles = _closes(["98", "99", "100", "99", "98", "101", "99", "99", "99", "99"])
    swings = [make_swing(2, "100", SwingType.HIGH)]
    events = detect_bos(candles, swings, confirm_closes=1)
    assert len(events) == 1
    assert (events[0].break_index, events[0].confirm_index) == (5, 5)
    assert detect_bos(candles, swings) == []  # butuh 2 close secara default


def test_detect_choch_against_prevailing_structure() -> None:
    closes = ["95", "96", "96", "98", "100", "99", "97", "99", "101", "100", "96", "96"]
    candles = _closes(closes)
    swings = [
        make_swing(2, "96", SwingType.LOW),
        make_swing(4, "100", SwingType.HIGH),
        make_swing(6, "97", SwingType.LOW),
        make_swing(8, "101", SwingType.HIGH),
    ]
    bos = detect_bos(candles, swings)
    assert [(b.direction, str(b.level), b.swing_index) for b in bos] == [
        ("bearish", "97", 6)
    ]
    choch = detect_choch(candles, swings)
    assert len(choch) == 1
    assert choch[0].kind == "CHoCH"
    assert choch[0].direction == "bearish"
    assert choch[0].swing_index == 6


def test_detect_choch_with_trend_bos_is_not_choch() -> None:
    # BOS searah struktur (uptrend menembus high terakhir) bukan CHoCH.
    report = validate_scenario(uptrend_bos_crypto())
    assert report.verdict == "PASS"
    scenario = uptrend_bos_crypto()
    analysis = _analyze_scenario(scenario)[0]
    choch = detect_choch(list(scenario.candles), list(analysis.swings))
    assert choch == []


# ---------------------------------------------------------------------------
# Kasus audit: lifecycle OB, outside bar, first-touch, tanpa base
# ---------------------------------------------------------------------------


def test_ob_birth_before_confirmation() -> None:
    scenario = ob_lifecycle_tap()
    analysis, _, _ = _analyze_scenario(scenario)
    assert analysis.order_blocks
    for ob in analysis.order_blocks:
        assert ob.birth_time is not None
        assert ob.confirmation_time is not None
        assert ob.birth_time < ob.confirmation_time


def test_ob_tap_after_confirmation_is_tapped() -> None:
    scenario = ob_lifecycle_tap()
    analysis, _, _ = _analyze_scenario(scenario)
    assert [ob.status for ob in analysis.order_blocks] == ["tapped"]


def test_ob_pre_confirmation_touch_stays_unmitigated() -> None:
    scenario = ob_lifecycle_pre_confirmation()
    analysis, _, _ = _analyze_scenario(scenario)
    assert [ob.status for ob in analysis.order_blocks] == ["unmitigated"]


def test_outside_bar_excluded_from_swings() -> None:
    scenario = outside_bar()
    analysis, _, _ = _analyze_scenario(scenario)
    assert 12 not in {s.index for s in analysis.swings}


def test_ambiguous_touch_direct() -> None:
    scenario = ambiguous_touch_fx()
    plan = build_trade_plan(**scenario.expected["plan"])
    result = compute_excursion(
        plan,
        list(scenario.candles),
        order_status=scenario.expected["order_status"],
    )
    assert result.ambiguous_same_candle is True
    assert list(result.first_touch_sequence) == ["ambiguous_same_candle"]
    assert result.sl_touched is True
    assert result.tp1_touched is True


def test_fvg_without_counter_candle_has_no_ob() -> None:
    scenario = ob_no_base()
    analysis, _, _ = _analyze_scenario(scenario)
    assert analysis.fvgs, "scenario harus punya FVG"
    assert list(analysis.order_blocks) == []


def test_range_equal_levels_form_from_range_swings() -> None:
    """EQH/EQL terbentuk dari range swings (ADR-0010).

    Menggantikan test lama yang mengunci perilaku kosong: tiga sentuhan
    identik 2660/2640 kini membentuk klaster (count 3) karena klaster
    dibaca dari range swings — skeleton utama tetap hanya menyimpan
    sentuhan pertama tiap sisi (merge 0.5xATR).
    """

    scenario = range_metal()
    analysis, _, _ = _analyze_scenario(scenario)
    assert [(str(e.price), e.count) for e in analysis.equal_highs] == [
        ("2660", 3)
    ]
    assert [(str(e.price), e.count) for e in analysis.equal_lows] == [
        ("2640", 3)
    ]
    assert analysis.structure_class.value == "Equal Highs/Lows"
    assert analysis.range_box is not None
    assert analysis.range_box.high_touches >= 2
    assert analysis.range_box.low_touches >= 2


def test_double_top_forms_eqh_without_eql() -> None:
    """Double top: EQH terbentuk, EQL tidak (ADR-0010).

    Dua puncak 60300 yang persis sama digabung skeleton utama menjadi satu
    swing, tetapi range swings mempertahankan keduanya -> klaster EQH
    count 2. Low naik (60150 -> 60200) sehingga tidak ada klaster EQL dan
    kelas struktur bukan Equal Highs/Lows.
    """

    assert validate_scenario(double_top_crypto()).verdict == "PASS"
    analysis, _, _ = _analyze_scenario(double_top_crypto())
    assert [(str(e.price), e.count) for e in analysis.equal_highs] == [
        ("60300", 2)
    ]
    assert list(analysis.equal_lows) == []
    assert analysis.structure_class.value == "Ranging/Mixed"
    # Skeleton utama benar-benar kehilangan puncak keduanya.
    assert [(s.index, str(s.price)) for s in analysis.swings] == [
        (8, "60300"),
        (11, "60150"),
    ]


def test_sweep_wick_vs_broken() -> None:
    wick = validate_scenario(sweep_wick())
    broken = validate_scenario(sweep_broken())
    assert wick.verdict == "PASS"
    assert broken.verdict == "PASS"
    # Wick saja tidak menghasilkan BOS; dua close di luar menghasilkan BOS.
    assert wick.checks and broken.checks


def test_fvg_fill_vs_ce_touch() -> None:
    """Fill penuh vs sentuhan CE saja: keduanya lolos, flag filled berbeda."""

    assert validate_scenario(fvg_filled()).verdict == "PASS"
    assert validate_scenario(fvg_ce_touch()).verdict == "PASS"
    filled_analysis, _, _ = _analyze_scenario(fvg_filled())
    touch_analysis, _, _ = _analyze_scenario(fvg_ce_touch())
    assert [f.filled for f in filled_analysis.fvgs] == [True]
    assert [f.filled for f in touch_analysis.fvgs] == [False]


# ---------------------------------------------------------------------------
# Invariansi skala: bentuk uptrend yang sama pada tiga skala harga
# ---------------------------------------------------------------------------


def _scaled(scenario, factor: Decimal):
    candles = [
        dataclasses.replace(
            c,
            open=c.open * factor,
            high=c.high * factor,
            low=c.low * factor,
            close=c.close * factor,
        )
        for c in scenario.candles
    ]
    return dataclasses.replace(scenario, candles=tuple(candles))


def test_uptrend_shape_is_scale_invariant() -> None:
    base = uptrend_bos_crypto()
    base_analysis, _, _ = _analyze_scenario(base)
    base_bos = [
        (b.direction, b.level, b.swing_index)
        for b in detect_bos(list(base.candles), list(base_analysis.swings))
    ]
    for factor in (Decimal("0.001"), Decimal("0.05")):
        scaled = _scaled(base, factor)
        analysis, _, _ = _analyze_scenario(scaled)
        assert analysis.structure_class.value == "Bullish"
        bos = [
            (b.direction, b.level, b.swing_index)
            for b in detect_bos(list(scaled.candles), list(analysis.swings))
        ]
        expected_scaled = [
            (direction, level * factor, index) for direction, level, index in base_bos
        ]
        assert bos == expected_scaled, f"scale {factor}: {bos} != {expected_scaled}"


def test_choch_scenario_reports_both_bos() -> None:
    report = validate_scenario(downtrend_choch_fx())
    assert report.verdict == "PASS"
