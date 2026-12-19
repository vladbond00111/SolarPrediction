import io
import zipfile
from datetime import UTC, datetime

import httpx
import pandas as pd
import pytest

from pvfb.sources import aemo

CSV_NEW = b"""C,NEMP.WORLD,DISPATCHSCADA,AEMO,PUBLIC,2026/12/06,08:10:22,1,DISPATCHSCADA,1
I,DISPATCH,UNIT_SCADA,1,SETTLEMENTDATE,DUID,SCADAVALUE,LASTCHANGED
D,DISPATCH,UNIT_SCADA,1,"2026/12/06 08:15:00",BARCSF1,11.2,"2026/12/06 08:10:21"
D,DISPATCH,UNIT_SCADA,1,"2026/12/06 08:15:00",ROYALLA1,6.549,"2026/12/06 08:10:21"
C,"END OF REPORT",4
"""
CSV_OLD = b"""C,SETP.WORLD,DVD_DISPATCH_UNIT_SCADA,AEMO,PUBLIC,2024/04/10,17:08:00,1,X,1
I,DISPATCH,UNIT_SCADA,1,SETTLEMENTDATE,DUID,SCADAVALUE
D,DISPATCH,UNIT_SCADA,1,"2024/03/01 06:10:00",ROYALLA1,0
"""


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_parse_current_zip_converts_aest_to_utc():
    df = aemo.parse_scada_zip(make_zip({"a.CSV": CSV_NEW}), ["ROYALLA1"])
    assert df.to_dict("records") == [
        {"time": pd.Timestamp("2026-12-05 22:15", tz="UTC"), "duid": "ROYALLA1", "mw": 6.549}
    ]


def test_parse_nested_archive_zip():
    inner = make_zip({"x.CSV": CSV_NEW})
    df = aemo.parse_scada_zip(make_zip({"PUBLIC_DISPATCHSCADA_1.zip": inner}), ["ROYALLA1"])
    assert len(df) == 1


def test_old_mmsdm_layout_without_lastchanged():
    raw = aemo.read_mms_table(io.BytesIO(CSV_OLD), contains=[b"ROYALLA1"])
    assert list(raw.columns) == ["SETTLEMENTDATE", "DUID", "SCADAVALUE"]
    df = aemo.to_scada_frame(raw, ["ROYALLA1"])
    assert df["time"].iloc[0] == pd.Timestamp("2024-02-29 20:10", tz="UTC")


def test_mmsdm_url_naming():
    assert "PUBLIC_DVD_DISPATCH_UNIT_SCADA_202407010000.zip" in aemo.mmsdm_url(2024, 7)
    assert "PUBLIC_ARCHIVE%23DISPATCH_UNIT_SCADA%23FILE01%23202408010000.zip" in aemo.mmsdm_url(
        2024, 8
    )


def test_to_hourly_uses_interval_ending_hours():
    t = pd.date_range("2026-12-06 00:05", "2026-12-06 01:00", freq="5min", tz="UTC")
    df = pd.DataFrame({"time": t, "mw": 6.0})
    h = aemo.to_hourly(df)
    assert h["time"].tolist() == [pd.Timestamp("2026-12-06 01:00", tz="UTC")]
    assert h["n"].tolist() == [12] and h["mw"].tolist() == [6.0]


def test_list_current_parses_listing():
    base = "/Reports/CURRENT/Dispatch_SCADA/PUBLIC_DISPATCHSCADA_"
    html = (
        f'<A HREF="{base}202612060815_0000000552446417.zip">x</A>'
        f'<A HREF="{base}202612060810_0000000552445884.zip">y</A>'
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=html))
    with httpx.Client(transport=transport) as http:
        files = aemo.list_current(http)
    assert [ts for ts, _ in files] == [
        datetime(2026, 12, 5, 22, 10, tzinfo=UTC),
        datetime(2026, 12, 5, 22, 15, tzinfo=UTC),
    ]
    assert files[0][1].startswith("https://nemweb.com.au/Reports/CURRENT/Dispatch_SCADA/")


def current_client(files: dict[str, httpx.Response]) -> httpx.Client:
    """NEMWeb Current із заданими відповідями: мітка часу AEST → відповідь на файл."""
    names = {f"PUBLIC_DISPATCHSCADA_{ts}_0000000000000001.zip": r for ts, r in files.items()}
    listing = "".join(f'<A HREF="/Reports/CURRENT/Dispatch_SCADA/{n}">x</A>' for n in names)

    def handler(req: httpx.Request) -> httpx.Response:
        name = req.url.path.rsplit("/", 1)[-1]
        return names[name] if name else httpx.Response(200, text=listing)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_current_skips_broken_files(caplog):
    files = {
        "202612060805": httpx.Response(404),
        "202612060810": httpx.Response(200, content=b"not a zip"),
        "202612060815": httpx.Response(200, content=make_zip({"a.CSV": CSV_NEW})),
    }
    with current_client(files) as http:
        df = aemo.fetch_current(http, ["ROYALLA1"])
    assert df.to_dict("records") == [
        {"time": pd.Timestamp("2026-12-05 22:15", tz="UTC"), "duid": "ROYALLA1", "mw": 6.549}
    ]
    assert "skipped 2 of 3 files" in caplog.text


def test_fetch_current_raises_when_all_files_fail():
    files = {
        "202612060805": httpx.Response(404),
        "202612060810": httpx.Response(200, content=b"not a zip"),
    }
    with current_client(files) as http, pytest.raises(RuntimeError, match="all 2 files failed"):
        aemo.fetch_current(http, ["ROYALLA1"])
