"""Build-only reductions for the lab's classic scripts and static markup."""

import os
import re
import subprocess
from pathlib import Path


ESBUILD_VERSION = "0.25.12"


def _binary(path):
    # Never search PATH, run an npm wrapper or pass user input to a shell.
    path = Path(path)
    expected = "esbuild.exe" if os.name == "nt" else "esbuild"
    if path.drive.startswith("\\\\") or path.name.lower() != expected:
        raise ValueError(f"Pass the path to a trusted local {expected} binary")
    path = path.resolve()
    if path.drive.startswith("\\\\") or path.name.lower() != expected or not path.is_file():
        raise ValueError(f"Expected a local {expected} binary, got {path}")
    return path


def _run(binary, *args, data=b""):
    try:
        return subprocess.run(
            [str(binary), *args], input=data, capture_output=True, check=True, timeout=20,
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"esbuild failed: {exc.stderr.decode('utf-8', 'replace')[:500]}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Cannot run {binary}: {exc}") from exc


def _minify(binary, kind, data):
    binary = _binary(binary)
    if _run(binary, "--version").strip() != ESBUILD_VERSION.encode():
        raise ValueError(f"Expected esbuild {ESBUILD_VERSION}")
    # Transform one asset on stdin. No imports, wrapping, tree shaking or
    # top-level renaming: the two pages share globals across classic scripts.
    # Keep CSS selectors, values and media queries in their original syntax.
    flag = "--minify" if kind == "js" else "--minify-whitespace"
    return _run(binary, f"--loader={kind}", "--charset=utf8", "--target=esnext",
                "--legal-comments=inline", flag, data=data)


def _script(data):
    # Work only on whole lines *before* the first possible multiline token.
    # Even a marker inside a comment stops the pass. Keep line breaks (ASI).
    marker = re.search(rb"\x60|/\*|\\\n|\r|\xe2\x80[\xa8\xa9]", data)
    end = data.rfind(b"\n", 0, marker.start()) + 1 if marker else len(data)
    prefix = re.sub(rb"(?m)^[ \t]+", b"", data[:end])
    if not re.search(rb"(?i)copyright|license|@preserve|spdx", prefix):
        prefix = re.sub(rb"(?m)^// [^@\n]*$", b"", prefix)
    return prefix + data[end:]


def compact(name, data, *, esbuild=None):
    """Return LF bytes. The default build needs no executable or packages."""
    if not name.startswith("static/"):
        return data
    kind = name.rsplit(".", 1)[-1]
    if kind in {"js", "css"} and esbuild is not None:
        return _minify(esbuild, kind, data)
    if kind == "js":
        return _script(data)
    if kind == "css" and b"\\\n" not in data:
        # Adjacent rules need no separator after the closing brace.
        return re.sub(rb"(?<=})\n[ \t]*(?=[.#@a-zA-Z])", b"", data)
    if name in {"static/index.html", "static/studio.html", "static/maintenance.html"}:
        # Only static shells with external scripts. Keep a newline
        # between tags, including inline elements with a visible space.
        markup = re.sub(rb'<script defer src="/[\w.-]+"></script>', b"", data)
        if re.search(rb"<(?:pre|textarea|style|xmp|script|listing|plaintext)\b", markup, re.I):
            return data
        if any(line.count(b'"') % 2 or line.count(b"'") % 2 for line in markup.splitlines()):
            return data
        return re.sub(rb"(?<=>)\n[ \t\n]+(?=<)", b"\n", data)
    return data
