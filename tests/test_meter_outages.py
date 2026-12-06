import io
import zipfile

import numpy as np
import pandas as pd

from pvfb import config
from pvfb.eval import outages, qc
from pvfb.model import pvmodel
from pvfb.sources import meter

ST = config.get_station("royalla")
P = pvmodel.PlantParams.from_station(ST)

CSV = b"""C,NEMP.WORLD,NEXT_DAY_ACTUAL_GEN,AEMO,PUBLIC,2026/12/02,04:00:00
I,METER_DATA,GEN_DUID,1,INTERVAL_DATETIME,DUID,MWH_READING,LASTCHANGED
D,METER_DATA,GEN_DUID,1,"2026/12/01 12:05:00",ROYALLA1,8.5,"2026/12/02 01:00:00"
D,METER_DATA,GEN_DUID,1,"2026/12/01 12:05:00",MLSP1,11.9,"2026/12/02 01:00:00"
D,METER_DATA,GEN_DUID,1,"2026/12/01 12:10:00",ROYALLA1,0,"2026/12/02 01:00:00"
D,METER_DATA,GEN_DUID,1,"2026/12/01 12:10:00",ROYALLA1,0.1,"2026/12/02 02:00:00"
C,"END OF REPORT",5
"""


def zipped(name: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, data)
    return buf.getvalue()


def test_meter_parse_nested_archive():
    inner = zipped("PUBLIC_NEXT_DAY_ACTUAL_GEN_20261201_1.CSV", CSV)
    df = meter.parse(zipped("PUBLIC_NEXT_DAY_ACTUAL_GEN_20261201_1.zip", inner), ["ROYALLA1"])
    assert df["duid"].unique().tolist() == ["ROYALLA1"]
    assert df["time"].tolist() == [
        pd.Timestamp("2026-12-01 02:05", tz="UTC"),  # 12:05 AEST, кінець інтервалу
        pd.Timestamp("2026-12-01 02:10", tz="UTC"),
    ]
    assert df["mw"].tolist() == [8.5, 0.1]  # перевидання: лишається остання версія


def clear_day(d: str, mw: float = 8.0) -> pd.DataFrame:
    start = pd.Timestamp(d, tz=config.MARKET_TZ) + pd.Timedelta("5min")
    t = pd.date_range(start, periods=288, freq="5min").tz_convert("UTC")
    cs = pvmodel.simulate_clearsky(pd.DatetimeIndex(t), P, step="5min").to_numpy()
    return pd.DataFrame({"time": t, "mw": np.where(cs > 0.5, mw * cs / cs.max(), 0.0)})


def local_between(df: pd.DataFrame, a: str, b: str) -> pd.Series:
    """Інтервали з кінцем у (a, b] AEST."""
    hm = df["time"].dt.tz_convert(config.MARKET_TZ).dt.strftime("%H:%M")
    return (hm > a) & (hm <= b)


def test_telemetry_vs_real_stop_and_events():
    scada = clear_day("2026-12-01")
    stop = local_between(scada, "12:10", "13:10")  # 60 хв справжньої зупинки
    glitch = local_between(scada, "15:00", "15:20")  # 20 хв нулів лише в SCADA
    scada.loc[stop | glitch, "mw"] = 0.0
    m = clear_day("2026-12-01")
    m.loc[stop, "mw"] = 0.0

    f = qc.flag_5min(scada, P, m)
    assert f.loc[glitch, "telemetry"].all() and not f.loc[stop, "telemetry"].any()

    h = qc.hourly(f, ST)
    h = qc.confirm_outages(h, pd.Series(np.nan, index=h.index), pd.Series(40.0, index=h.index))
    hm = h["time"].dt.tz_convert(config.MARKET_TZ).dt.strftime("%H:%M")
    assert h.loc[hm.isin(["13:00", "14:00"]), "outage"].all()
    assert h.loc[hm == "16:00", "telemetry"].all() and not h.loc[hm == "16:00", "outage"].any()
    assert not h.loc[hm == "16:00", "qc_ok"].any()

    ev = outages.events(f, h, ST)
    assert len(ev) == 1
    e = ev.iloc[0]
    assert (e["start_local"], e["minutes"], e["metered"]) == ("12:10", 60, "zero")


def test_day_types_and_additive_decomposition():
    from datetime import date

    from pvfb.eval import decompose

    t = pd.date_range("2026-06-01 00:00", periods=6, freq="1h", tz="UTC")
    days = [date(2026, 6, 1)] * 2 + [date(2026, 6, 2)] * 2 + [date(2026, 6, 3)] * 2
    panel = pd.DataFrame(
        {
            "time": t,
            "market_day": days,
            "daylight": True,
            "ghi_cs": 800.0,
            "ghi_sat": [760.0, 740.0, 240.0, 200.0, 700.0, np.nan],  # ясно, хмарно, мало супутника
        }
    )
    dt = decompose.day_types(panel)
    assert dt["day_type"].tolist() == ["clear", "cloudy", None]

    ev = pd.DataFrame(
        {
            "model": ["a", "satellite"] * 2,
            "time": np.repeat(t[:2], 2),
            "day": [days[0]] * 4,
            "fc": [8.0, 9.0, 6.0, 7.5],
            "mw": np.repeat([10.0, 7.0], 2),
            "cap": 12.4,
            "daylight": True,
            "qc_ok": True,
        }
    )
    comp = decompose.components(ev, panel, ["a"])
    assert np.allclose(comp["total"], comp["weather"] + comp["station"])
    assert comp["weather"].tolist() == [-1.0, -1.5] and comp["station"].tolist() == [-1.0, 0.5]
    assert (comp["day_type"] == "clear").all()
