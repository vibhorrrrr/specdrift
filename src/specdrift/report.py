"""The pull request body: what changed upstream, what was fixed, what needs a person."""

from __future__ import annotations

from dataclasses import dataclass

from .diff import Change
from .llm import AIResult
from .rewrite import Plan

LABEL = {
    "path_renamed": "Endpoint moved",
    "operation_removed": "Endpoint removed",
    "param_renamed": "Parameter renamed",
    "param_removed": "Parameter removed",
    "param_required_added": "New required parameter",
    "param_type_changed": "Parameter type changed",
    "field_renamed": "Field renamed",
    "field_removed": "Field removed",
    "field_required_added": "New required field",
    "field_type_changed": "Field type changed",
    "enum_value_removed": "Enum value removed",
}


@dataclass
class TestRun:
    command: str
    passed: bool
    output: str


def _what(c: Change) -> str:
    if c.kind.endswith("renamed"):
        return f"{LABEL.get(c.kind, c.kind)} `{c.old}` → `{c.new}`"
    return c.detail.rstrip(".")


def _where(pl: Plan, i: int) -> str:
    edits = pl.edits_for(i)
    by_file: dict[str, list[int]] = {}
    for e in edits:
        by_file.setdefault(e.file, []).append(e.line)
    return "<br>".join(f"`{f}` L{', L'.join(map(str, sorted(set(ls))))}" for f, ls in by_file.items()) or "not used in this code"


def test_summary(output: str, limit: int = 30) -> str:
    """pytest's short summary if there is one, otherwise the last lines."""
    lines = output.strip().splitlines()
    for k, line in enumerate(lines):
        if "short test summary info" in line:
            return "\n".join(lines[k + 1 : k + 1 + limit])
    return "\n".join(lines[-limit:])


def _usages(pl: Plan, i: int) -> str:
    us = pl.usages.get(i, [])
    if not us:
        return "not found in the scanned code"
    return ", ".join(f"`{u.file}:{u.line}`" for u in us[:12]) + (" …" if len(us) > 12 else "")


def render(
    title: str, old_v: str, new_v: str, changes: list[Change], pl: Plan, fixed: bool, ai: AIResult | None = None, test: TestRun | None = None
) -> str:
    breaking = [(i, c) for i, c in enumerate(changes) if c.breaking]
    auto = [(i, c) for i, c in breaking if c.auto and fixed and pl.edits_for(i)]
    unused_auto = [(i, c) for i, c in breaking if c.auto and fixed and not pl.edits_for(i)]
    ai_fixed = {e.change for e in (ai.edits if ai else []) if e.applied}
    manual = [(i, c) for i, c in breaking if not (c.auto and fixed) and (pl.usages.get(i) or not c.auto)]
    manual_used = [(i, c) for i, c in manual if pl.usages.get(i)]
    left = [(i, c) for i, c in manual_used if i not in ai_fixed]

    out = [f"## {title} changed: {old_v} → {new_v}", ""]
    if not breaking:
        out.append("No breaking changes for clients. The spec snapshot is updated so later changes are compared against this version.")
    else:
        summary = f"**{len(breaking)} breaking change{'s' if len(breaking) != 1 else ''}.**"
        if fixed:
            summary += f" specdrift fixed {len(auto)} automatically"
            summary += f", Claude proposed fixes for {len(ai_fixed)}" if ai_fixed else ""
            summary += f"; {len(left)} need{'s' if len(left) == 1 else ''} you." if left else "; nothing is left for you to fix."
        if unused_auto or [x for x in manual if not pl.usages.get(x[0])]:
            summary += " Some changes do not touch this code."
        out.append(summary)
    if test:
        shown = f"`{test.command}`" if len(test.command) <= 60 else "your test command"
        out.append(f"Tests ({shown}): {'✅ passed' if test.passed else '❌ failing, see below'}.")
    out.append("")

    if auto:
        out += ["### Fixed automatically", "", "| Change | Where in the API | How sure | Edited |", "|---|---|---|---|"]
        for i, c in auto:
            sure = "stated in the spec" if c.confidence == "high" else "inferred, please check"
            out.append(f"| {_what(c)} | {c.where} | {sure} | {_where(pl, i)} |")
        out += [
            "",
            "<sub>*Stated in the spec*: same `operationId` or an `x-renamed-from` marker. *Inferred*: same type, "
            "similar name, and the only candidate on both sides.</sub>",
            "",
        ]

    if ai and ai.edits:
        out += ["### Proposed by Claude (review carefully)", ""]
        for e in ai.edits:
            target = changes[e.change] if 0 <= e.change < len(changes) else None
            mark = "🤖" if e.applied else "⚠️"
            out.append(f"- {mark} `{e.file}`: {e.why}" + (f" _({e.note})_" if e.note else "") + (f" ({_what(target)})" if target else ""))
        out.append("")

    if left:
        out += ["### Needs you", ""]
        for i, c in left:
            reason = ai.unresolved.get(i) if ai else None
            out.append(f"- **{_what(c)}.** Used at {_usages(pl, i)}." + (f"\n  Claude: {reason}" if reason else ""))
        out.append("")

    quiet = [c for i, c in breaking if (i, c) not in auto and (i, c) not in left and i not in ai_fixed]
    info = [c for c in changes if not c.breaking]
    if quiet or info:
        out += ["<details><summary>Other changes</summary>", ""]
        out += [f"- {_what(c)} (`{c.where}`): not used in this code." for c in quiet]
        out += [f"- {c.detail}" for c in info]
        out += ["", "</details>", ""]

    if test and not test.passed:
        out += ["<details><summary>Test output</summary>", "", "```", test_summary(test.output), "```", "", "</details>", ""]

    out.append(
        "<sub>Opened by [specdrift](https://github.com/vibhorrrrr/specdrift). The spec snapshot in this PR is "
        "updated, so the same change is not proposed twice.</sub>"
    )
    return "\n".join(out)
