"""Check Python zipapp compaction independently of the optimizer's choice."""

import ast
import io
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

if __package__:
    from . import compact_python as pack
    from .build_lite import SOURCES
else:
    import compact_python as pack
    from build_lite import SOURCES


ROOT = Path(__file__).resolve().parent


def _without_docs(tree):
    """Allow only the omission of actual documentation strings."""
    owners = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for node in ast.walk(tree):
        if (
            isinstance(node, owners)
            and ast.get_docstring(node, clean=False) is not None
        ):
            del node.body[0]
    return ast.dump(tree), [
        (n.lineno, n.end_lineno) for n in ast.walk(tree) if hasattr(n, "lineno")
    ]


def _zip_size(data):
    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as z:
        z.writestr("source.py", data)
        return z.getinfo("source.py").compress_size


class CompactPythonTests(unittest.TestCase):
    def test_bundled_code_and_traceback_lines_are_preserved_and_deflate_shrinks(self):
        total = saved = 0
        for name in SOURCES:
            if not name.endswith(".py"):
                continue
            with self.subTest(module=name):
                original = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
                result = pack.compact(name, original)
                before = ast.parse(original, type_comments=True)
                after = ast.parse(result, type_comments=True)
                if name in {"server.py", "replay.py"}:
                    self.assertEqual(
                        ast.get_docstring(before), ast.get_docstring(after)
                    )
                self.assertEqual(_without_docs(before), _without_docs(after))
                self.assertEqual(original.count(b"\n"), result.count(b"\n"))
                old_size, new_size = _zip_size(original), _zip_size(result)
                self.assertLessEqual(new_size, old_size)
                total += old_size
                saved += old_size - new_size
        self.assertGreater(saved, total // 10)

    def test_korean_debug_fstring_multiline_literals_and_type_comments(self):
        original = '''"""Documentation line
for the standalone fixture."""
# A removable note about the function below.
def report(수량: int):
    """Another removable note."""
    sql = """  select   '# inside a string'
        from logs
        where x = 1   """
    text = f"{수량 = !r:>4}"     # debugger spelling matters
    return (text, sql, 1 .real,
            "one " "two")  # type: ignore[return-value]
'''.encode()
        result = pack.compact("engine.py", original)
        self.assertLess(len(result), len(original))
        self.assertEqual(result, pack.compact("engine.py", original))
        self.assertIn(b"# type: ignore[return-value]", result)
        for code in (original, result):
            scope = {}
            exec(compile(code, "engine.py", "exec"), scope)
            self.assertEqual(
                scope["report"](7),
                (
                    "수량 =    7",
                    "  select   '# inside a string'\n        from logs\n        where x = 1   ",
                    1,
                    "one two",
                ),
            )

    def test_doc_access_and_suites_never_lose_their_only_statement(self):
        source = b'"""module help"""\ndef f():\n    """read this"""\n    return 4\nx = f.__doc__\n'
        out = pack.compact("engine.py", source)
        self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(out)))
        only = b'class Foo:\n    """the only statement"""\n'
        self.assertEqual(
            ast.dump(ast.parse(only)),
            ast.dump(ast.parse(pack.compact("engine.py", only))),
        )
        unknown = b'"""Public module"""\nanswer = 42\n'
        self.assertEqual(
            ast.get_docstring(ast.parse(pack.compact("external.py", unknown))),
            "Public module",
        )

    def test_legal_notices_and_non_python_files_remain_verbatim(self):
        for notice in (
            "# SPDX-License-Identifier: MIT",
            "# Copyright 2027",
            '"""© author"""',
            "# (C) 2026 owner",
        ):
            source = (notice + "\nanswer = 42  # text\n").encode()
            self.assertEqual(pack.compact("engine.py", source), source)
        self.assertEqual(pack.compact("LICENSE", b"# text\n"), b"# text\n")

    def test_smaller_but_incorrect_rewrite_is_rejected(self):
        source = b"value = 111  # Do not discard the value\n"
        for candidate in (b"value=1\n", b"\nvalue=111\n", b"if\n"):
            with patch.object(pack, "_candidates", return_value=[candidate]):
                self.assertEqual(pack.compact("engine.py", source), source)
