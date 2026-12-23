"""Find where client code uses a changed path, parameter or field, and rewrite it.

Python is read with the tokenizer (string literals, attribute access, keyword
arguments, annotations), TypeScript/JavaScript with targeted patterns (quoted
keys, property access, interface fields and object keys). Edits for all changes
are computed on the original text and applied at once, so chained renames
(a → b, b → c) cannot cascade.
"""

from __future__ import annotations

import ast
import fnmatch
import io
import os
import re
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

from .diff import Change, _segments

LANG = {".py": "py", ".pyi": "py", ".ts": "ts", ".tsx": "ts", ".js": "ts", ".jsx": "ts", ".mjs": "ts", ".cjs": "ts"}
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "dist",
    "build",
    "__pycache__",
    ".specdrift",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".tox",
    ".next",
    "coverage",
}
PLACEHOLDER = r"(?:\{[^{}]*\}|\$\{[^{}]*\}|%[sdr]|:[A-Za-z_]\w*|<[^<>]+>)"
QUOTE_END = r"""(?=["'`?#])"""


@dataclass
class Edit:
    file: str
    start: int
    end: int
    new: str
    line: int
    change: int  # index into the change list


@dataclass
class Usage:
    file: str
    line: int
    text: str


@dataclass
class Plan:
    edits: list[Edit] = field(default_factory=list)
    usages: dict[int, list[Usage]] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)  # path -> original text

    def edits_for(self, i: int) -> list[Edit]:
        return [e for e in self.edits if e.change == i]


def source_files(root: str, exclude: tuple[str, ...] = ()) -> dict[str, str]:
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith("."))
        for f in sorted(files):
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root).replace("\\", "/")
            if Path(f).suffix in LANG and not any(fnmatch.fnmatch(rel, g) for g in exclude):
                try:
                    out[rel] = Path(p).read_text(encoding="utf8")
                except (UnicodeDecodeError, OSError):
                    continue
    return out


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _line_text(text: str, line: int) -> str:
    return text.splitlines()[line - 1].strip() if line - 1 < len(text.splitlines()) else ""


# ------------------------------------------------------------------ paths
def path_pattern(path: str) -> re.Pattern[str]:
    segs = _segments(path)
    parts = []
    for i, s in enumerate(segs):
        parts.append(f"(?P<p{i}>{PLACEHOLDER})" if s.startswith("{") else f"(?P<s{i}>{re.escape(s)})")
    full = "/" + "/".join(parts) + QUOTE_END
    # "/payments/" + payment_id : literal prefix ending in a slash, closed by the string
    k = len(segs)
    while k > 0 and segs[k - 1].startswith("{"):
        k -= 1
    alts = [full]
    if 0 < k < len(segs):
        alts.append("/" + "/".join(parts[:k]).replace("?P<", "?P<x") + r"/(?=[\"'`])")
    return re.compile("|".join(f"(?:{a})" for a in alts))


def path_edits(text: str, old: str, new: str) -> list[tuple[int, int, str]]:
    old_s, new_s = _segments(old), _segments(new)
    out = []
    for m in path_pattern(old).finditer(text):
        for i, (a, b) in enumerate(zip(old_s, new_s, strict=False)):
            for g in (f"s{i}", f"xs{i}"):
                if g in m.re.groupindex and m.group(g) is not None and a != b:
                    out.append((m.start(g), m.end(g), b))
    return out


def path_usages(text: str, path: str) -> list[int]:
    return [m.start() for m in path_pattern(path).finditer(text)]


# ------------------------------------------------------------------ names (fields, params)
def _py_tokens(text: str) -> list[tokenize.TokenInfo]:
    try:
        return list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []


def _offsets(text: str) -> list[int]:
    acc, out = 0, [0]
    for line in text.splitlines(keepends=True):
        acc += len(line)
        out.append(acc)
    return out


def py_name_spans(text: str, name: str, strings_only: bool = False) -> list[tuple[int, int]]:
    toks = _py_tokens(text)
    starts = _offsets(text)
    off = lambda pos: starts[pos[0] - 1] + pos[1]  # noqa: E731
    spans: list[tuple[int, int]] = []
    depth = 0
    sig = [t for t in toks if t.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT)]
    for i, t in enumerate(sig):
        if t.type == tokenize.OP and t.string in "([{":
            depth += 1
        elif t.type == tokenize.OP and t.string in ")]}":
            depth -= 1
        if t.type == tokenize.STRING:
            body = t.string
            prefix = re.match(r"^[A-Za-z]*", body).group(0).lower()  # type: ignore[union-attr]
            if "f" in prefix:  # Python < 3.12: whole f-string is one token; look for ["name"] inside
                for m in re.finditer(r"""(?<=[\[(,\s])(["'])""" + re.escape(name) + r"\1", body):
                    s = off(t.start) + m.start() + 1
                    spans.append((s, s + len(name)))
                continue
            try:
                value = ast.literal_eval(body)
            except (ValueError, SyntaxError):
                continue
            if value == name:
                q = len(prefix) + (3 if body[len(prefix) : len(prefix) + 3] in ('"""', "'''") else 1)
                spans.append((off(t.start) + q, off(t.end) - q))
        elif getattr(tokenize, "FSTRING_MIDDLE", None) == t.type:
            continue
        elif t.type == tokenize.NAME and t.string == name and not strings_only:
            prev = sig[i - 1] if i else None
            nxt = sig[i + 1] if i + 1 < len(sig) else None
            attr = prev is not None and prev.string == "."
            kwarg = nxt is not None and nxt.string == "=" and depth > 0 and prev is not None and prev.string in "(,"
            annot = (
                nxt is not None
                and nxt.string == ":"
                and depth == 0
                and (prev is None or prev.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT) or prev.start[0] != t.start[0])
            )
            if attr or kwarg or annot:
                spans.append((off(t.start), off(t.end)))
    return spans


