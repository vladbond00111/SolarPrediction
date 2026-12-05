"""Температура й вітер за історію: реаналіз (ERA5 / ERA5-Land) через Open-Meteo Historical API.

Потрібно для моделі станції на супутниковому GHI (температура модуля). Затримка ~5 діб.
Значення миттєві на мітку години (не середні), для температури різниця несуттєва.
Ліцензія CC BY 4.0 (Copernicus / Open-Meteo).
"""

from __future__ import annotations

from datetime import date

import httpx
import pandas as pd

from pvfb.sources.aemo import USER_AGENT

URL = "https://archive-api.open-meteo.com/v1/archive"
SOURCE = "reanalysis"
VARIABLES = {"temperature_2m": "temp_air", "wind_speed_10m": "wind_speed"}


def fetch(lat: float, lon: float, start: date, end: date) -> pd.DataFrame:
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": ",".join(VARIABLES),
        "wind_speed_unit": "ms",
        "timezone": "GMT",
    }
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=180) as http:
        resp = http.get(URL, params=params)
        resp.raise_for_status()
        hourly = resp.json()["hourly"]
    df = pd.DataFrame({"time": pd.to_datetime(hourly["time"], utc=True)})
    for src, col in VARIABLES.items():
        df[col] = pd.to_numeric(pd.Series(hourly[src], dtype="object"), errors="coerce")
    df["time"] = df["time"].astype("datetime64[us, UTC]")
    return df.dropna(subset=["temp_air"]).reset_index(drop=True)
