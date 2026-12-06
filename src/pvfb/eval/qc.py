"""Контроль якості SCADA: що з факту можна використовувати для калібрування й оцінки.

Прапорці (5 хв → година):
- `outage`  — аварія/відключення: ≈0 МВт, коли ясне небо обіцяє ≥ 15% потужності, і це
              підтверджує спостереження: супутник бачить ≥ 150 W/m² (тоді станція дала б
              ≥ 1 МВт). Без супутника — лише при Сонці вище 15°: низько над горизонтом
              суцільна хмарність теж дає ≈0 (поріг старту інверторів, затінення рядів).
- `telemetry` — збій телеметрії: у 5-хв інтервалі SCADA показує ≈0, а комерційний облік AEMO —
              генерацію (≥ 0,5 МВт). Не аварія, але й не факт для метрик. Година лишається
              аварійною, лише якщо в ній є нульові інтервали, яких облік не спростовує.
- `stuck`   — застиглий ряд: те саме значення > 0,5 МВт щонайменше 30 хв.
- `incomplete` — у годині менше 11 з 12 інтервалів.
- `excluded`   — режим потужності з exclude: true (перехідний період).

`qc_ok` — годину можна брати в метрики й калібрування. Прогноз D-1 аварію не передбачає,
тож години з аварією оцінюємо окремо (вплив на «сиру» метрику), а не викидаємо мовчки.
"""

from __future__ import annotations

import pandas as pd

from pvfb import config
from pvfb.model import pvmodel

OUTAGE_MW = 0.05
OUTAGE_CS_SHARE = 0.15
OUTAGE_MIN_GHI_OBS = 150.0  # W/m²
OUTAGE_MIN_ELEV_NO_OBS = 15.0  # °
TELEMETRY_METER_MW = 0.5
STUCK_MW = 0.5
STUCK_MIN_RUN = 6  # 6 × 5 хв = 30 хв
MIN_INTERVALS = 11


def flag_5min(
    scada: pd.DataFrame, p: pvmodel.PlantParams, meter: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Додає до 5-хв SCADA clear-sky потужність і прапорці outage / stuck / telemetry.

    `meter` — облік AEMO (time, mw); де його ще немає, `telemetry` = False.
    """
    df = scada.sort_values("time").reset_index(drop=True).copy()
    times = pd.DatetimeIndex(df["time"])
    df["cs_mw"] = pvmodel.simulate_clearsky(times, p, step="5min").to_numpy()
    df["outage"] = (df["mw"] <= OUTAGE_MW) & (df["cs_mw"] >= OUTAGE_CS_SHARE * p.ac_mw)
    if meter is not None and not meter.empty:
        m = meter.set_index("time")["mw"].reindex(times)
        df["meter_mw"] = m.to_numpy()
    else:
        df["meter_mw"] = float("nan")
    df["telemetry"] = df["outage"] & (df["meter_mw"] >= TELEMETRY_METER_MW)

    same = df["mw"].diff().eq(0) & (df["mw"] > STUCK_MW)
    # довжина серії однакових значень (рахуємо і перший елемент серії)
    run_id = (~same).cumsum()
    run_len = same.groupby(run_id).transform("sum") + 1
    df["stuck"] = (run_len >= STUCK_MIN_RUN) & (same | same.shift(-1, fill_value=False))
    return df


def hourly(flagged: pd.DataFrame, station: config.Station) -> pd.DataFrame:
    """Година з міткою кінця: (t−1h, t]. Колонки mw, n, n_outage, n_stuck, regime, прапорці."""
    s = flagged.set_index("time")
    r = s.resample("1h", closed="right", label="right")
    h = pd.DataFrame(
        {
            "mw": r["mw"].mean(),
            "n": r["mw"].count(),
            "n_outage": r["outage"].sum(),
            "n_telemetry": r["telemetry"].sum(),
            "n_stuck": r["stuck"].sum(),
            "meter_mw": r["meter_mw"].mean(),
            "n_meter": r["meter_mw"].count(),
        }
    ).rename_axis("time")
    h = h.reset_index()
    day = (h["time"] - pd.Timedelta("1ns")).dt.tz_convert(config.MARKET_TZ).dt.date
    h["market_day"] = day
    regimes = {d: station.regime_on(d) for d in day.unique()}
    h["regime"] = day.map(lambda d: regimes[d].name if regimes[d] else None)
    h["excluded"] = day.map(lambda d: bool(regimes[d] and regimes[d].exclude))
    h["telemetry"] = h["n_telemetry"] > 0
    # аварія — лише нульові інтервали, які облік не спростовує
    h["outage_candidate"] = h["n_outage"] > h["n_telemetry"]
    h["outage"] = h["outage_candidate"]
    h["stuck"] = h["n_stuck"] > 0
    h["incomplete"] = h["n"] < MIN_INTERVALS
    return finalize(h)


def confirm_outages(h: pd.DataFrame, ghi_obs: pd.Series, elev_mid: pd.Series) -> pd.DataFrame:
    """Підтвердити кандидатів у аварію спостереженням GHI (супутник/CAMS) або висотою Сонця."""
    h = h.copy()
    has_obs = ghi_obs.notna()
    bright = ghi_obs >= OUTAGE_MIN_GHI_OBS
    high_sun = elev_mid >= OUTAGE_MIN_ELEV_NO_OBS
    h["outage"] = h["outage_candidate"] & ((has_obs & bright) | (~has_obs & high_sun))
    return finalize(h)


def finalize(h: pd.DataFrame) -> pd.DataFrame:
    h["qc_ok"] = ~(h["outage"] | h["telemetry"] | h["stuck"] | h["incomplete"] | h["excluded"])
    return h
