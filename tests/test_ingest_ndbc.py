import datetime as dt
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "ingest_ndbc_obs", Path(__file__).parents[1] / "scripts" / "ingest_ndbc_obs.py"
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_station_table_domain_filter():
    rows = """<?xml version="1.0"?>
    <stations>
      <station id="46025" lat="33.760" lon="-119.050" met="y"/>
      <station id="44013" lat="42.346" lon="-70.000" met="y"/>
      <station id="46026" lat="33.0" lon="-118.0" met="n"/>
    </stations>"""
    stations = module.stations_in_domain(rows, (31.5, 36.5, -122.0, -113.5))
    assert stations == {"46025": (33.76, -119.05)}

def test_parse_ndbc_realtime_report_and_qc():
    cycle = dt.datetime(2026, 12, 24, 18, tzinfo=dt.timezone.utc)
    text = """#YY MM DD hh mm WDIR WSPD GST WVHT DPD APD MWD PRES ATMP WTMP DEWP VIS TIDE
26 12 24 18 00 270 5.2 6.0 1.2 8.0 5.0 250 1013.2 18.0 19.0 14.0 MM MM MM
26 12 24 17 00 270 999 999 1.0 8.0 5.0 250 1012.0 18.0 19.0 14.0 MM MM MM
"""
    rows = module.parse_station("46025", 33.76, -119.05, text, cycle, 60)
    assert len(rows) == 2
    first = rows[0]
    assert first["source"] == "NDBC"
    assert first["air_temperature_K"] == 291.15
    assert first["wind_speed_ms"] == 5.2
    assert first["sea_level_pressure_hPa"] == 1013.2
    assert first["assimilation_status"] == "ingested_not_yet_assimilated"
    assert rows[1]["wind_speed_ms"] is None

def test_parse_four_digit_year_and_keep_nearest():
    cycle = dt.datetime(2026, 12, 30, 0, tzinfo=dt.timezone.utc)
    text = """#YY  MM DD hh mm WDIR WSPD PRES ATMP DEWP
#yr  mo dy hr mn degT m/s hPa degC degC
2026 12 30 00 30 270 7.0 1015.0 15.0 10.0
2026 12 30 00 00 270 5.0 1015.0 15.0 10.0
"""
    rows = module.parse_station("46025", 33.7, -119.0, text, cycle, 60)
    assert len(rows) == 2
    assert module.nearest_report(rows, cycle)[0]["wind_speed_ms"] == 5.0
