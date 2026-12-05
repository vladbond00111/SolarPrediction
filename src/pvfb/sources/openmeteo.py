"""Open-Meteo Single Runs API: архівні прогнози конкретного запуску NWP.

Один запит = один запуск (`run=`) для кількох моделей одразу; ключі у відповіді
мають суфікс моделі (`shortwave_radiation_ecmwf_ifs`). Радіація — середнє за попередню
годину, мітка — кінець години. Ліцензія CC BY 4.0, «Weather data by Open-Meteo.com».
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

import httpx
import pandas as pd

from pvfb.sources.aemo import USER_AGENT

SINGLE_RUNS_URL = "https://single-runs-api.open-meteo.com/v1/forecast"
SOURCE = "nwp_single_runs"
VARIABLES = {
    "shortwave_radiation": "ghi",
    "direct_radiation": "bhi",
    "diffuse_radiation": "dhi",
    "direct_normal_irradiance": "dni",
    "temperature_2m": "temp_air",
    "wind_speed_10m": "wind_speed",  # м/с (wind_speed_unit=ms)
    "cloud_cover": "cloud_cover",
}
FORECAST_HOURS = 54  # 12z D-2 → кінець доби D за AEST = +50 год; UKMO дає ~54


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(30, read=300),  # архівні запуски кількох моделей бувають повільні
        transport=httpx.HTTPTransport(retries=3),
    )


def fetch_run(
    http: httpx.Client,
    lat: float,
    lon: float,
    run: datetime,
    models: Iterable[str],
    hours: int = FORECAST_HOURS,
) -> pd.DataFrame:
    models = list(models)
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(VARIABLES),
        "models": ",".join(models),
        "run": run.astimezone(UTC).strftime("%Y-%m-%dT%H:%M"),
        "forecast_hours": hours,
        "timezone": "GMT",
        "wind_speed_unit": "ms",
    }
    resp = http.get(SINGLE_RUNS_URL, params=params)
    if resp.status_code == 400:
        raise ValueError(f"Open-Meteo 400 for run {params['run']} {models}: {resp.text[:200]}")
    resp.raise_for_status()
    return parse(resp.json(), run, models)


def parse(payload: dict, run: datetime, models: list[str]) -> pd.DataFrame:
    """Широку відповідь → довгий формат: model, run, time, ghi, …; порожні моделі відкидаються."""
    hourly = payload.get("hourly", {})
    times = pd.to_datetime(hourly.get("time", []), utc=True).astype("datetime64[us, UTC]")
    single = len(models) == 1
    frames = []
    for m in models:
        df = pd.DataFrame({"time": times})
        for src, col in VARIABLES.items():
            key = src if single and src in hourly else f"{src}_{m}"
            values = hourly.get(key, [None] * len(times))
            df[col] = pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce")
        if df["ghi"].notna().any():
            df.insert(0, "run", pd.Timestamp(run).tz_convert("UTC"))
            df.insert(0, "model", m)
            frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["model", "run", "time", *VARIABLES.values()])
    out = pd.concat(frames, ignore_index=True)
    out["run"] = out["run"].astype("datetime64[us, UTC]")
    return out
