"""SMC Validation Engine (Tahap C).

Memvalidasi kebenaran algoritma SMC terhadap skenario sintetis yang
hasilnya sudah diketahui (bukan sekadar konsistensi dengan test lama).
Engine ini menjawab kesenjangan pengujian audit
(``docs/AUDIT_MULTI_MARKET.md`` §5): BOS, CHoCH, FVG, OB, liquidity sweep,
market regime, dan multi-timeframe alignment diuji dengan deret candle
buatan yang *pasti* menghasilkan (atau tidak menghasilkan) pola tertentu.

Definisi mekanis yang dipakai engine (semuanya hanya dari OHLC + skeleton
swing, tanpa interpretasi):

* **BOS (Break of Structure):** ``confirm_closes`` close berurutan di luar
  swing protektif terakhir (di atas swing high terakhir untuk bullish, di
  bawah swing low terakhir untuk bearish). Satu level swing hanya bisa
  menghasilkan satu event BOS; level yang sudah tertembus dianggap
  terpakai. Wick yang menembus tetapi close kembali ke dalam BUKAN BOS.
* **CHoCH (Change of Character):** BOS yang menembus *melawan* arah
  struktur yang sedang berlaku — yaitu menembus swing low terakhir saat
  struktur bullish (HL terakhir lebih tinggi dari HL sebelumnya), atau
  menembus swing high terakhir saat struktur bearish. BOS searah struktur
  adalah kelanjutan tren, bukan CHoCH.
* **FVG / OB / sweep / regime:** memakai detektor yang sama dengan
  ``structure_analyzer`` — engine membandingkan keluarannya dengan
  ekspektasi skenario, bukan mengimplementasikan ulang deteksinya (kecuali
  BOS/CHoCH yang memang belum ada sebagai detektor eksplisit).

Jalankan semua skenario dari CLI::

    python -m smc_prompt.validation

Keluar 0 bila semua skenario lolos, 1 bila ada yang gagal. Skenario hidup
di :mod:`smc_prompt.validation_scenarios`.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Sequence

from . import config as cfg
from .models import Candle, SwingPoint, SwingType
from .structure_analyzer import analyze, compute_level_status
from .trade_plan import build_trade_plan, compute_excursion
from .validation_scenarios import SCENARIOS, Scenario

# --------------------------------------------------------------------------
# BOS / CHoCH
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StructureBreak:
    """Satu event BOS atau CHoCH yang terdeteksi secara mekanis."""

    kind: str  # "BOS" atau "CHoCH"
    direction: str  # "bullish" atau "bearish"
    level: Decimal
    swing_index: int
    break_index: int
    confirm_index: int


def _confirmed_break(
    candles: Sequence[Candle],
    *,
    start: int,
    end: int,
    level: Decimal,
    direction: str,
    confirm_closes: int,
) -> tuple[int, int] | None:
    """Cari ``confirm_closes`` close berurutan di luar ``level``.

    ``start`` inklusif, ``end`` eksklusif. Mengembalikan
    ``(break_index, confirm_index)`` (index close pertama dan terakhir dari
    rangkaian konfirmasi), atau ``None`` bila tidak ada rangkaian yang
    memenuhi sebelum ``end``.
    """

    run = 0
    for idx in range(start, end):
        close = candles[idx].close
        beyond = close > level if direction == "bullish" else close < level
        if beyond:
            run += 1
            if run >= confirm_closes:
                first = idx - confirm_closes + 1
                return first, idx
        else:
            run = 0
    return None


def detect_bos(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    *,
    confirm_closes: int = 2,
) -> list[StructureBreak]:
    """Deteksi Break of Structure pada skeleton swing yang diberikan.

    Untuk setiap swing, jendela pencarian adalah (index swing, index swing
    berikutnya yang sejenis + 3) — swing baru yang sejenis baru menjadi
    level protektif setelah terkonfirmasi (butuh 2 candle sesudahnya),
    sehingga close pada/­sesudah center candle-nya masih boleh
    mengonfirmasi tembusan level lama. Swing terakhir tiap jenis memakai
    jendela sampai akhir deret. Satu level hanya menghasilkan satu event.
    """

    events: list[StructureBreak] = []
    ordered = sorted(swings, key=lambda s: s.index)
    for pos, swing in enumerate(ordered):
        same_type_later = [
            s.index for s in ordered[pos + 1 :] if s.type is swing.type
        ]
        if same_type_later:
            # Level lama tetap protektif sampai swing baru sejenis
            # terkonfirmasi (center + 2 candle).
            window_end = min(same_type_later[0] + 3, len(candles))
        else:
            window_end = len(candles)
        direction = "bullish" if swing.type is SwingType.HIGH else "bearish"
        found = _confirmed_break(
            candles,
            start=swing.index + 1,
            end=window_end,
            level=swing.price,
            direction=direction,
            confirm_closes=confirm_closes,
        )
        if found is None:
            continue
        break_index, confirm_index = found
        events.append(
            StructureBreak(
                kind="BOS",
                direction=direction,
                level=swing.price,
                swing_index=swing.index,
                break_index=break_index,
                confirm_index=confirm_index,
            )
        )
    events.sort(key=lambda e: (e.break_index, e.swing_index))
    return events


def _prevailing_structure(
    swings: Sequence[SwingPoint], *, up_to_index: int
) -> str:
    """Arah struktur dari swing yang terbentuk sampai ``up_to_index``.

    Mengembalikan ``"bullish"`` bila low terakhir lebih tinggi dari low
    sebelumnya (higher low), ``"bearish"`` bila high terakhir lebih rendah
    dari high sebelumnya (lower high), dan ``"unknown"`` bila tidak cukup
    data atau keduanya bertentangan.
    """

    past = [s for s in swings if s.index <= up_to_index]
    lows = [s for s in past if s.type is SwingType.LOW]
    highs = [s for s in past if s.type is SwingType.HIGH]
    bullish = len(lows) >= 2 and lows[-1].price > lows[-2].price
    bearish = len(highs) >= 2 and highs[-1].price < highs[-2].price
    if bullish and not bearish:
        return "bullish"
    if bearish and not bullish:
        return "bearish"
    return "unknown"


def detect_choch(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    *,
    confirm_closes: int = 2,
) -> list[StructureBreak]:
    """Deteksi Change of Character: BOS yang melawan struktur berlaku.

    Setiap event BOS diperiksa terhadap struktur yang berlaku pada saat
    swing yang ditembusnya terbentuk (diukur dari swing sampai index swing
    tersebut). BOS bearish saat struktur bullish, atau BOS bullish saat
    struktur bearish, adalah CHoCH; BOS searah struktur tetap BOS.
    """

    events: list[StructureBreak] = []
    for event in detect_bos(candles, swings, confirm_closes=confirm_closes):
        structure = _prevailing_structure(swings, up_to_index=event.swing_index)
        if structure == "unknown":
            continue
        if (event.direction == "bearish" and structure == "bullish") or (
            event.direction == "bullish" and structure == "bearish"
        ):
            events.append(
                StructureBreak(
                    kind="CHoCH",
                    direction=event.direction,
                    level=event.level,
                    swing_index=event.swing_index,
                    break_index=event.break_index,
                    confirm_index=event.confirm_index,
                )
            )
    return events


# --------------------------------------------------------------------------
# Validation engine
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ValidationCheck:
    """Satu perbandingan ekspektasi vs aktual dalam sebuah skenario."""

    name: str
    passed: bool
    expected: Any
    actual: Any
    detail: str = ""


@dataclass
class ValidationReport:
    """Hasil validasi satu skenario."""

    scenario: str
    market_class: str
    checks: list[ValidationCheck] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.checks if c.passed)

    @property
    def failed(self) -> int:
        return sum(1 for c in self.checks if not c.passed)

    @property
    def verdict(self) -> str:
        return "PASS" if self.failed == 0 else "FAIL"

    def render(self) -> str:
        lines = [
            f"[{self.verdict}] {self.scenario} "
            f"({self.market_class}; {self.passed}/{len(self.checks)} checks)"
        ]
        for check in self.checks:
            mark = "ok  " if check.passed else "FAIL"
            lines.append(
                f"  {mark} {check.name}: expected={check.expected!r} "
                f"actual={check.actual!r}"
                + (f" — {check.detail}" if check.detail else "")
            )
        return "\n".join(lines)


def _swing_tuple(swing: SwingPoint) -> tuple[int, str, str]:
    return (swing.index, swing.type.value, str(swing.price))


def _analyze_leg(scenario: Scenario):
    """Run the full Layer-A analysis for one scenario (or MTF leg)."""

    config = cfg.build_config(
        scenario.symbol,
        swing_lookback=scenario.swing_lookback,
        **scenario.config_overrides,
    )
    return analyze(
        scenario.candles,
        timeframe=scenario.timeframe,
        requested=len(scenario.candles),
        current_price=scenario.candles[-1].close,
        config=config,
    )


def _validate_multi_scenario(
    scenario: Scenario, report: ValidationReport
) -> ValidationReport:
    """Validate a multi-timeframe scenario: analyze each leg, compare structures."""

    expected = scenario.expected

    def check(name: str, passed: bool, exp: Any, act: Any, detail: str = "") -> None:
        report.checks.append(
            ValidationCheck(
                name=name, passed=passed, expected=exp, actual=act, detail=detail
            )
        )

    structures: dict[str, str] = {}
    for leg in ("htf", "ltf"):
        leg_scenario = scenario.multi[leg]  # type: ignore[index]
        try:
            analysis, _, _ = _analyze_leg(leg_scenario)
        except Exception as exc:  # noqa: BLE001 - kegagalan analisis = check gagal
            check(
                f"{leg}_runs",
                False,
                "no exception",
                f"{type(exc).__name__}: {exc}",
            )
            return report
        structures[leg] = analysis.structure_class.value
        check(f"{leg}_runs", True, "no exception", "ok")

    for leg in ("htf", "ltf"):
        key = f"{leg}_structure"
        if key in expected:
            check(
                key,
                structures[leg] == expected[key],
                expected[key],
                structures[leg],
            )
    if "aligned" in expected:
        aligned = structures["htf"] == structures["ltf"]
        check("aligned", aligned == expected["aligned"], expected["aligned"], aligned)
    return report


def validate_scenario(scenario: Scenario) -> ValidationReport:
    """Jalankan satu skenario dan bandingkan dengan ekspektasinya."""

    report = ValidationReport(
        scenario=scenario.name, market_class=scenario.market_class
    )
    checks = report.checks

    def check(name: str, passed: bool, expected: Any, actual: Any, detail: str = "") -> None:
        checks.append(
            ValidationCheck(
                name=name, passed=passed, expected=expected, actual=actual, detail=detail
            )
        )

    if scenario.multi is not None:
        return _validate_multi_scenario(scenario, report)

    candles = scenario.candles
    config = cfg.build_config(
        scenario.symbol,
        swing_lookback=scenario.swing_lookback,
        **scenario.config_overrides,
    )
    expected = scenario.expected

    # --- Analisis Layer-A penuh -------------------------------------------
    try:
        analysis, _, _ = analyze(
            candles,
            timeframe=scenario.timeframe,
            requested=len(candles),
            current_price=candles[-1].close,
            config=config,
        )
    except Exception as exc:  # noqa: BLE001 - kegagalan analisis = check gagal
        check("analysis_runs", False, "no exception", f"{type(exc).__name__}: {exc}")
        return report
    check("analysis_runs", True, "no exception", "ok")

    swings = list(analysis.swings)

    if "swings" in expected:
        actual_swings = [_swing_tuple(s) for s in swings]
        check(
            "swings",
            actual_swings == expected["swings"],
            expected["swings"],
            actual_swings,
        )
    if "swing_indices" in expected:
        actual_idx = [s.index for s in swings]
        check(
            "swing_indices",
            actual_idx == expected["swing_indices"],
            expected["swing_indices"],
            actual_idx,
        )
    if "no_swing_at" in expected:
        actual_idx = {s.index for s in swings}
        missing = [i for i in expected["no_swing_at"] if i not in actual_idx]
        check(
            "no_swing_at",
            len(missing) == len(expected["no_swing_at"]),
            f"no swing at {expected['no_swing_at']}",
            f"swings at {sorted(actual_idx)}",
        )
    if "structure" in expected:
        check(
            "structure",
            analysis.structure_class.value == expected["structure"],
            expected["structure"],
            analysis.structure_class.value,
        )
    if "regime" in expected:
        check(
            "regime",
            analysis.market_regime.value == expected["regime"],
            expected["regime"],
            analysis.market_regime.value,
        )
    if "range_box" in expected:
        spec = expected["range_box"]
        box = analysis.range_box
        if box is None:
            check("range_box", False, "range box present", None)
        else:
            ok = (
                box.high_touches >= spec.get("high_touches_min", 0)
                and box.low_touches >= spec.get("low_touches_min", 0)
            )
            check(
                "range_box",
                ok,
                spec,
                f"high={box.high} ({box.high_touches} touches), "
                f"low={box.low} ({box.low_touches} touches)",
            )
    if "fvgs" in expected:
        actual_fvgs = [
            (f.direction.value, str(f.lower), str(f.upper), f.filled)
            for f in analysis.fvgs
        ]
        check("fvgs", actual_fvgs == expected["fvgs"], expected["fvgs"], actual_fvgs)
    if "obs" in expected:
        actual_obs = [
            (
                ob.direction.value,
                str(ob.lower),
                str(ob.upper),
                ob.status,
                ob.index,
                (
                    candles.index(next(c for c in candles if c.close_time == ob.confirmation_time))
                    if ob.confirmation_time is not None
                    else None
                ),
            )
            for ob in analysis.order_blocks
        ]
        check("obs", actual_obs == expected["obs"], expected["obs"], actual_obs)
    if "ob_birth_before_confirmation" in expected:
        ok = all(
            ob.birth_time < (ob.confirmation_time or ob.birth_time)
            for ob in analysis.order_blocks
        )
        check(
            "ob_birth_before_confirmation",
            ok,
            "birth_time < confirmation_time for every OB",
            [(str(ob.birth_time), str(ob.confirmation_time)) for ob in analysis.order_blocks],
        )
    if "equal_highs" in expected:
        actual_eqh = [str(e.price) for e in analysis.equal_highs]
        check("equal_highs", actual_eqh == expected["equal_highs"], expected["equal_highs"], actual_eqh)
    if "equal_lows" in expected:
        actual_eql = [str(e.price) for e in analysis.equal_lows]
        check("equal_lows", actual_eql == expected["equal_lows"], expected["equal_lows"], actual_eql)

    # --- BOS / CHoCH -------------------------------------------------------
    if "bos" in expected or "choch" in expected:
        bos = detect_bos(candles, swings)
        choch = detect_choch(candles, swings)
        if "bos" in expected:
            actual_bos = [
                (b.direction, str(b.level), b.swing_index) for b in bos
            ]
            check("bos", actual_bos == expected["bos"], expected["bos"], actual_bos)
        if "choch" in expected:
            actual_choch = [
                (c.direction, str(c.level), c.swing_index) for c in choch
            ]
            check("choch", actual_choch == expected["choch"], expected["choch"], actual_choch)

    # --- Level status (sweep vs broken) ------------------------------------
    if "level_status" in expected:
        # expected: {"index": (price, type, expected_status)}
        for index, (price, swing_type, wanted) in expected["level_status"].items():
            target = next(
                (s for s in swings if s.index == index and s.type.value == swing_type),
                None,
            )
            if target is None:
                check(f"level_status[{index}]", False, wanted, "no such swing")
                continue
            status = compute_level_status(candles, target, target.type)
            check(
                f"level_status[{index}]",
                status == wanted,
                wanted,
                status,
            )

    # --- Ekskursi / first-touch -------------------------------------------
    if "excursion" in expected and "plan" in scenario.expected:
        plan_spec = scenario.expected["plan"]
        plan = build_trade_plan(**plan_spec)
        result = compute_excursion(
            plan,
            candles,
            order_status=scenario.expected.get("order_status", "filled"),
        )
        for key, wanted in expected["excursion"].items():
            actual = getattr(result, key)
            if isinstance(actual, tuple):
                actual = list(actual)
            check(
                f"excursion.{key}",
                actual == wanted,
                wanted,
                actual,
            )

    return report


def run_all_scenarios(
    scenarios: Sequence[Scenario] = SCENARIOS,
) -> list[ValidationReport]:
    """Jalankan seluruh skenario validasi, kembalikan laporan per skenario."""

    return [validate_scenario(scenario) for scenario in scenarios]


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point CLI: ``python -m smc_prompt.validation``."""

    reports = run_all_scenarios()
    total_pass = sum(r.passed for r in reports)
    total_checks = sum(len(r.checks) for r in reports)
    failed_reports = [r for r in reports if r.failed]
    for report in reports:
        print(report.render())
    print(
        f"\n{len(reports) - len(failed_reports)}/{len(reports)} scenarios PASS; "
        f"{total_pass}/{total_checks} checks passed."
    )
    if failed_reports:
        print(
            "FAILED scenarios: " + ", ".join(r.scenario for r in failed_reports)
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
