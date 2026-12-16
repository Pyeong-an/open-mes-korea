"""Bounded playback with original row references. No external network needed."""

import json
from hashlib import sha256
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import replay


class ReplayTests(unittest.TestCase):
    def test_only_http_transfers_ownership_of_input_text(self):
        command = {"action": "parse", "csv": replay.sample()}
        expected = replay.execute(command)
        self.assertIn("csv", command)
        actual = replay.execute(command, stream=True, consume_csv=True)
        self.assertEqual(command, {"action": "parse"})
        self.assertEqual(actual, expected)
        with self.assertRaises(ValueError):
            replay.execute(command, consume_csv=True)

    def test_only_pinned_exact_csv_gets_a_source_badge(self):
        text = replay.sample().replace("PO-01", "PO-41")
        with patch.dict(replay.SCENARIOS, {"known": sha256(text.encode()).hexdigest()}):
            known = replay.parse(text)
            self.assertEqual(known["scenario"], "known")
            self.assertIn("unexpected", known["summary"]["flags"])
            altered = replay.parse(text + "\n")
            self.assertIsNone(altered["scenario"])
            self.assertNotIn("unexpected", altered["summary"]["flags"])

    def test_sample_does_not_hide_suspicious_rows(self):
        data = replay.execute({"action": "sample"})
        rows, info = data["events"], data["summary"]
        self.assertTrue(data["synthetic"])
        self.assertEqual(len(rows), 40)
        self.assertEqual(info["duration_ms"], 75000)
        self.assertEqual(sorted(r["source"] for r in rows), list(range(2, 42)))
        self.assertEqual(
            info["flags"], dict(reversed=8, test=5, duplicate=1, noEntry=1)
        )
        self.assertEqual(info["review"], 14)
        self.assertEqual(replay.parse("\ufeff" + replay.sample())["events"], rows)
        json.dumps(data, allow_nan=False)

    def test_offsets_stable_ties_zero_and_missing_pair(self):
        csv = (
            ",".join(replay.FIELDS)
            + """
A,W,1,WS-01,Entry,,2025-01-07 08:00:01.69+01,X
A,W,0,WS-01,Generation,,2025-01-07 07:00:00Z,X
A,W,1,WS-01,Entry,,2025-01-07 07:00:01.690000+00:00,X
"""
        )
        data = replay.execute({"action": "parse", "csv": csv})
        self.assertFalse(data["synthetic"])
        rows = data["events"]
        self.assertEqual([r["source"] for r in rows], [3, 2, 4])
        self.assertEqual([r["ms"] for r in rows], [0, 1690, 1690])
        self.assertCountEqual(rows[0]["flags"], ["reversed", "zero"])
        self.assertEqual(rows[1]["flags"], ["noExit"])
        self.assertEqual(rows[2]["flags"], ["repeat"])

    def test_refuse_invalid_input(self):
        src = replay.sample()
        for value in [
            None,
            2,
            [],
            {},
            "a" * 655361,
            src.splitlines()[0],
            "wrong",
            src.replace("Entry", "Stop"),
            src.replace(",1,", ",-1,"),
            src.replace("+09", "+09:65"),
            src.replace("+09", ""),
            src + '\n"',
            src.replace("W00", "a" * 129),
            src.replace("W00", "a\0"),
            src + 6000 * ("\n" + src.splitlines()[1]),
        ]:
            with self.assertRaises(ValueError):
                replay.execute({"action": "parse", "csv": value})
        for command in [{}, {"action": "download"}, "parse", None]:
            with self.assertRaises(ValueError):
                replay.execute(command)

    def test_reject_unverified_download_and_never_replace_existing_file(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("replay.urlopen") as request,
        ):
            request.return_value.__enter__.return_value.read.return_value = b"incorrect"
            with self.assertRaises(ValueError):
                replay.fetch(Path(folder))
            self.assertFalse(list(Path(folder).iterdir()))
            existing = Path(folder, "scenario_01_data_raw.csv")
            existing.write_text("original")
            with self.assertRaises(ValueError):
                replay.fetch(Path(folder))
            self.assertEqual(existing.read_text(), "original")
            request.assert_called_once()