def ts_name_spans(text: str, name: str, strings_only: bool = False) -> list[tuple[int, int]]:
    n = re.escape(name)
    pats = [rf"""(?<![\w$])(["'`])(?P<n>{n})\1"""]
    if not strings_only:
        pats += [
            rf"[\w$)\]]\??\.(?P<n>{n})\b(?!\s*\()",  # obj.name, obj?.name (not method calls)
            rf"(?m)^\s*(?:readonly\s+)?(?P<n>{n})(?=\??\s*:)",  # interface / type fields
            rf"[{{,;]\s*(?:readonly\s+)?(?P<n>{n})(?=\??\s*:)",  # object keys, one-line interfaces
        ]
    spans = set()
    for p in pats:
        for m in re.finditer(p, text):
            spans.add((m.start("n"), m.end("n")))
    return sorted(spans)


def query_spans(text: str, name: str) -> list[tuple[int, int]]:
    """?limit= / &limit= inside a URL string."""
    return [(m.start(1), m.end(1)) for m in re.finditer(rf"[?&]({re.escape(name)})=", text)]


def name_spans(lang: str, text: str, name: str, strings_only: bool = False) -> list[tuple[int, int]]:
    return (py_name_spans if lang == "py" else ts_name_spans)(text, name, strings_only)


_METHOD_WORD = re.compile(r"\b(get|post|put|patch|delete|head|options)\b", re.I)


def _sends(text: str, offset: int, methods: tuple[str, ...]) -> bool:
    """Skip a usage whose line names a different HTTP method (a GET on the same path does not send the body)."""
    if not methods:
        return True
    line = _line_text(text, _line_of(text, offset))
    named = {m.upper() for m in _METHOD_WORD.findall(line)}
    return not named or bool(named & set(methods))


# ------------------------------------------------------------------ planning
def plan(changes: list[Change], files: dict[str, str]) -> Plan:
    pl = Plan(files=dict(files))
    for i, c in enumerate(changes):
        if not c.breaking:
            continue
        for rel, text in files.items():
            lang = LANG[Path(rel).suffix]
            spans: list[tuple[int, int, str | None]] = []
            if c.kind in ("path_renamed", "operation_removed"):
                if c.auto and c.new:
                    spans = [(a, b, new) for a, b, new in path_edits(text, c.old or "", c.new)]
                else:
                    spans = [(s, s, None) for s in path_usages(text, c.old or "")]
            elif c.kind.startswith("param_"):
                if not any(path_usages(text, p) for p in c.paths):
                    continue  # parameters are only touched in files that call the endpoint
                needle = c.needle or ""
                hits = name_spans(lang, text, needle, strings_only=True) + query_spans(text, needle)
                if c.kind == "param_required_added":
                    hits = [(s, s) for p in c.paths for s in path_usages(text, p)]
                spans = [(a, b, c.new if c.auto else None) for a, b in hits]
            elif c.kind == "field_required_added":
                spans = [(s, s, None) for p in c.paths for s in path_usages(text, p) if _sends(text, s, c.methods)]
            elif c.kind.startswith(("field_", "enum_")):
                spans = [(a, b, c.new if c.auto else None) for a, b in name_spans(lang, text, c.needle or "")]
            for a, b, new in spans:
                line = _line_of(text, a)
                if new is not None:
                    pl.edits.append(Edit(rel, a, b, new, line, i))
                else:
                    pl.usages.setdefault(i, []).append(Usage(rel, line, _line_text(text, line)))
    return pl


def apply(pl: Plan, root: str) -> dict[str, str]:
    """Write the edits; returns {path: new text} for files that changed."""
    by_file: dict[str, list[Edit]] = {}
    for e in pl.edits:
        by_file.setdefault(e.file, []).append(e)
    changed = {}
    for rel, edits in by_file.items():
        text = pl.files[rel]
        edits = sorted({(e.start, e.end): e for e in edits}.values(), key=lambda e: e.start)
        out, last = [], 0
        for e in edits:
            if e.start < last:
                continue  # overlapping edit from another change; first one wins
            out.append(text[last : e.start])
            out.append(e.new)
            last = e.end
        out.append(text[last:])
        new_text = "".join(out)
        if new_text != text:
            Path(root, rel).write_text(new_text, encoding="utf8", newline="")
            changed[rel] = new_text
    return changed
