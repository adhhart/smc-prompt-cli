"""Backtesting & evaluasi performa offline (Tahap D).

Harness ini mengevaluasi SATU strategi mekanis — **OB-retest** — di atas
mesin SMC yang sama dengan prompt generator (:func:`analyze`,
:func:`build_trade_plan`, :func:`compute_excursion`):

* Sinyal: sebuah Order Block yang belum termitigasi baru saja diketuk
  (status berubah ``unmitigated`` -> ``tapped`` pada bar berjalan).
  Entry di open bar berikutnya, searah OB (bullish -> long, bearish ->
  short). Satu posisi terbuka dalam satu waktu.
* Stop loss = batas jauh OB (``lower`` untuk long, ``upper`` untuk short);
  TP1 = entry +/- 1R (R = jarak entry ke SL). Keluar di TP1 (+1R), SL
  (-1R), atau close terakhir bila tidak ada yang tersentuh. Sinyal
  dilewati bila risk < 0.25 x ATR(14) — stop yang lebih kecil dari itu
  adalah noise dan membuat biaya (dalam R) meledak secara artifisial.
* Candle yang menyentuh SL dan TP1 sekaligus diselesaikan secara
  konservatif sebagai -1R dan dihitung terpisah (``n_ambiguous``) — lihat
  audit §2 P2 tentang ambiguitas first-touch.

Data: fixture sintetis 5-menit di ``tests/fixtures/backtest/`` (generator
deterministik, seed 20261201). Preset memilih interval entry dari
``TIMEFRAME_PRESETS`` (sniper/scalp 5m, intraday/balanced 15m, swing 1h)
dan deret di-resample secara mekanis ke interval tersebut — jadi metrik
per preset benar-benar berbeda, bukan label yang sama untuk angka yang
sama. Tidak ada parameter yang dioptimasi di sini; ``--walk-forward``
adalah evaluasi out-of-sample tersegmentasi (tiap segmen dievaluasi
mandiri), bukan optimasi train/test.

Biaya dimodelkan dalam satuan R (lihat :class:`CostModel`): spread +
komisi + slippage saat entry/exit, funding 8-jam untuk crypto futures,
swap harian untuk FX/logam. Semua biaya adalah ASUMSI yang dinyatakan
eksplisit — ubah lewat flag CLI.

Jalankan::

    python -m smc_prompt.backtest --fixture crypto --preset balanced
    python -m smc_prompt.backtest --fixture fx --preset swing --walk-forward 3
    python -m smc_prompt.backtest --all --walk-forward 3

Hasilnya adalah metrik APA ADANYA pada data sintetis — BUKAN bukti
profitabilitas. Lihat ``docs/backtest/REPORT_2026-12-01.md``.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from . import config as cfg
from .errors import InsufficientDataError
from .models import Candle
from .structure_analyzer import analyze, compute_atr
from .trade_plan import build_trade_plan, compute_excursion

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "backtest"

#: Interval entry (LTF) per preset, dalam menit — dari TIMEFRAME_PRESETS.
PRESET_ENTRY_MINUTES: dict[str, int] = {
    "intraday": 15,
    "sniper": 5,
    "balanced": 15,
    "swing": 60,
    "scalp": 5,
}

#: Simbol fixture per kelas market (harus konsisten dengan generator).
FIXTURE_SYMBOLS: dict[str, str] = {
    "crypto": "BTCUSDT",
    "fx": "EURUSD",
    "metal": "XAUUSD",
}

DEFAULT_LOOKBACK = 150
DEFAULT_MAX_HOLD_BARS = 48
MIN_BARS = 25
#: Sinyal dilewati bila risk (entry ke SL) lebih kecil dari ini x ATR(14).
#: Stop yang lebih kecil dari seperempat ATR adalah noise: tanpa filter
#: ini segelintir trade dengan risk ~$0 menghasilkan biaya ratusan R dan
#: mendominasi total — artefak aritmetika, bukan sinyal pasar.
MIN_RISK_ATR_MULT = Decimal("0.25")


# ---------------------------------------------------------------------------
# Model biaya
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CostModel:
    """Biaya trading dalam basis poin (bps) notional.

    Semua nilai adalah asumsi eksplisit yang bisa diubah lewat CLI:
    spread dibayar sekali (entry), komisi + slippage dibayar dua kali
    (entry dan exit), funding per periode 8 jam (crypto futures),
    swap per hari (FX/logam).
    """

    spread_bps: Decimal = Decimal("2")
    commission_bps: Decimal = Decimal("2")
    slippage_bps: Decimal = Decimal("1")
    funding_rate_8h_bps: Decimal = Decimal("1")
    swap_per_day_bps: Decimal = Decimal("0.5")

    def entry_exit_bps(self) -> Decimal:
        """Total biaya entry+exit dalam bps notional."""

        return self.spread_bps + 2 * self.commission_bps + 2 * self.slippage_bps


def default_costs(market_class: str) -> CostModel:
    """Asumsi biaya default per kelas market (dinyatakan eksplisit)."""

    if market_class == "crypto":
        return CostModel(
            spread_bps=Decimal("2"),
            commission_bps=Decimal("4"),
            slippage_bps=Decimal("2"),
            funding_rate_8h_bps=Decimal("1"),
            swap_per_day_bps=Decimal("0"),
        )
    if market_class == "fx":
        return CostModel(
            spread_bps=Decimal("1.5"),
            commission_bps=Decimal("0"),
            slippage_bps=Decimal("0.5"),
            funding_rate_8h_bps=Decimal("0"),
            swap_per_day_bps=Decimal("0.5"),
        )
    # metal
    return CostModel(
        spread_bps=Decimal("3"),
        commission_bps=Decimal("0"),
        slippage_bps=Decimal("1"),
        funding_rate_8h_bps=Decimal("0"),
        swap_per_day_bps=Decimal("1"),
    )


# ---------------------------------------------------------------------------
# Data: load + resample
# ---------------------------------------------------------------------------


def load_fixture(path: str | Path) -> list[Candle]:
    """Muat fixture CSV (open_time,open,high,low,close,volume)."""

    candles: list[Candle] = []
    with Path(path).open(newline="") as fh:
        for row in csv.DictReader(fh):
            open_time = datetime.fromisoformat(row["open_time"])
            candles.append(
                Candle(
                    open_time=open_time,
                    open=Decimal(row["open"]),
                    high=Decimal(row["high"]),
                    low=Decimal(row["low"]),
                    close=Decimal(row["close"]),
                    volume=Decimal(row["volume"]),
                    close_time=open_time + timedelta(minutes=5),
                    is_closed=True,
                )
            )
    return candles


def resample(candles: Sequence[Candle], minutes: int) -> list[Candle]:
    """Agregasi mekanis candle 5m ke kelipatan ``minutes`` (OHLC eksak).

    ``minutes`` harus kelipatan 5. Bar yang tidak lengkap di akhir deret
    tetap dipertahankan (agregat parsial).
    """

    if minutes <= 0 or minutes % 5 != 0:
        raise ValueError("resample minutes harus kelipatan 5 yang positif")
    if minutes == 5:
        return list(candles)
    per_bar = minutes // 5
    out: list[Candle] = []
    for start in range(0, len(candles), per_bar):
        group = candles[start : start + per_bar]
        out.append(
            Candle(
                open_time=group[0].open_time,
                open=group[0].open,
                high=max(c.high for c in group),
                low=min(c.low for c in group),
                close=group[-1].close,
                volume=sum((c.volume for c in group), Decimal(0)),
                close_time=group[-1].close_time,
                is_closed=True,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Hasil
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BacktestTrade:
    """Satu trade OB-retest yang selesai (atau masih terbuka di akhir)."""

    entry_time: datetime
    exit_time: datetime
    direction: str  # "long" | "short"
    entry: Decimal
    sl: Decimal
    tp1: Decimal
    exit_price: Decimal
    gross_r: Decimal
    cost_r: Decimal
    funding_r: Decimal
    net_r: Decimal
    holding_bars: int
    outcome: str  # "tp1" | "tp2" | "sl" | "timeout" | "ambiguous"
    ambiguous: bool = False


@dataclass
class BacktestResult:
    """Hasil satu run backtest (satu fixture x satu preset)."""

    fixture: str
    preset: str
    interval_minutes: int
    bars: int
    trades: list[BacktestTrade] = field(default_factory=list)
    costs: CostModel = field(default_factory=CostModel)
    #: Sinyal OB-retest yang dilewati filter risk minimum.
    skipped_signals: int = 0

    # --- metrik --------------------------------------------------------
    @property
    def n_trades(self) -> int:
        return len(self.trades)

    @property
    def wins(self) -> int:
        return sum(1 for t in self.trades if t.net_r > 0)

    @property
    def win_rate(self) -> float | None:
        if not self.trades:
            return None
        return self.wins / len(self.trades)

    @property
    def gross_win_r(self) -> Decimal:
        return sum((t.net_r for t in self.trades if t.net_r > 0), Decimal(0))

    @property
    def gross_loss_r(self) -> Decimal:
        return sum((-t.net_r for t in self.trades if t.net_r < 0), Decimal(0))

    @property
    def profit_factor(self) -> float | None:
        if not self.trades:
            return None
        if self.gross_loss_r == 0:
            return float("inf") if self.gross_win_r > 0 else None
        return float(self.gross_win_r / self.gross_loss_r)

    @property
    def total_net_r(self) -> Decimal:
        return sum((t.net_r for t in self.trades), Decimal(0))

    @property
    def expectancy_r(self) -> float | None:
        if not self.trades:
            return None
        return float(self.total_net_r) / len(self.trades)

    @property
    def expectancy_ci95(self) -> tuple[float, float] | None:
        """Interval kepercayaan 95% untuk expectancy (normal approx).

        Tidak bermakna bila n kecil — dilaporkan apa adanya bersama n.
        """

        if len(self.trades) < 2:
            return None
        values = [float(t.net_r) for t in self.trades]
        mean = statistics.fmean(values)
        stderr = statistics.stdev(values) / math.sqrt(len(values))
        half = 1.96 * stderr
        return (mean - half, mean + half)

    @property
    def max_drawdown_r(self) -> Decimal:
        peak = Decimal(0)
        worst = Decimal(0)
        equity = Decimal(0)
        for trade in self.trades:
            equity += trade.net_r
            if equity > peak:
                peak = equity
            drawdown = peak - equity
            if drawdown > worst:
                worst = drawdown
        return worst

    @property
    def total_cost_r(self) -> Decimal:
        return sum((t.cost_r + t.funding_r for t in self.trades), Decimal(0))

    @property
    def avg_holding_bars(self) -> float | None:
        if not self.trades:
            return None
        return sum(t.holding_bars for t in self.trades) / len(self.trades)

    @property
    def n_ambiguous(self) -> int:
        return sum(1 for t in self.trades if t.ambiguous)

    def render(self) -> str:
        """Ringkasan teks satu run."""

        def fmt(value: float | None, digits: int = 3) -> str:
            return f"{value:.{digits}f}" if value is not None else "n/a"

        ci = self.expectancy_ci95
        ci_text = f"[{ci[0]:+.3f}, {ci[1]:+.3f}]" if ci else "n/a"
        pf = self.profit_factor
        pf_text = "inf" if pf == float("inf") else (f"{pf:.3f}" if pf is not None else "n/a")
        lines = [
            f"Backtest {self.fixture} / {self.preset} "
            f"({self.interval_minutes}m, {self.bars} bars)",
            f"  trades        : {self.n_trades} "
            f"(ambiguous: {self.n_ambiguous}, timeout: "
            f"{sum(1 for t in self.trades if t.outcome == 'timeout')}, "
            f"skipped signals: {self.skipped_signals})",
            f"  win rate      : {fmt(self.win_rate)}",
            f"  profit factor : {pf_text}",
            f"  expectancy    : {fmt(self.expectancy_r)} R/trade (95% CI {ci_text})",
            f"  total net     : {self.total_net_r:+.3f} R",
            f"  max drawdown  : {self.max_drawdown_r:.3f} R",
            f"  total costs   : {self.total_cost_r:.3f} R",
            f"  avg holding   : {fmt(self.avg_holding_bars, 1)} bars",
        ]
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Strategi OB-retest
# ---------------------------------------------------------------------------


def _first_touch_index(
    candles: Sequence[Candle],
    *,
    direction: str,
    sl: Decimal,
    tp1: Decimal,
) -> tuple[int | None, str | None]:
    """Index pertama (relatif) candle yang menyentuh SL atau TP1.

    Mengembalikan (index, "sl" | "tp1" | "ambiguous" | None). Satu candle
    yang menyentuh keduanya sekaligus -> "ambiguous".
    """

    for index, candle in enumerate(candles):
        if direction == "long":
            sl_hit = candle.low <= sl
            tp_hit = candle.high >= tp1
        else:
            sl_hit = candle.high >= sl
            tp_hit = candle.low <= tp1
        if sl_hit and tp_hit:
            return index, "ambiguous"
        if sl_hit:
            return index, "sl"
        if tp_hit:
            return index, "tp1"
    return None, None


def run_backtest(
    candles: Sequence[Candle],
    *,
    fixture: str,
    preset: str,
    market_class: str,
    costs: CostModel | None = None,
    lookback: int = DEFAULT_LOOKBACK,
    max_hold_bars: int = DEFAULT_MAX_HOLD_BARS,
) -> BacktestResult:
    """Jalankan strategi OB-retest pada satu deret (sudah di-resample).

    ``candles`` adalah deret pada interval entry preset. Analisis
    memakai jendela geser ``lookback`` bar terakhir (OB yang lebih tua
    dari itu dianggap basi dan tidak diperdagangkan).
    """

    interval = PRESET_ENTRY_MINUTES[preset]
    timeframe_label = cfg.TIMEFRAME_PRESETS[preset][2]  # LTF/entry, mis. "15m"
    costs = costs or default_costs(market_class)
    symbol = FIXTURE_SYMBOLS[market_class]
    config = cfg.build_config(symbol, preset=preset)
    result = BacktestResult(
        fixture=fixture,
        preset=preset,
        interval_minutes=interval,
        bars=len(candles),
        costs=costs,
    )
    series = list(candles)
    # Status OB terakhir per (direction, lower, upper) — untuk mendeteksi
    # transisi unmitigated -> tapped.
    prev_status: dict[tuple[str, str, str], str] = {}
    index = MIN_BARS
    while index < len(series):
        window = series[max(0, index - lookback + 1) : index + 1]
        try:
            analysis, _, _ = analyze(
                window,
                timeframe=timeframe_label,
                requested=len(window),
                current_price=window[-1].close,
                config=config,
            )
        except InsufficientDataError:
            # Jendela tanpa swing -> tidak ada OB -> tidak ada sinyal.
            # Reset status agar OB yang muncul lagi tidak dianggap "baru diketuk".
            prev_status = {}
            index += 1
            continue
        current_status: dict[tuple[str, str, str], str] = {}
        signal: tuple[str, Decimal, Decimal] | None = None
        for ob in analysis.order_blocks:
            key = (ob.direction.value, str(ob.lower), str(ob.upper))
            current_status[key] = ob.status
            if (
                ob.status == "tapped"
                and prev_status.get(key) == "unmitigated"
                and signal is None
            ):
                signal = (ob.direction.value, ob.lower, ob.upper)
        prev_status = current_status
        if signal is None or index + 1 >= len(series):
            index += 1
            continue
        direction, lower, upper = signal
        entry_index = index + 1
        entry = series[entry_index].open
        if direction == "BULLISH":
            trade_direction = "long"
            sl = lower
            risk = entry - sl
        else:
            trade_direction = "short"
            sl = upper
            risk = sl - entry
        if risk <= 0:
            index += 1
            continue
        # Filter risk minimum: stop yang lebih kecil dari 0.25xATR(14)
        # adalah noise dan membuat biaya (dalam R) meledak secara artifisial.
        atr = compute_atr(window)
        if risk < MIN_RISK_ATR_MULT * atr:
            result.skipped_signals += 1
            index += 1
            continue
        tp1 = entry + risk if trade_direction == "long" else entry - risk
        plan = build_trade_plan(
            direction=trade_direction,
            entry1=entry,
            sl=sl,
            tp1=tp1,
        )
        future = series[entry_index : entry_index + max_hold_bars]
        excursion = compute_excursion(plan, future, order_status="filled")
        # Hasil trade dari urutan sentuh engine (bukan tebakan sendiri):
        # "sl" -> -1R, "tp1" -> +1R, "tp2" -> +2R, "ambiguous_same_candle"
        # -> -1R konservatif + flag, () -> timeout di close terakhir.
        sequence = list(excursion.first_touch_sequence)
        first = sequence[0] if sequence else None
        if first == "tp1":
            gross_r = Decimal("1")
            outcome = "tp1"
            outcome_level: str | None = "tp1"
        elif first == "tp2":
            gross_r = Decimal("2")
            outcome = "tp2"
            outcome_level = "tp2"
        elif first == "sl":
            gross_r = Decimal("-1")
            outcome = "sl"
            outcome_level = "sl"
        elif first == "ambiguous_same_candle":
            gross_r = Decimal("-1")
            outcome = "ambiguous"
            outcome_level = "ambiguous"
        else:
            gross_r = None  # timeout, dihitung dari close terakhir
            outcome = "timeout"
            outcome_level = None
        if outcome_level is not None:
            touch_index, _ = _first_touch_index(
                future, direction=trade_direction, sl=sl, tp1=tp1
            )
            exit_index = entry_index + (touch_index or 0)
        else:
            # Timeout: keluar di close candle terakhir yang tersedia.
            exit_index = entry_index + len(future) - 1
            exit_price = series[exit_index].close
            gross_r = (
                (exit_price - entry) / risk
                if trade_direction == "long"
                else (entry - exit_price) / risk
            )
        exit_price = series[exit_index].close
        holding_bars = exit_index - entry_index + 1
        # --- biaya dalam R ----------------------------------------------
        entry_cost_r = (costs.entry_exit_bps() / Decimal(10000) * entry) / risk
        holding_hours = Decimal(holding_bars * interval) / Decimal(60)
        if market_class == "crypto":
            funding_r = (
                costs.funding_rate_8h_bps
                / Decimal(10000)
                * entry
                * (holding_hours / Decimal(8))
                / risk
            )
        else:
            funding_r = (
                costs.swap_per_day_bps
                / Decimal(10000)
                * entry
                * (holding_hours / Decimal(24))
                / risk
            )
        net_r = gross_r - entry_cost_r - funding_r
        result.trades.append(
            BacktestTrade(
                entry_time=series[entry_index].open_time,
                exit_time=series[exit_index].open_time,
                direction=trade_direction,
                entry=entry,
                sl=sl,
                tp1=tp1,
                exit_price=exit_price,
                gross_r=gross_r,
                cost_r=entry_cost_r,
                funding_r=funding_r,
                net_r=net_r,
                holding_bars=holding_bars,
                outcome=outcome,
                ambiguous=(outcome == "ambiguous"),
            )
        )
        # Lanjutkan dari bar setelah exit (tanpa posisi tumpang tindih).
        index = exit_index + 1
    return result


def walk_forward(
    candles: Sequence[Candle],
    *,
    fixture: str,
    preset: str,
    market_class: str,
    folds: int = 3,
    costs: CostModel | None = None,
    lookback: int = DEFAULT_LOOKBACK,
    max_hold_bars: int = DEFAULT_MAX_HOLD_BARS,
) -> list[BacktestResult]:
    """Evaluasi out-of-sample tersegmentasi: deret dibagi ``folds`` segmen
    berurutan; tiap segmen dievaluasi mandiri (tanpa melihat segmen lain).

    Tidak ada parameter yang dioptimasi di strategi ini, jadi ini BUKAN
    optimasi train/test — ini memeriksa konsistensi metrik antar segmen
    waktu (apakah hasil hanya kebetulan satu periode).
    """

    if folds < 2:
        raise ValueError("walk-forward butuh folds >= 2")
    series = list(candles)
    size = len(series) // folds
    results: list[BacktestResult] = []
    for fold in range(folds):
        start = fold * size
        end = len(series) if fold == folds - 1 else (fold + 1) * size
        segment = series[start:end]
        if len(segment) < MIN_BARS + 2:
            continue
        result = run_backtest(
            segment,
            fixture=f"{fixture}#wf{fold + 1}",
            preset=preset,
            market_class=market_class,
            costs=costs,
            lookback=lookback,
            max_hold_bars=max_hold_bars,
        )
        results.append(result)
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="smc_prompt.backtest",
        description="Backtest offline strategi OB-retest pada fixture sintetis.",
    )
    parser.add_argument(
        "--fixture",
        choices=list(FIXTURE_SYMBOLS),
        default="crypto",
        help="kelas market fixture (default: crypto)",
    )
    parser.add_argument(
        "--preset",
        choices=list(PRESET_ENTRY_MINUTES),
        default="balanced",
        help="preset gaya trading (default: balanced)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="jalankan semua fixture x preset",
    )
    parser.add_argument(
        "--walk-forward",
        type=int,
        default=0,
        help="jumlah segmen OOS (0 = satu run penuh)",
    )
    parser.add_argument(
        "--spread-bps", type=Decimal, default=None, help="override spread (bps)"
    )
    parser.add_argument(
        "--commission-bps", type=Decimal, default=None, help="override komisi (bps)"
    )
    parser.add_argument(
        "--slippage-bps", type=Decimal, default=None, help="override slippage (bps)"
    )
    parser.add_argument(
        "--funding-8h-bps",
        type=Decimal,
        default=None,
        help="override funding per 8 jam (bps, crypto)",
    )
    parser.add_argument(
        "--swap-per-day-bps",
        type=Decimal,
        default=None,
        help="override swap per hari (bps, fx/metal)",
    )
    parser.add_argument(
        "--lookback",
        type=int,
        default=DEFAULT_LOOKBACK,
        help=f"jendela analisis geser (default: {DEFAULT_LOOKBACK})",
    )
    parser.add_argument(
        "--max-hold-bars",
        type=int,
        default=DEFAULT_MAX_HOLD_BARS,
        help=f"maksimum bar menahan posisi (default: {DEFAULT_MAX_HOLD_BARS})",
    )
    parser.add_argument(
        "--fixtures-dir",
        type=Path,
        default=FIXTURES_DIR,
        help="direktori fixture CSV",
    )
    return parser.parse_args(argv)


def _costs_from_args(args: argparse.Namespace, market_class: str) -> CostModel:
    base = default_costs(market_class)
    return CostModel(
        spread_bps=args.spread_bps if args.spread_bps is not None else base.spread_bps,
        commission_bps=(
            args.commission_bps if args.commission_bps is not None else base.commission_bps
        ),
        slippage_bps=(
            args.slippage_bps if args.slippage_bps is not None else base.slippage_bps
        ),
        funding_rate_8h_bps=(
            args.funding_8h_bps if args.funding_8h_bps is not None else base.funding_rate_8h_bps
        ),
        swap_per_day_bps=(
            args.swap_per_day_bps
            if args.swap_per_day_bps is not None
            else base.swap_per_day_bps
        ),
    )


def _run_one(
    args: argparse.Namespace, market_class: str, preset: str
) -> list[BacktestResult]:
    path = args.fixtures_dir / f"{market_class}.csv"
    raw = load_fixture(path)
    series = resample(raw, PRESET_ENTRY_MINUTES[preset])
    costs = _costs_from_args(args, market_class)
    if args.walk_forward and args.walk_forward >= 2:
        return walk_forward(
            series,
            fixture=market_class,
            preset=preset,
            market_class=market_class,
            folds=args.walk_forward,
            costs=costs,
            lookback=args.lookback,
            max_hold_bars=args.max_hold_bars,
        )
    return [
        run_backtest(
            series,
            fixture=market_class,
            preset=preset,
            market_class=market_class,
            costs=costs,
            lookback=args.lookback,
            max_hold_bars=args.max_hold_bars,
        )
    ]


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point CLI: ``python -m smc_prompt.backtest``."""

    args = _parse_args(argv)
    combos = (
        [(fx, preset) for fx in FIXTURE_SYMBOLS for preset in PRESET_ENTRY_MINUTES]
        if args.all
        else [(args.fixture, args.preset)]
    )
    print(
        "Backtest OB-retest — DATA SINTETIS (seed 20261201), "
        "BUKAN bukti profitabilitas."
    )
    for market_class, preset in combos:
        try:
            results = _run_one(args, market_class, preset)
        except FileNotFoundError as exc:
            print(f"ERROR: fixture tidak ditemukan: {exc}", file=sys.stderr)
            return 2
        for result in results:
            print()
            print(result.render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
