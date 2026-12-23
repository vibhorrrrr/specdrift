"""Classify every difference between two specs, from a client's point of view.

A change is *breaking* if client code written against the old spec can fail
against the new one, and *auto* if specdrift can rewrite that code mechanically
(renamed paths, fields and parameters). Renames come from an explicit
``x-renamed-from`` (confidence "high") or a conservative heuristic: same type,
similar name, and the only plausible partner on both sides (confidence "medium").
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from .spec import Operation, Schema, Spec, normalise_path

# Field names so common that rewriting every occurrence in client code is unsafe:
# renames of these are reported with their locations but never rewritten.
COMMON_NAMES = {"id", "name", "type", "status", "data", "value", "key", "items", "error", "message", "code", "url", "next"}


@dataclass
class Change:
    kind: str
    breaking: bool
    auto: bool
    where: str
    old: str | None
    new: str | None
    detail: str
    confidence: str = "high"
    paths: tuple[str, ...] = field(default=())  # old paths of the operations involved (scopes param fixes)
    subject: str | None = None  # the identifier to look for in client code, when it is not `old`
    methods: tuple[str, ...] = field(default=())  # HTTP methods that carry the schema (for request-only changes)

    @property
    def needle(self) -> str | None:
        """What client code would contain: a path, a parameter or a field name."""
        return self.subject or self.old or None


T = TypeVar("T")


def _tokens(name: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return {t for t in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if t}


def similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    jac = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    return 0.5 * jac + 0.5 * difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def pair_renames(
    removed: dict[str, T], added: dict[str, T], kind_of: Callable[[T], str], renamed_from: Callable[[T], str | None], threshold: float = 0.45
) -> list[tuple[str, str, str]]:
    """Return (old, new, confidence) pairs and remove them from both dicts."""
    pairs: list[tuple[str, str, str]] = []
    for new, item in list(added.items()):
        old = renamed_from(item)
        if old and old in removed:
            pairs.append((old, new, "high"))
            removed.pop(old)
            added.pop(new)

    def best(src: str, pool: dict[str, T], src_kind: str) -> list[tuple[float, str]]:
        return sorted(((similarity(src, n), n) for n, it in pool.items() if kind_of(it) == src_kind), reverse=True)

    for old in list(removed):
        cands = [c for c in best(old, added, kind_of(removed[old])) if c[0] >= threshold]
        if not cands or (len(cands) > 1 and cands[0][0] - cands[1][0] < 0.15):
            continue
        new = cands[0][1]
        back = [c for c in best(new, removed, kind_of(added[new])) if c[0] >= threshold]
        if back and back[0][1] == old and (len(back) == 1 or back[0][0] - back[1][0] >= 0.15):
            pairs.append((old, new, "medium"))
            removed.pop(old)
            added.pop(new)
    return pairs


def _segments(path: str) -> list[str]:
    return [s for s in path.split("/") if s]


def _aligned(a: str, b: str) -> bool:
    """Path params sit in the same positions, so only literal segments changed."""
    sa, sb = _segments(normalise_path(a)), _segments(normalise_path(b))
    return len(sa) == len(sb) and all((x == "{}") == (y == "{}") for x, y in zip(sa, sb, strict=True))


def diff(old: Spec, new: Spec) -> list[Change]:
    out: list[Change] = []
    # ---------------------------------------------------------------- operations
    removed = {k: o for k, o in old.operations.items() if k not in new.operations}
    added = {k: o for k, o in new.operations.items() if k not in old.operations}
    by_id_old = {o.operation_id: k for k, o in removed.items() if o.operation_id}
    op_pairs: list[tuple[Operation, Operation, str]] = []
    for k, o in list(added.items()):
        src = None
        if o.renamed_from:
            src = next(
                (rk for rk, ro in removed.items() if ro.method == o.method and normalise_path(ro.path) == normalise_path(o.renamed_from)), None
            )
            conf = "high"
        if src is None and o.operation_id in by_id_old and by_id_old[o.operation_id] in removed:
            src, conf = by_id_old[o.operation_id], "high"
        if src is not None:
            op_pairs.append((removed.pop(src), added.pop(k), conf))
    # heuristic: same method, aligned params, similar literal segments
    rem_s = {o.path + " " + o.method: o for o in removed.values()}
    add_s = {o.path + " " + o.method: o for o in added.values()}
    shape = lambda o: o.method + "|" + re.sub(r"[^/{}]+", "x", normalise_path(o.path))  # noqa: E731
    for a, b, conf in pair_renames(rem_s, add_s, shape, lambda o: None, threshold=0.5):
        gone_op, new_op = old_ops_by(removed, a), old_ops_by(added, b)
        op_pairs.append((removed.pop(gone_op.key), added.pop(new_op.key), conf))

    paths_done: set[tuple[str, str]] = set()
    for o, n, conf in op_pairs:
        if normalise_path(o.path) != normalise_path(n.path) and (o.path, n.path) not in paths_done:
            paths_done.add((o.path, n.path))
            same_path_methods = [m.method.upper() for m, nn, _ in op_pairs if m.path == o.path and nn.path == n.path]
            out.append(
                Change(
                    "path_renamed",
                    True,
                    _aligned(o.path, n.path),
                    ", ".join(sorted(same_path_methods)),
                    o.path,
                    n.path,
                    f"Endpoint moved from `{o.path}` to `{n.path}`.",
                    conf,
                    (o.path,),
                )
            )
    for o in removed.values():
        out.append(Change("operation_removed", True, False, o.label, o.path, None, f"`{o.label}` no longer exists.", paths=(o.path,)))
    for n in added.values():
        out.append(Change("operation_added", False, False, n.label, None, n.path, f"New endpoint `{n.label}`."))

    # ---------------------------------------------------------------- parameters
    matched = [(old.operations[k], new.operations[k], "high") for k in old.operations if k in new.operations] + op_pairs
    for o, n, _ in matched:
        for loc in ("query", "header", "cookie"):
            ro = {p.name: p for (l, _), p in o.params.items() if l == loc and (loc, p.name) not in n.params}
            an = {p.name: p for (l, _), p in n.params.items() if l == loc and (loc, p.name) not in o.params}
            for a, b, conf in pair_renames(ro, an, lambda p: p.type, lambda p: p.renamed_from):
                out.append(Change("param_renamed", True, True, n.label, a, b, f"{loc} parameter `{a}` is now `{b}`.", conf, (o.path,)))
            for p in ro.values():
                out.append(Change("param_removed", True, False, n.label, p.name, None, f"{loc} parameter `{p.name}` was removed.", paths=(o.path,)))
            for p in an.values():
                if p.required:
                    out.append(
                        Change(
                            "param_required_added",
                            True,
                            False,
                            n.label,
                            None,
                            p.name,
                            f"New required {loc} parameter `{p.name}` ({p.type}).",
                            paths=(o.path,),
                        )
                    )
                else:
                    out.append(Change("param_added", False, False, n.label, None, p.name, f"New optional {loc} parameter `{p.name}`."))
        for key, p in o.params.items():
            q = n.params.get(key)
            if q is None or key[0] == "path":
                continue
            if q.type != p.type:
                out.append(
                    Change(
                        "param_type_changed",
                        True,
                        False,
                        n.label,
                        p.type,
                        q.type,
                        f"Parameter `{p.name}` changed type from {p.type} to {q.type}.",
                        paths=(o.path,),
                        subject=p.name,
                    )
                )
            if q.required and not p.required:
                out.append(
                    Change("param_required_added", True, False, n.label, None, p.name, f"Parameter `{p.name}` is now required.", paths=(o.path,))
                )

    # ---------------------------------------------------------------- schemas
    schema_pairs: dict[str, str] = {name: name for name in old.schemas if name in new.schemas}
    for o, n, _ in matched:
        if o.request and n.request:
            schema_pairs.setdefault(o.request, n.request)
        for status, sname in o.responses.items():
            if status in n.responses:
                schema_pairs.setdefault(sname, n.responses[status])
    # nested objects follow their parents: Payment.card ↔ Payment.card
    for a, b in list(schema_pairs.items()):
        for sub in old.schemas:
            if sub.startswith(a + ".") and (b + sub[len(a) :]) in new.schemas:
                schema_pairs.setdefault(sub, b + sub[len(a) :])
    renamed_fields: dict[tuple[str, str], Change] = {}
    for a, b in schema_pairs.items():
        out += _schema_changes(old.schemas[a], new.schemas[b], renamed_fields)
    # which endpoints carry each schema (to point at the code that builds a request)
    carried: dict[str, set[str]] = {}
    sent_by: dict[str, set[str]] = {}
    for o, n, _ in matched:
        for carried_name in [n.request, *n.responses.values()]:
            if carried_name:
                carried.setdefault(carried_name, set()).add(o.path)
        if n.request:
            sent_by.setdefault(n.request.split(".", 1)[0], set()).add(n.method.upper())
    for c in out:
        if c.kind.startswith(("field_", "enum_")) and not c.paths:
            roots = {w.split(".", 1)[0] for w in c.where.split(", ")}
            c.paths = tuple(sorted({p for k, v in carried.items() if k.split(".", 1)[0] in roots for p in v}))
        if c.kind == "field_required_added":
            c.methods = tuple(sorted({m for r in c.where.split(", ") for m in sent_by.get(r.split(".", 1)[0], set())}))
    return _dedupe(out)


def old_ops_by(ops: dict[tuple[str, str], Operation], label: str) -> Operation:
    path, method = label.rsplit(" ", 1)
    return ops[(method, normalise_path(path))]


def _schema_changes(o: Schema, n: Schema, renamed: dict[tuple[str, str], Change]) -> list[Change]:
    out: list[Change] = []
    request = o.in_request or n.in_request
    where = n.name
    ro = {k: p for k, p in o.props.items() if k not in n.props}
    an = {k: p for k, p in n.props.items() if k not in o.props}
    for a, b, conf in pair_renames(ro, an, lambda p: _base_type(p.type), lambda p: p.renamed_from):
        if (a, b) in renamed:
            prev = renamed[(a, b)]
            prev.where = ", ".join(sorted({*prev.where.split(", "), where}))
            if conf == "high":
                prev.confidence = "high"
            continue
        auto = a not in COMMON_NAMES
        note = "" if auto else " Not rewritten automatically: the name is too common to rewrite safely."
        renamed[(a, b)] = Change("field_renamed", True, auto, where, a, b, f"Field `{a}` is now `{b}`.{note}", conf)
        out.append(renamed[(a, b)])
    for p in ro.values():
        out.append(Change("field_removed", True, False, where, p.name, None, f"Field `{p.name}` was removed from `{where}`."))
    for p in an.values():
        if p.required and request:
            out.append(
                Change(
                    "field_required_added",
                    True,
                    False,
                    where,
                    None,
                    p.name,
                    f"New required field `{p.name}` ({p.type}) in `{where}`; requests without it will be rejected.",
                )
            )
        else:
            out.append(Change("field_added", False, False, where, None, p.name, f"New field `{p.name}` in `{where}`."))
    for k, p in o.props.items():
        q = n.props.get(k)
        if q is None:
            continue
        if _base_type(q.type) != _base_type(p.type):
            out.append(
                Change(
                    "field_type_changed",
                    True,
                    False,
                    where,
                    p.type,
                    q.type,
                    f"Field `{k}` in `{where}` changed type from {p.type} to {q.type}.",
                    subject=k,
                )
            )
        if q.required and not p.required and request:
            out.append(Change("field_required_added", True, False, where, None, k, f"Field `{k}` in `{where}` is now required."))
        gone = [v for v in p.enum if q.enum and v not in q.enum]
        if gone:
            out.append(
                Change("enum_value_removed", request, False, where, k, None, f"`{where}.{k}` no longer accepts {', '.join(repr(v) for v in gone)}.")
            )
    return out


def _base_type(t: str) -> str:
    """Compare object fields by shape, not by synthetic schema names."""
    return re.sub(r"object:[^>]+", "object", t)


def _dedupe(changes: list[Change]) -> list[Change]:
    seen, out = set(), []
    for c in changes:
        key = (c.kind, c.old, c.new, c.where if not c.kind.startswith("field_renamed") else "")
        if key not in seen:
            seen.add(key)
            out.append(c)
    order = {"path_renamed": 0, "param_renamed": 1, "field_renamed": 2}
    return sorted(out, key=lambda c: (not c.breaking, not c.auto, order.get(c.kind, 9)))
