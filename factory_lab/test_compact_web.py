"""Regression checks for the optional build-time frontend reductions."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compact_web import ESBUILD_VERSION, compact


class CompactWebTests(unittest.TestCase):
    def test_default_never_launches_tools_or_touches_other_resources(self):
        with patch("compact_web.subprocess.run") as run:
            self.assertEqual(compact("static/app.js", b"// note\n  f()\n"), b"\nf()\n")
            for name in ("server.py", "industrial/results.json", "other/app.js"):
                self.assertEqual(compact(name, b"// text\n  f()\n"), b"// text\n  f()\n")
            run.assert_not_called()

    def test_classic_script_keeps_line_breaks_and_multiline_contents(self):
        for tail in (
            b'// example: \x60\nconst a = \x60\n  // data\n  \x60;\n',
            b'const a = "A\\\n  B";\n',
            b'/*\n  // inside a block\n*/\n',
            b'// note\xe2\x80\xa8f();\n',
        ):
            data = b"  function f(){return\n  // explanation\n  2;}\n" + tail
            self.assertEqual(compact("static/app.js", data), b"function f(){return\n\n2;}\n" + tail)
        self.assertIn(b"// @license", compact("static/app.js", b"  // @license: MIT\n"))

    def test_sensitive_whitespace_survives(self):
        html = b"<b>A</b>\n   <i>B</i>"
        self.assertEqual(compact("static/index.html", html), b"<b>A</b>\n<i>B</i>")
        for opening in (b"<pre>", b"<textarea>", b"<script>", b'<div title="'):
            self.assertEqual(compact("static/studio.html", opening + html), opening + html)
        css = b'.a{content:"A\\\n  B"}\n  .b .c{color:green}'
        self.assertEqual(compact("static/ops.css", css), css)

    def test_explicit_binary_must_exist_match_pin_and_succeed(self):
        with tempfile.TemporaryDirectory() as folder, patch("compact_web.subprocess.run") as run:
            exe = Path(folder) / ("esbuild.exe" if os.name == "nt" else "esbuild")
            wrapper = exe.with_suffix(".cmd")
            wrapper.touch()
            for path in (exe, wrapper):
                with self.assertRaises(ValueError):
                    compact("static/app.js", b"f()", esbuild=path)
            run.assert_not_called()
            exe.touch()
            run.return_value.stdout = b"0.0.0\n"
            with self.assertRaisesRegex(ValueError, "Expected esbuild"):
                compact("static/app.js", b"f()", esbuild=exe)
            run.return_value.stdout = ESBUILD_VERSION.encode()
            run.side_effect = [run.return_value, subprocess.CalledProcessError(1, [], stderr=b"syntax")]
            with self.assertRaisesRegex(ValueError, "syntax"):
                compact("static/app.js", b"f(", esbuild=exe)
            self.assertEqual(run.call_args.kwargs["input"], b"f(")
            self.assertFalse(run.call_args.kwargs.get("shell"))


if __name__ == "__main__":
    unittest.main()
