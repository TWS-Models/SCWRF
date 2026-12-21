"""Fast, dependency-light tests for the SCWRF radar converter helpers."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).parents[1] / "scripts" / "make_radar_observations.py"
SPEC = importlib.util.spec_from_file_location("make_radar_observations", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ConverterHelperTests(unittest.TestCase):
    def test_parse_cycle_is_utc(self):
        value = MODULE.parse_cycle("2026122100")
        self.assertEqual(value.strftime("%Y%m%d%H"), "2026122100")
        self.assertEqual(value.utcoffset().total_seconds(), 0)

    def test_scan_time_from_nexrad_filename(self):
        value = MODULE.scan_time_from_name("KSOX20261221_000123_V06")
        self.assertEqual(value.strftime("%Y%m%d_%H%M%S"), "20261221_000123")
        self.assertEqual(value.utcoffset().total_seconds(), 0)

    def test_parse_cycle_rejects_bad_input(self):
        with self.assertRaises(Exception):
            MODULE.parse_cycle("2026-12-21T00")

    def test_output_structure_validator(self):
        sample = (
            "TOTAL NUMBER =  1\n"
            "#-----------------#\n"
            "RADAR  KSOX         -117.000    33.000     900.0  2026-12-21_00:00:00     1    1\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ob.radar"
            path.write_text(sample, encoding="ascii")
            result = MODULE.validate_output(path, 1)
            self.assertEqual(result["radars"], 1)
            self.assertEqual(result["radar_headers"], 1)


if __name__ == "__main__":
    unittest.main()
