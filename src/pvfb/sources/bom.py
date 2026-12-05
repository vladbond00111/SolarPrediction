"""BoM: останні спостереження AWS з анонімного FTP (продукт IDN60920, NSW + ACT).

Файл містить лише **останній** зріз (одне спостереження на станцію, оновлення ~10 хв),
тож ряд накопичуємо самі щогодинним опитуванням. Сайт BoM блокує автоматичний доступ,
дозволений канал — FTP. Атрибуція: © Bureau of Meteorology.
"""

from __future__ import annotations

import ftplib
import io
import xml.etree.ElementTree as ET
from collections.abc import Iterable

import pandas as pd

FTP_HOST = "ftp.bom.gov.au"
FTP_PATH = "/anon/gen/fwo/IDN60920.xml"
SOURCE = "bom"

# тип елемента в XML → назва колонки
FIELDS = {
    "air_temperature": "air_temp_c",
    "dew_point": "dew_point_c",
    "rel-humidity": "rh_pct",
    "pres": "pres_hpa",
    "wind_spd_kmh": "wind_kmh",
    "wind_dir_deg": "wind_dir_deg",
    "gust_kmh": "gust_kmh",
    "cloud_oktas": "cloud_oktas",  # лише станції зі спостерігачем/ceilometer (Canberra Airport)
    "vis_km": "vis_km",
    "rainfall": "rain_since_9am_mm",
}


def fetch_xml(timeout: float = 60.0) -> bytes:
    buf = io.BytesIO()
    with ftplib.FTP(FTP_HOST, timeout=timeout) as ftp:
        ftp.login()  # anonymous
        ftp.retrbinary(f"RETR {FTP_PATH}", buf.write)
    return buf.getvalue()


def parse(xml: bytes, bom_ids: Iterable[str]) -> pd.DataFrame:
    """Зріз для заданих станцій: time (UTC, час спостереження), bom_id, назва, поля FIELDS."""
    wanted = set(bom_ids)
    rows = []
    for st in ET.fromstring(xml).iter("station"):
        if st.get("bom-id") not in wanted:
            continue
        for period in st.iter("period"):
            row: dict[str, object] = {
                "time": pd.Timestamp(period.get("time-utc")).tz_convert("UTC"),
                "bom_id": st.get("bom-id"),
                "name": st.get("stn-name"),
            }
            for el in period.iter("element"):
                col = FIELDS.get(el.get("type", ""))
                if col and el.text is not None:
                    row[col] = pd.to_numeric(el.text, errors="coerce")
            rows.append(row)
    df = pd.DataFrame(rows, columns=["time", "bom_id", "name", *FIELDS.values()])
    df["time"] = df["time"].astype("datetime64[us, UTC]")
    num = list(FIELDS.values())
    df[num] = df[num].astype("float64")  # стабільна схема Parquet між зрізами
    return df


def station_ids(weather_obs: Iterable[str]) -> list[str]:
    """`bom_070339` зі stations.yaml → `070339`."""
    return [w.removeprefix("bom_") for w in weather_obs if w.startswith("bom_")]
