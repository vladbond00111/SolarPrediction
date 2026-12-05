import pandas as pd

from pvfb.sources import bom

XML = b"""<?xml version="1.0"?>
<product><observations>
 <station wmo-id="94926" bom-id="070351" stn-name="CANBERRA AIRPORT">
  <period index="0" time-utc="2026-12-05T22:10:00+00:00" time-local="2026-12-06T09:10:00+11:00">
   <level index="0" type="surface">
    <element units="Celsius" type="air_temperature">21.2</element>
    <element type="cloud_oktas">0</element>
    <element units="%" type="rel-humidity">65</element>
    <element type="wind_dir">N</element>
   </level>
  </period>
 </station>
 <station wmo-id="94925" bom-id="070339" stn-name="TUGGERANONG (ISABELLA PLAINS) AWS">
  <period index="0" time-utc="2026-12-05T22:10:00+00:00">
   <level index="0" type="surface">
    <element units="Celsius" type="air_temperature">22.0</element>
   </level>
  </period>
 </station>
 <station wmo-id="1" bom-id="999999" stn-name="OTHER">
  <period index="0" time-utc="2026-12-05T22:10:00+00:00"/>
 </station>
</observations></product>"""


def test_parse_selected_stations():
    df = bom.parse(XML, ["070351", "070339"])
    assert sorted(df["bom_id"]) == ["070339", "070351"]
    airport = df.set_index("bom_id").loc["070351"]
    assert airport["time"] == pd.Timestamp("2026-12-05 22:10", tz="UTC")
    assert airport["air_temp_c"] == 21.2 and airport["cloud_oktas"] == 0 and airport["rh_pct"] == 65
    assert pd.isna(df.set_index("bom_id").loc["070339", "cloud_oktas"])
    assert df["cloud_oktas"].dtype == "float64"


def test_station_ids_from_yaml_names():
    assert bom.station_ids(["bom_070339", "bom_070351", "other"]) == ["070339", "070351"]
