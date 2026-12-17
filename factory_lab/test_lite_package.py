"""Verify the portable bundle without writing any artifacts into the checkout."""

import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

from build_lite import build
from server import FILES


ROOT = Path(__file__).resolve().parent


class LitePackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.directory = Path(temp.name)
        cls.bundle = cls.directory / "factory-lab.pyz"
        cls.source = cls.directory / "source.pyz"
        build(cls.bundle)
        build(cls.source, source=True)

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
            "advisory.py", "wear.py", "trial.py", "health.py", "health_model.py",
            "maintenance.py", "maintenance_store.py", "studio_care.py", "industrial/evidence.json",
            "benchmarks/policies.json",
        }
        expected.update(f"static/{name}" for name, mime in FILES.values())
        with zipfile.ZipFile(self.source) as archive:
            self.assertEqual(archive.namelist(), sorted(expected))
            for name in expected - {"__main__.py"}:
                source = ROOT.parent / name if name == "LICENSE" else ROOT / name
                self.assertEqual(archive.read(name), source.read_bytes().replace(b"\r\n", b"\n"), name)
                self.assertNotIn(b"\r\n", archive.read(name), name)
        with zipfile.ZipFile(self.bundle) as archive, zipfile.ZipFile(self.source) as debug:
            self.assertEqual(archive.namelist(), sorted(expected))
            for name in expected:
                self.assertTrue(archive.read(name))
                if name.endswith(".json"):
                    self.assertEqual(json.loads(archive.read(name)), json.loads(debug.read(name)))
            for name in ("LICENSE", "__main__.py"):
                self.assertEqual(archive.read(name), debug.read(name))
            self.assertLess(self.bundle.stat().st_size, self.source.stat().st_size)

    def test_deflate_writer_is_standard_even_without_optional_tools_installed(self):
        import zlib
        from types import SimpleNamespace

        def compress(data, *, numiterations):
            return zlib.compress(data, 9)

        path = self.directory / "deflate.pyz"
        with patch.dict(sys.modules, {"zopfli.zlib": SimpleNamespace(compress=compress)}):
            build(path, zopfli=True)
        with zipfile.ZipFile(path) as packed, zipfile.ZipFile(self.bundle) as standard:
            self.assertEqual(packed.namelist(), standard.namelist())
            for name in packed.namelist():
                self.assertEqual(packed.read(name), standard.read(name))
        self.assertIn(b"--mes", self.run_python(path, "--help").stdout)

    def test_offline_twin_is_opt_in_and_self_contained(self):
        from build_lite import TWIN_SOURCES
        full = self.directory / "twin.pyz"
        build(full, twin=True)
        with zipfile.ZipFile(full) as twin, zipfile.ZipFile(self.bundle) as lite:
            self.assertEqual(set(twin.namelist()) - set(lite.namelist()), set(TWIN_SOURCES))
            self.assertFalse(set(lite.namelist()).intersection(TWIN_SOURCES))
            self.assertIsNone(twin.testzip())
        script = """
import sys
sys.path.insert(0, sys.argv[1])
import server
active = sys.argv[2] == '1'
assert (server.twin is not None) == active
for name in ('index.html', 'studio.html', 'maintenance.html'):
    content = server.asset(name, False, 0)[0]
    assert (b'/twin.js' in content) == active
    assert (b'/twin-studio.js' in content) == (active and name == 'studio.html')
    assert b'/twin-gl.js' not in content and b'/twin-export.js' not in content
if active:
    for name, _ in server.TWIN_FILES.values():
        assert server.asset(name, False, 0)[0]
"""
        self.run_python("-c", script, self.bundle, "0")
        self.run_python("-c", script, full, "1")

    def test_grouped_assets_match_separate_files_in_both_apps(self):
        for twin in (False, True):
            plain = self.directory / "separate.pyz"
            grouped = self.directory / "grouped.pyz"
            build(plain, twin=twin)
            build(grouped, twin=twin, pack_web=True)
            self.assertLess(grouped.stat().st_size, plain.stat().st_size)
            script = """
import sys, zipfile
sys.path.insert(0, sys.argv[1])
from server import resource, asset, _web_index
with zipfile.ZipFile(sys.argv[2]) as separate:
    assert set(_web_index()) == {k for k in separate.namelist() if k.startswith('static/') or k.endswith('.json')}
    for name in _web_index():
        assert separate.read(name) == resource(name), name
    assert (b'/twin.js' in asset('studio.html', False, 0)[0]) == ('twin.py' in separate.namelist())
"""
            self.run_python("-c", script, grouped, plain)
            with zipfile.ZipFile(grouped) as packed:
                self.assertLessEqual(max(item.file_size for item in packed.infolist()
                                         if item.filename.startswith("static/")), 80 * 1024)
            with self.assertRaises(ValueError):
                build(grouped, pack_web=True, source=True)

    def test_failed_optimization_leaves_existing_artifact_untouched(self):
        output = self.directory / "last-good.pyz"
        output.write_bytes(self.bundle.read_bytes())
        with self.assertRaises(ValueError):
            build(output, esbuild=self.directory / "missing")
        self.assertEqual(output.read_bytes(), self.bundle.read_bytes())
        with self.assertRaises(ValueError):
            build(ROOT / "compact_python.py")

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
from maintenance_store import MaintenanceStore
from maintenance import Desk
store = MaintenanceStore()
desk = Desk(store)
desk.control(dict(action="start", version=0, mode="guide"))
trial = desk.control(dict(action="advance", version=1, seconds=275))["experiment"]
assert trial["active"][0]["evidence"]["source"] == "forecast"
assert json.loads(resource("benchmarks/policies.json"))["orders"] == 300
assert len(json.loads(resource("industrial/evidence.json"))["studies"]) >= 3
store.close()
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
