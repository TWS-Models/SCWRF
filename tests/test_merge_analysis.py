import importlib.util
import tempfile
import unittest
from pathlib import Path

try:
    from netCDF4 import Dataset
except ImportError:
    Dataset = None


@unittest.skipIf(Dataset is None, "netCDF4 is not installed")
class MergeAnalysisTests(unittest.TestCase):
    def test_updates_analysis_fields_and_keeps_aerosols(self):
        spec = importlib.util.spec_from_file_location(
            "merge_analysis", Path(__file__).parents[1] / "scripts/merge_analysis.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "analysis", Path(tmp) / "wrfinput"
            for path, value, names in ((src, 2.0, ("U", "V", "T", "QVAPOR")),
                                       (dst, 1.0, ("U", "V", "T", "QVAPOR", "QNWFA"))):
                with Dataset(path, "w", format="NETCDF3_64BIT_OFFSET") as ds:
                    ds.createDimension("x", 3)
                    for name in names:
                        ds.createVariable(name, "f4", ("x",))[:] = value
            self.assertEqual(module.merge(src, dst), 4)
            with Dataset(dst) as ds:
                self.assertEqual(ds["T"][0], 2.0)
                self.assertEqual(ds["QNWFA"][0], 1.0)


if __name__ == "__main__":
    unittest.main()
