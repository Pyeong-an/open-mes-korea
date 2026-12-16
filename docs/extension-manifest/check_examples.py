"""Check the proposed contract without starting the MES or connecting to a device."""

import json
import unittest
from itertools import product
from pathlib import Path

from jsonschema import Draft202012Validator


def load(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8"))


schema = load("v1.schema.json")
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema)
ingest = load("ext_ingest.json")


class ManifestTests(unittest.TestCase):
    def test_device_example(self):
        validator.validate(ingest)
        settings = Draft202012Validator(ingest["config_schema"])
        settings.validate({"enabled": False})
        self.assertFalse(settings.is_valid({"enabled": "false"}))
        self.assertFalse(settings.is_valid({"unknown": True}))

    def test_required_fields(self):
        for field in ingest:
            with self.subTest(missing=field):
                incomplete = ingest.copy()
                del incomplete[field]
                self.assertFalse(validator.is_valid(incomplete))

    def test_controlled_changes_need_both_guarantees(self):
        for action in ["lot:write", "production:write"]:
            for approved, audited in product([False, True], repeat=2):
                with self.subTest(action=action, approval=approved, audit=audited):
                    proposal = dict(
                        ingest,
                        permissions=[*ingest["permissions"], action],
                        approval={"human_required": approved},
                        audit={"required": audited},
                    )
                    self.assertEqual(validator.is_valid(proposal), approved and audited)

    def test_controls_require_explicit_booleans(self):
        for key, flag in [("approval", "human_required"), ("audit", "required")]:
            for value in [{}, {flag: "true"}, {flag: 1}, {flag: None}]:
                with self.subTest(key=key, value=value):
                    self.assertFalse(validator.is_valid({**ingest, key: value}))

    def test_interface_and_version(self):
        subscription = {"events": ["operation.started"], "apis": []}
        validator.validate(dict(ingest, version="1.2.3-rc.1+build.5", subscribes=subscription))

    def test_invalid_declarations(self):
        for change in [
            {"schema_version": 2},
            {"id": "Ext Ingest"},
            {"version": "0.01.0"},
            {"version": "1.0.0-01"},
            {"compatibility": {"core": "latest"}},
            {"permissions": ["unknown:write"]},
            {"permissions": ["equipment:read"] * 2},
            {"subscribes": {"events": ["operation.started"]}},
            {"subscribes": {"events": ["operation.started"] * 2, "apis": []}},
            {"provides": {"events": [], "apis": [""]}},
            {"config_schema": dict(ingest["config_schema"], properties={"x": {"type": "typo"}})},
            {"locales": {"en": ingest["locales"]["en"]}},
            {"locales": {"ko": ingest["locales"]["ko"], "en\n": ingest["locales"]["en"]}},
            {"private_tables": ["production_results"]},
        ]:
            with self.subTest(change=change):
                self.assertFalse(validator.is_valid(dict(ingest, **change)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
