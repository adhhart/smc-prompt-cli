"""Generator fixture sintetis deterministik untuk backtest (Tahap D).

Menulis ``tests/fixtures/backtest/<market>.csv`` — deret candle 5 menit
selama 10 hari (2.880 bar) per kelas market, dari satu seed tetap
(``20261201``). Data ini SINTETIS: random walk dengan segmen drift
(trend naik / trend turun / range) plus impuls displacement berkala yang
menghasilkan FVG/OB secara alami. BUKAN data historis riil dan BUKAN
bukti profitabilitas apa pun.

Jalankan dari root repo::

    python tests/fixtures/backtest/generate_fixtures.py

Regenerasi dengan seed yang sama menghasilkan byte-identical CSV
(kecuali header komentar yang memuat seed).
"""

from __future__ import annotations

import csv
import random
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

SEED = 20261201
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
BARS = 2880  # 10 hari x 288 bar 5-menit
STEP = timedelta(minutes=5)

#: (market_class, symbol, harga awal, sigma per bar 5m, drift per segmen)
MARKETS = {
    "crypto": ("BTCUSDT", Decimal("60000"), Decimal("0.0008")),
    "fx": ("EURUSD", Decimal("1.0800"), Decimal("0.00015")),
    "metal": ("XAUUSD", Decimal("2650"), Decimal("0.0004")),
}

#: Segmen drift (288 bar = 1 hari tiap segmen, berulang): naik, turun,
#: range, naik, range, turun, naik, turun, range, naik.
SEGMENT_DRIFTS = [
    Decimal("0.00012"),
    Decimal("-0.00012"),
    Decimal("0"),
    Decimal("0.00012"),
    Decimal("0"),
    Decimal("-0.00012"),
    Decimal("0.00012"),
    Decimal("-0.00012"),
    Decimal("0"),
    Decimal("0.00012"),
]


def _gauss(rng: random.Random, sigma: Decimal) -> Decimal:
    return Decimal(str(rng.gauss(0.0, float(sigma))))


def generate(market_class: str) -> list[tuple[datetime, Decimal, Decimal, Decimal, Decimal, Decimal]]:
    """Bangun deret candle 5m sintetis untuk satu kelas market."""

    symbol, start, sigma = MARKETS[market_class]
    rng = random.Random(f"{SEED}:{market_class}")
    candles: list[tuple[datetime, Decimal, Decimal, Decimal, Decimal, Decimal]] = []
    price = start
    segment_len = BARS // len(SEGMENT_DRIFTS)
    for index in range(BARS):
        drift = SEGMENT_DRIFTS[index // segment_len]
        ret = drift + _gauss(rng, sigma)
        # Impuls displacement berkala (tiap ~90 bar): lompatan 8 sigma
        # selama 2 bar, lalu sebagian kembali — membentuk FVG + OB.
        if index > 0 and index % 90 == 45:
            impulse = sigma * 8 * (1 if (index // 90) % 2 == 0 else -1)
            ret += impulse
        elif index > 0 and index % 90 == 46:
            ret += sigma * 4 * (1 if (index // 90) % 2 == 0 else -1)
        open_ = price
        close = open_ * (Decimal(1) + ret)
        wick = abs(_gauss(rng, sigma)) * Decimal("0.3")
        high = max(open_, close) * (Decimal(1) + wick)
        low = min(open_, close) * (Decimal(1) - wick)
        volume = Decimal(str(100 + rng.randint(0, 900)))
        candles.append((BASE_TIME + index * STEP, open_, high, low, close, volume))
        price = close
    return candles


def write_csv(market_class: str, path: Path) -> None:
    rows = generate(market_class)
    with path.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["open_time", "open", "high", "low", "close", "volume"])
        for open_time, open_, high, low, close, volume in rows:
            writer.writerow(
                [
                    open_time.isoformat(),
                    f"{open_:.10f}".rstrip("0").rstrip("."),
                    f"{high:.10f}".rstrip("0").rstrip("."),
                    f"{low:.10f}".rstrip("0").rstrip("."),
                    f"{close:.10f}".rstrip("0").rstrip("."),
                    str(volume),
                ]
            )


def main(argv: list[str] | None = None) -> int:
    out_dir = Path(__file__).resolve().parent
    for market_class in MARKETS:
        path = out_dir / f"{market_class}.csv"
        write_csv(market_class, path)
        print(f"wrote {path} ({BARS} bars, seed {SEED})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
