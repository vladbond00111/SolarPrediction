"""CAMS solar radiation time-series (Himawari, Heliosat-4) через Atmosphere Data Store.

Доступ: токен ADS у ~/.cdsapirc або змінних CDSAPI_URL / CDSAPI_KEY (GitHub Secrets).
Реєстрація і прийняття ліцензії набору — вручну, див. docs/data-sources.md, розділ 0.7.

- Затримка 1–2 доби; ліміт 100 запитів/добу, тож тягнемо великими діапазонами.
- Значення в CSV — **Wh/m² за інтервал**; переводимо в середні W/m².
- Мітка — кінець інтервалу інтегрування (колонка «Observation period» = початок/кінець).
- Ліцензія CC BY 4.0; «Generated using Copernicus Atmosphere Monitoring Service information».
"""

from __future__ import annotations

import io
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

DATASET = "cams-solar-radiation-timeseries"
SOURCE = "cams"
STEPS = {"15minute": pd.Timedelta("15min"), "1hour": pd.Timedelta("1h")}

# Колонки CSV CAMS → наші назви (усі — середні W/m² після ділення на тривалість)
COLUMNS = {
    "Clear sky GHI": "ghi_cs",
    "Clear sky BHI": "bhi_cs",
    "Clear sky DHI": "dhi_cs",
    "Clear sky BNI": "bni_cs",
    "GHI": "ghi",
    "BHI": "bhi",
    "DHI": "dhi",
    "BNI": "bni",
}


def request(lat: float, lon: float, start: date, end: date, time_step: str = "15minute") -> dict:
    return {
        "sky_type": "observed_cloud",
        "location": {"latitude": round(lat, 5), "longitude": round(lon, 5)},
        "altitude": ["-999"],  # висота з SRTM
        "date": [f"{start.isoformat()}/{end.isoformat()}"],
        "time_step": time_step,
        "time_reference": "universal_time",
        "data_format": "csv",
    }


def fetch(lat: float, lon: float, start: date, end: date, time_step: str = "15minute"):
    """Один запит до ADS (рахується в денний ліміт). Повертає DataFrame у W/m²."""
    import cdsapi  # імпорт тут: без токена решта пакета працює

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "cams.csv"
        cdsapi.Client().retrieve(DATASET, request(lat, lon, start, end, time_step), str(target))
        return parse(target.read_text(encoding="utf-8"), STEPS[time_step])


def parse(text: str, step: pd.Timedelta) -> pd.DataFrame:
    """CSV CAMS: коментарі `#`, роздільник `;`, останній коментар — заголовок колонок."""
    lines = text.splitlines()
    header_idx = max(i for i, ln in enumerate(lines) if ln.startswith("#") and ";" in ln)
    names = [c.strip() for c in lines[header_idx].lstrip("# ").split(";")]
    body = "\n".join(ln for ln in lines[header_idx + 1 :] if ln and not ln.startswith("#"))
    raw = pd.read_csv(io.StringIO(body), sep=";", names=names, header=None)

    period = raw["Observation period"].str.split("/", expand=True)
    end = pd.to_datetime(period[1], utc=True)
    out = pd.DataFrame({"time": end.astype("datetime64[us, UTC]")})
    hours = step / pd.Timedelta("1h")
    for src, col in COLUMNS.items():
        if src in raw:
            out[col] = pd.to_numeric(raw[src], errors="coerce") / hours  # Wh/m² → W/m²
    if "Reliability" in raw:
        out["reliability"] = pd.to_numeric(raw["Reliability"], errors="coerce")
    return out
