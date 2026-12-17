"""Build-only compaction for the Python sources in Factory Lab's zipapp.

Use the original token text, including every byte inside string literals.
Keep physical source lines for tracebacks. Never execute the input module.
"""

import ast
from io import StringIO
import re
import token
import tokenize
import zlib


# Only these bundled modules were checked for consumers of their docstrings.
# Keep documentation in other sources and whenever a module inspects docs.
_RUNTIME = frozenset(
    "advisory.py wear.py trial.py health.py health_model.py maintenance.py maintenance_store.py studio_care.py "
    "camera.py engine.py journal.py orders.py planner.py plant.py plant_ops.py "
    "replay.py server.py studio.py telemetry.py twin.py vision.py".split()
)
_NOTICE = re.compile(
    r"copyright|copyleft|spdx|licen[cs]e|all rights reserved|©|\(c\)\s*\d{4}|저작권|라이선스",
    re.I,
)
_DOC_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _drop_docs(tree, name, source):
    """Mark standalone unused docstrings and remove only those nodes from the reference AST."""
    removed = set()
    if name not in _RUNTIME or re.search(r"\b(?:getdoc|pydoc)\b|\bhelp\s*\(", source):
        return removed
    # These CLIs read the module docstring. Other uses of __doc__ are opaque.
    uses = source.count("__doc__")
    if uses and (
        name not in {"server.py", "replay.py"}
        or uses != source.count("argparse.ArgumentParser(description=__doc__)")
    ):
        return removed
    for node in ast.walk(tree):
        if not isinstance(node, _DOC_OWNERS) or len(node.body) < 2:
            continue
        if isinstance(node, ast.Module) and uses:
            continue
        if ast.get_docstring(node, clean=False) is None:
            continue
        first, following = node.body[:2]
        # Don't create an empty suite, turn a second string into a docstring,
        # or erase code sharing a line with the documentation.
        if first.end_lineno >= following.lineno or (
            isinstance(following, ast.Expr)
            and isinstance(following.value, ast.Constant)
        ):
            continue
        del node.body[0]
        removed.update(range(first.lineno, first.end_lineno + 1))
    return removed


def _tokens(source):
    """Treat interpolated strings as opaque on both sides of Python 3.12."""
    nesting = 0
    for part in tokenize.generate_tokens(StringIO(source).readline):
        kind = token.tok_name[part.type]
        if kind in ("FSTRING_START", "TSTRING_START"):
            if not nesting:
                opening = part
            nesting += 1
        elif kind in ("FSTRING_END", "TSTRING_END"):
            nesting -= 1
            if not nesting:
                yield opening._replace(type=token.STRING, end=part.end)
        elif not nesting:
            yield part


def _gap(left, right):
    # Preserve word boundaries, numeric attribute access and separate operators.
    if token.OP not in (left.type, right.type):
        return " "
    if left.type == token.NUMBER and right.string.startswith("."):
        return " "
    if left.string + right.string in token.EXACT_TOKEN_TYPES:
        return " "
    return ""


def _candidates(source, removed):
    lines = source.split("\n")
    indent = {}
    gaps = {}
    depth = literal_end = 0
    last = None
    for part in _tokens(source):
        if part.type == token.INDENT:
            depth += 1
            continue
        if part.type == token.DEDENT:
            depth -= 1
            continue
        if part.type in (tokenize.NL, token.NEWLINE, token.ENDMARKER):
            continue
        row, start = part.start
        if row in removed or row <= literal_end:
            continue
        if part.type == token.COMMENT:
            if not (
                (row <= 2 and ("coding" in part.string or part.string.startswith("#!")))
                or re.match(r"#\s*type\s*:", part.string)
            ):
                lines[row - 1] = lines[row - 1][:start].rstrip(" \t")
            continue
        if last is None or last.start[0] != row:
            indent[row] = (start, " " * depth)
        elif start > last.end[1]:
            gaps.setdefault(row, []).append((last.end[1], start, _gap(last, part)))
        if part.end[0] > row:
            literal_end = part.end[0]
        last = part

    for n in removed:
        lines[n - 1] = ""
    plain = lines.copy()
    for row, (start, prefix) in indent.items():
        line = lines[row - 1]
        plain[row - 1] = prefix + line[start:]
        # Apply replacements from the right so earlier source offsets remain valid.
        for left, right, gap in reversed(gaps.get(row, ())):
            line = line[:left] + gap + line[right:]
        lines[row - 1] = prefix + line[start:]
    yield "\n".join(plain).encode()
    yield "\n".join(lines).encode()


def _deflated_size(data):
    compressor = zlib.compressobj(9, wbits=-15)
    return len(compressor.compress(data)) + len(compressor.flush())


def _signature(tree):
    lines = [
        (x.lineno, x.end_lineno) for x in ast.walk(tree) if hasattr(x, "end_lineno")
    ]
    return ast.dump(tree), lines


def compact(name, data):
    """Return the smallest verified raw-DEFLATE variant, falling back to the input bytes."""
    if (
        not name.endswith(".py")
        or b"\r" in data
        or _NOTICE.search(data.decode("utf-8", "replace"))
    ):
        return data
    try:
        source = data.decode("utf-8")
        tree = ast.parse(data, name, type_comments=True)
        removed = _drop_docs(tree, name, source)
        signature = _signature(tree)
        candidates = sorted(
            {data, *_candidates(source, removed)},
            key=lambda b: (_deflated_size(b), len(b), b),
        )
    except (SyntaxError, UnicodeError, tokenize.TokenError, ValueError):
        return data
    for candidate in candidates:
        if candidate == data:
            break
        try:
            if _signature(ast.parse(candidate, name, type_comments=True)) == signature:
                compile(candidate, name, "exec", dont_inherit=True)
                return candidate
        except (SyntaxError, ValueError):
            continue
    return data
