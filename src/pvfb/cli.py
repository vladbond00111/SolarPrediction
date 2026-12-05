"""Точка входу для GitHub Actions і локального запуску: `uv run pvfb <команда>`."""

from __future__ import annotations

import argparse
import logging
from datetime import date

from pvfb.pipeline import forecasts, scada, weather

log = logging.getLogger("pvfb")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pvfb")
    p.add_argument("--station", default="royalla")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hourly", help="живий збір: SCADA + BoM (збій одного не зупиняє інші)")
    sub.add_parser("scada-live", help="нові 5-хв інтервали з NEMWeb Current")
    sub.add_parser("bom-live", help="зріз спостережень BoM (FTP IDN60920)")
    patch = sub.add_parser("scada-patch", help="перезалити останні доби з NEMWeb Archive")
    patch.add_argument("--days", type=int, default=4)
    bf = sub.add_parser("scada-backfill", help="історія: MMSDM + Archive + Current")
    bf.add_argument("--start", type=date.fromisoformat, default=date(2024, 1, 1))
    bf.add_argument("--end", type=date.fromisoformat, default=None)
    sub.add_parser("scada-coverage", help="дні з неповними даними")
    sat = sub.add_parser("sat-backfill", help="історія Open-Meteo Satellite")
    sat.add_argument("--start", type=date.fromisoformat, default=date(2024, 1, 1))
    fc = sub.add_parser("nwp-d1", help="запуски NWP 12z D-2 для діб D (за замовч. завтра)")
    fc.add_argument("--start", type=date.fromisoformat, default=None)
    fc.add_argument("--end", type=date.fromisoformat, default=None)
    fc.add_argument("--pause", type=float, default=1.0, help="пауза між запитами, с")
    cm = sub.add_parser("cams", help="CAMS 15 хв (потрібен токен ADS)")
    cm.add_argument("--start", type=date.fromisoformat, default=None)
    cm.add_argument("--end", type=date.fromisoformat, default=None)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # без рядка на кожен запит
    if args.cmd == "hourly":
        _run_all([("scada", scada.collect_live), ("bom", weather.collect_bom)], args.station)
    elif args.cmd == "scada-live":
        scada.collect_live(args.station)
    elif args.cmd == "bom-live":
        weather.collect_bom(args.station)
    elif args.cmd == "scada-patch":
        scada.patch_recent(args.station, args.days)
    elif args.cmd == "scada-backfill":
        scada.backfill(args.station, args.start, args.end)
    elif args.cmd == "sat-backfill":
        weather.backfill_satellite(args.station, args.start)
    elif args.cmd == "nwp-d1":
        forecasts.collect_d1(args.station, args.start, args.end, args.pause)
    elif args.cmd == "cams":
        weather.collect_cams(args.station, args.start, args.end)
    elif args.cmd == "scada-coverage":
        cov = scada.coverage(args.station)
        bad = cov[cov["n"] != 288]
        print(f"days: {len(cov)}, incomplete: {len(bad)}")
        print(bad.to_string(index=False))


def _run_all(jobs, station: str) -> None:
    """Виконати всі кроки; якщо хоч один впав — код виходу 1 (Actions покаже червоним)."""
    failed = []
    for name, fn in jobs:
        try:
            fn(station)
        except Exception:
            log.exception("step %s failed", name)
            failed.append(name)
    if failed:
        raise SystemExit(f"failed steps: {', '.join(failed)}")
