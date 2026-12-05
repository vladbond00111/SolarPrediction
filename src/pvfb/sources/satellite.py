"""Супутникове опромінення (Himawari) через Open-Meteo Satellite API — історія.

- Модель `satellite_radiation_seamless`, лише годинні значення; середнє за **попередню**
  годину, мітка — кінець години (як `aemo.to_hourly`).
- Стан на 06.12.2026: даних немає після 2026-11-19 23:00 UTC (джерело — JAXA EORC, лежить).
  Дірку закриваємо CAMS (`sources/cams.py`).
- Ліцензія CC BY 4.0, атрибуція «Weather data by Open-Meteo.com».
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pandas as pd

from pvfb.sources.aemo import USER_AGENT

URL = "https://satellite-api.open-meteo.com/v1/archive"
MODEL = "satellite_radiation_seamless"
SOURCE = "sat_openmeteo"
VARIABLES = {
    "shortwave_radiation": "ghi",
    "direct_radiation": "bhi",
    "diffuse_radiation": "dhi",
    "direct_normal_irradiance": "dni",
}
CHUNK_DAYS = 180


def fetch(
    lat: float, lon: float, start: date, end: date, http: httpx.Client | None = None
) -> pd.DataFrame:
    """Годинні GHI/BHI/DHI/DNI (W/m²) за [start, end] (дати UTC). Порожні години відкидаються."""
    own = http is None
    http = http or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=120)
    frames = []
    try:
        d = start
        while d <= end:
            chunk_end = min(d + timedelta(days=CHUNK_DAYS - 1), end)
            params = {
                "latitude": lat,
                "longitude": lon,
                "start_date": d.isoformat(),
                "end_date": chunk_end.isoformat(),
                "hourly": ",".join(VARIABLES),
                "models": MODEL,
                "timezone": "GMT",
            }
            resp = http.get(URL, params=params)
            resp.raise_for_status()
            frames.append(parse(resp.json()))
            d = chunk_end + timedelta(days=1)
    finally:
        if own:
            http.close()
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else parse({})


def parse(payload: dict) -> pd.DataFrame:
    hourly = payload.get("hourly", {})
    df = pd.DataFrame({"time": pd.to_datetime(hourly.get("time", []), utc=True)})
    for src, col in VARIABLES.items():
        df[col] = pd.to_numeric(pd.Series(hourly.get(src, [None] * len(df))), errors="coerce")
    df["time"] = df["time"].astype("datetime64[us, UTC]")
    return df.dropna(subset=["ghi"]).reset_index(drop=True)
