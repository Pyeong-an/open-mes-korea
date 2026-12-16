"""Verify the portable bundle without writing any artifacts into the checkout."""

import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from build_lite import build
from server import FILES


ROOT = Path(__file__).resolve().parent


class LitePackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.bundle = self.directory / "factory-lab.pyz"
        build(self.bundle)

    def run_python(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-S", "-B", *args], cwd=self.directory,
            capture_output=True, check=True, timeout=15,
        )

    def test_cli_build_is_reproducible(self):
        second = self.directory / "second build" / "factory-lab.pyz"
        self.run_python(ROOT / "build_lite.py", "--output", second)
        self.assertEqual(self.bundle.read_bytes(), second.read_bytes())

    def test_only_runtime_files_are_packaged(self):
        expected = {
            "__main__.py", "LICENSE", "industrial/results.json", "engine.py", "orders.py",
            "plant.py", "server.py", "studio.py", "telemetry.py", "vision.py", "journal.py", "plant_ops.py",
            "planner.py", "replay.py", "camera.py", "industrial/metro.json", "industrial/washers.json",
            "industrial/multilight.json",
        }
        expected.update(f"static/{name}" for name, mime in FILES.values())
        with zipfile.ZipFile(self.bundle) as archive:
            self.assertEqual(archive.namelist(), sorted(expected))
            for name in expected - {"__main__.py"}:
                source = ROOT.parent / name if name == "LICENSE" else ROOT / name
                self.assertEqual(archive.read(name), source.read_bytes().replace(b"\r\n", b"\n"), name)
                self.assertNotIn(b"\r\n", archive.read(name), name)

    def test_help_without_checkout_or_site_packages(self):
        result = self.run_python(self.bundle, "--help")
        self.assertIn(b"--port", result.stdout)
        self.assertIn(b"--mes", result.stdout)

    def test_archive_serves_every_asset_and_runs_an_order(self):
        # Import using the archive on sys.path, outside this checkout.
        script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from server import ARCHIVE, FILES, Lab, resource
assert ARCHIVE
for name, mime in FILES.values():
    assert resource('static/' + name)
assert json.loads(resource('industrial/results.json'))['models']
assert json.loads(resource('industrial/metro.json'))['summary']['events']==4
washers = json.loads(resource('industrial/washers.json'))
lights = json.loads(resource('industrial/multilight.json'))
assert lights['md5']==washers['md5']
assert lights['stats']['Test']['parts']==washers['defective_parts']
assert lights['stats']['Train']['parts']==washers['supplement']['defective_parts']
assert set(lights['macro'])=={'single_501','multi_108'}
assert lights['sensitivity']['train_parts']==30
assert lights['sensitivity']['excluded_train']==['062','067']
assert washers['images']==1944 and washers['supplement']['images']==3456
for group in (washers, washers['supplement']):
    assert len(group['max_score_per_light']) == 108
    assert sum(group['rejected_parts_per_light'].values()) == group['rejected_images']
    for k, high in group['max_score_per_light'].items():
        assert (high >= 50) == (group['rejected_parts_per_light'][k] > 0)
lab = Lab()
lab.control(dict(action='start_order', run_id=lab.run_id))
for _ in range(410):
    lab.step()
assert lab.order.good == 100 and lab.order.defects == [17, 52, 88]
"""
        self.run_python("-c", script, self.bundle)


if __name__ == "__main__":
    unittest.main()
