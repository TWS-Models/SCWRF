import importlib.util
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:          # some workflows run the tests without numpy
    np = None


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


h = load("mrms_heating") if np else None


@unittest.skipIf(np is None, "numpy not installed")
class MrmsHeatingTest(unittest.TestCase):
    def test_heating_rules(self):
        #        no coverage, no echo, warm weak, warm strong, cold weak, too low
        dbz = np.array([-999.0, -99.0, 20.0, 40.0, 20.0, 40.0])
        temp = np.array([280.0, 280.0, 285.0, 285.0, 260.0, 285.0])
        agl = np.array([3000.0, 3000.0, 3000.0, 3000.0, 3000.0, 500.0])
        out = h.heating(dbz, np.full(6, 70000.0), temp, agl)
        assert out[0] == h.NO_COVERAGE
        assert out[1] == out[2] == out[5] == 0
        assert 0 < out[4] < out[3] <= 0.01
        self.assertAlmostEqual(float(out[3]), 0.00261, delta=0.00005)  # by hand: 40 dBZ, 700 hPa


    def test_levels_keep_sentinels_and_interpolate(self):
        mrms = {"lat": np.array([35.0, 34.0]), "lon": np.array([-118.0, -117.0]),
                "height": np.array([1000.0, 2000.0]),
                "dbz": np.array([[[30.0, -999], [-99, 30]], [[40.0, -999], [-99, 40]]])}
        lat = np.array([[35.0, 35.0], [34.0, 20.0]])
        lon = np.array([[-118.0, -117.0], [-118.0, -117.0]])
        out = h.on_model_levels(mrms, lat, lon, np.full((1, 2, 2), 1500.0))
        assert out[0].tolist() == [[35.0, -999.0], [-99.0, -999.0]]


    def test_namelist(self):
        text = load("radar_dfi_namelist").enable("&dynamics\n w_damping = 1,\n/\n", "2026122500")
        assert "use_theta_m = 0," in text and "dfi_radar = 1," in text
        assert "dfi_bckstop_day = 24," in text and "dfi_bckstop_minute = 40," in text
        assert "dfi_fwdstop_minute = 10," in text
