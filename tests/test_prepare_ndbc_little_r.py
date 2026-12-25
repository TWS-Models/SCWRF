import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "prepare_ndbc_little_r", Path(__file__).parents[1] / "scripts" / "prepare_ndbc_little_r.py"
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def sample():
    return {
        "source": "NDBC", "platform_type": "buoy_or_cman", "station": "46025",
        "latitude": 33.76, "longitude": -119.05, "time": "2026-12-24T18:00:00Z",
        "air_temperature_K": 291.15, "dewpoint_K": 284.15,
        "wind_direction_deg": 270.0, "wind_speed_ms": 5.2,
        "sea_level_pressure_hPa": 1013.2,
    }


def test_little_r_record_widths_and_buoy_type():
    obs = sample()
    h = module.header(obs)
    d = module.data_line(obs)
    assert len(h) == 620
    assert "FM-18 BUOY" in h
    assert "NOAA NDBC" in h
    # OBSPROC uses the Unix time and Julian day fields for time-window filtering.
    assert int(h[300:310]) == 1798135200
    assert int(h[310:320]) == 358
    assert h[320:340].strip() == "20261224180000"
    assert len(d) == 200
    assert " 101320.00000" in h


def test_convert_emits_four_little_r_lines_per_buoy():
    output = module.convert([sample()])
    lines = output.splitlines()
    assert len(lines) == 4
    assert len(lines[0]) == 620
    assert len(lines[1]) == 200
