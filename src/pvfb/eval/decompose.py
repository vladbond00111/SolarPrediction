"""Звідки береться похибка D-1 (етап 7.1) і як вона залежить від типу дня (7.2).

Для кожної години, у МВт:

    прогноз − факт  =  (прогноз − модель на супутнику)  +  (модель на супутнику − факт)
    загальна        =  «погода»: NWP проти супутника     +  «модель станції»

Обидві частини рахує та сама модель pvlib, тож сума точна. «Погода» тут — супутник
(Open-Meteo, історія до 19.11.2026), а не піранометр: похибка самого супутника потрапляє в
«модель станції». Частка погоди — MSE_погода / (MSE_погода + MSE_модель).

Тип дня — добовий індекс ясності kt = Σ GHI супутника / Σ GHI ясного неба за світлі години
(потрібно ≥ 80 % годин із супутником): ясно ≥ 0,75 > мінливо ≥ 0,45 > хмарно. Хмарність в
октах з Canberra Airport не підходить: BoM збираємо лише з 05.12.2026, історії немає.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

DAY_TYPES = (("clear", "Ясно", 0.75), ("mixed", "Мінливо", 0.45), ("cloudy", "Хмарно", 0.0))
LABELS = {k: lab for k, lab, _ in DAY_TYPES}
MIN_SAT_SHARE = 0.8


def day_types(panel: pd.DataFrame) -> pd.DataFrame:
    """По ринковій добі: kt і тип дня (None, якщо супутника замало)."""
    d = panel[panel["daylight"] & (panel["ghi_cs"] > 0)]
    g = d.groupby("market_day")
    share = g["ghi_sat"].apply(lambda x: x.notna().mean())
    kt = g["ghi_sat"].sum() / g["ghi_cs"].sum()
    kt = kt.where(share >= MIN_SAT_SHARE)
    kind = pd.Series(None, index=kt.index, dtype=object)
    for key, _, lo in reversed(DAY_TYPES):  # від хмарного до ясного: пізніший поріг перекриває
        kind[kt >= lo] = key
    kind[kt.isna()] = None
    return pd.DataFrame({"kt": kt, "day_type": kind})


def components(ev: pd.DataFrame, panel: pd.DataFrame, models: list[str]) -> pd.DataFrame:
    """Похибки за компонентами на спільних годинах (світлі, qc_ok, є супутник і всі моделі)."""
    d = ev[ev["daylight"] & ev["qc_ok"] & ev["cap"].notna()]
    wide = d.pivot_table(index="time", columns="model", values="fc")
    need = [*models, "satellite"]
    wide = wide.reindex(columns=need).dropna()
    base = d.drop_duplicates("time").set_index("time")[["day", "mw", "cap"]]
    base = base.reindex(wide.index)
    types = day_types(panel)["day_type"]
    rows = []
    for m in models:
        rows.append(
            pd.DataFrame(
                {
                    "model": m,
                    "time": wide.index,
                    "day": base["day"].to_numpy(),
                    "cap": base["cap"].to_numpy(),
                    "total": (wide[m] - base["mw"]).to_numpy(),
                    "weather": (wide[m] - wide["satellite"]).to_numpy(),
                    "station": (wide["satellite"] - base["mw"]).to_numpy(),
                }
            )
        )
    out = pd.concat(rows, ignore_index=True)
    out["day_type"] = out["day"].map(types)
    return out


def summarize(comp: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """nMAE загальної похибки й обох частин (% потужності режиму) і частка погоди в MSE."""
    g = comp.groupby(by)
    cap = g["cap"].mean()
    w2, s2 = (
        g["weather"].apply(lambda x: np.mean(x**2)),
        g["station"].apply(lambda x: np.mean(x**2)),
    )
    return pd.DataFrame(
        {
            "n_hours": g.size(),
            "n_days": g["day"].nunique(),
            "nmae_total": 100 * g["total"].apply(lambda x: x.abs().mean()) / cap,
            "nmae_weather": 100 * g["weather"].apply(lambda x: x.abs().mean()) / cap,
            "nmae_station": 100 * g["station"].apply(lambda x: x.abs().mean()) / cap,
            "nmbe_weather": 100 * g["weather"].mean() / cap,
            "nmbe_station": 100 * g["station"].mean() / cap,
            "weather_share": 100 * w2 / (w2 + s2),
        }
    )
