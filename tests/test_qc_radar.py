import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qc_radar import radar_files


class RadarFileDiscoveryTests(unittest.TestCase):
    def test_finds_nexrad_archive_without_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = root / "KSOX20261221_001500_V06"
            expected.write_bytes(b"test")
            self.assertEqual(radar_files(root), [expected])

    def test_ignores_manifest_and_partial_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text("{}")
            (root / "KSOX20261221_001500_V06.part").write_bytes(b"x")
            self.assertEqual(radar_files(root), [])

    def test_finds_gzip_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = root / "KSOX20261221_001500_V06.gz"
            expected.write_bytes(b"test")
            self.assertEqual(radar_files(root), [expected])


if __name__ == "__main__":
    unittest.main()
