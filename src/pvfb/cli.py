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
    mt = sub.add_parser("meter", help="облік AEMO (Next Day Actual Gen): нові доби з Current")
    mt.add_argument("--backfill", action="store_true", help="історія з Archive (з 10.2025)")
    sat = sub.add_parser("sat-backfill", help="історія Open-Meteo Satellite")
    sat.add_argument("--start", type=date.fromisoformat, default=date(2024, 1, 1))
    ra = sub.add_parser("reanalysis", help="температура й вітер ERA5 (Open-Meteo Historical)")
    ra.add_argument("--start", type=date.fromisoformat, default=date(2024, 1, 1))
    fc = sub.add_parser("nwp-d1", help="запуски NWP 12z D-2 для діб D (за замовч. завтра)")
    fc.add_argument("--start", type=date.fromisoformat, default=None)
    fc.add_argument("--end", type=date.fromisoformat, default=None)
    fc.add_argument("--pause", type=float, default=1.0, help="пауза між запитами, с")
    intr = sub.add_parser(
        "intraday", help="уточнити години, які ще можна змінити, і записати видачу"
    )
    intr.add_argument(
        "--backfill", type=date.fromisoformat, help="лише зібрати 06z/12z з цієї доби"
    )
    sub.add_parser("fit-geometry", help="підбір нахилу/азимуту/затінення/втрат (режим A)")
    sub.add_parser("regimes", help="щоденний індекс доступності й знайдені стрибки")
    bt = sub.add_parser("backtest", help="метрики D-1 і ранкового оновлення (за замовч. тест B2)")
    bt.add_argument("--start", type=date.fromisoformat, default=date(2026, 4, 3))
    bt.add_argument("--end", type=date.fromisoformat, default=None)
    ex = sub.add_parser("export", help="JSON для дашборда (dashboard/public/data)")
    ex.add_argument("--live", action="store_true", help="лише live.json + meta.json")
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
    elif args.cmd == "meter":
        (scada.backfill_meter if args.backfill else scada.collect_meter)(args.station)
    elif args.cmd == "sat-backfill":
        weather.backfill_satellite(args.station, args.start)
    elif args.cmd == "reanalysis":
        weather.backfill_reanalysis(args.station, args.start)
    elif args.cmd == "nwp-d1":
        forecasts.collect_d1(args.station, args.start, args.end, args.pause)
    elif args.cmd == "intraday":
        from pvfb.pipeline import intraday

        if args.backfill:
            intraday.collect(args.station, start=args.backfill)
        else:
            _run_all([("nwp", intraday.collect), ("issue", intraday.issue)], args.station)
    elif args.cmd in ("fit-geometry", "regimes", "backtest"):
        analysis(args)
    elif args.cmd == "export":
        from pvfb.pipeline import export

        (export.export_live if args.live else export.export_all)(args.station)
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


def analysis(args) -> None:
    """Аналітичні команди: друкують таблиці, нічого не записують."""
    import pandas as pd

    from pvfb import config
    from pvfb.eval import backtest, intraday, panel
    from pvfb.model import geometry_fit, pvmodel, regimes

    pd.set_option("display.width", 200)
    st = config.get_station(args.station)
    p = pvmodel.PlantParams.from_station(st)
    h = panel.build(args.station, p)
    if args.cmd == "fit-geometry":
        res = geometry_fit.fit(geometry_fit.clear_hours(h, "A"), p)
        print(res.head(10).round(3).to_string())
        b = res.iloc[0]
        best = pvmodel.PlantParams.from_station(
            st,
            tilt_deg=b.tilt,
            azimuth_deg=b.azimuth,
            shade_factor=b.shade_factor,
            dc_loss=b.dc_loss,
        )
        cb = geometry_fit.clear_hours(h, "B")
        b1 = cb[cb["time"] < pd.Timestamp("2026-04-01", tz="UTC")]  # калібрування B1
        print(f"availability B (B1): {geometry_fit.fit_availability(b1, best):.2f}")
    elif args.cmd == "regimes":
        idx = regimes.daily_index(h, p)
        for s in regimes.detect_steps(idx, window=21, min_change=0.2):
            print(f"{s.day}: {s.before:.2f} → {s.after:.2f} ({s.change:+.0%})")
        months = pd.to_datetime(pd.Series(idx.index)).dt.strftime("%Y-%m").to_numpy()
        print(idx.groupby(months).median().round(2).to_string())
    elif args.cmd == "backtest":
        end = args.end or backtest.test_period()[1]
        for name, table in backtest.report(h, args.start, end, args.station).items():
            print(f"\n== {name} ({args.start} → {end})\n{table.round(2).to_string()}")
        upd = backtest.update_comparison(h, args.start, end, args.station)
        for name, table in upd.items():
            print(f"\n== D-1 vs update 07:00 AEST: {name}\n{table.round(2).to_string()}")
        for name, table in intraday.comparison(h, args.start, end, args.station).items():
            print(f"\n== D-1 vs intraday (-4 h): {name}\n{table.round(2).to_string()}")
