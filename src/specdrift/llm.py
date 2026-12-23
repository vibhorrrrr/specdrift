"""Ask Claude for a fix when a change is not mechanical (a removed field, a new
required value). Optional: needs ``pip install specdrift[llm]`` and an API key.

Claude returns search/replace edits as structured output. An edit is applied
only if its search text occurs exactly once in the file; everything else is
reported back as unresolved, with Claude's reason. Every applied edit is marked
as AI-proposed in the pull request.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .diff import Change
from .rewrite import Plan

MODEL = "claude-opus-5-5"

SYSTEM = """You update client code after a breaking change in an upstream HTTP API.
You get the API changes that could not be fixed mechanically, the places in one file
where each change is used, and the whole file.

Rules:
- Make the smallest edit that makes the code correct against the new API.
- Never invent business data. If the API now requires a value only the code's owner
  can know (a currency, a tenant, a plan), add a function parameter for it instead of
  hard-coding a guess, and say so in `why`.
- If a field was removed and nothing in the new API replaces it, do not fake it: put
  the change in `unresolved` with a one-sentence reason a developer can act on.
- `search` must be copied exactly from the file (including indentation) and long
  enough to occur only once. `replace` is the full replacement for that text.
- Do not touch code unrelated to the listed changes."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "change": {"type": "integer"},
                    "search": {"type": "string"},
                    "replace": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["change", "search", "replace", "why"],
                "additionalProperties": False,
            },
        },
        "unresolved": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"change": {"type": "integer"}, "reason": {"type": "string"}},
                "required": ["change", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["edits", "unresolved"],
    "additionalProperties": False,
}


@dataclass
class AIEdit:
    file: str
    change: int
    why: str
    applied: bool
    note: str = ""


@dataclass
class AIResult:
    edits: list[AIEdit]
    unresolved: dict[int, str]


def _numbered(text: str) -> str:
    return "\n".join(f"{i:4d}  {line}" for i, line in enumerate(text.splitlines(), 1))


def build_prompt(file: str, text: str, items: list[tuple[int, Change, list[int]]], context: str) -> str:
    lines = [f"File: {file}", "", "API changes used in this file:"]
    for i, c, at in items:
        lines.append(f"- change {i}: [{c.kind}] {c.detail} (in `{c.where}`; used on lines {', '.join(map(str, at))})")
    if context:
        lines += ["", "Relevant part of the NEW API spec:", "```json", context, "```"]
    lines += ["", "The file, with line numbers for reference only (do not copy the numbers):", "```", _numbered(text), "```"]
    return "\n".join(lines)


def spec_context(raw: dict, changes: list[Change], limit: int = 6000) -> str:
    schemas = (raw.get("components") or {}).get("schemas") or {}
    wanted = {c.where.split(".", 1)[0] for c in changes}
    picked = {k: v for k, v in schemas.items() if k in wanted}
    text = json.dumps(picked, indent=1)
    return text[:limit]


def propose(changes: list[Change], pl: Plan, root: str, new_raw: dict, client: Any = None) -> AIResult:
    """Ask Claude, file by file, for edits for every manual breaking change with usages."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    result = AIResult([], {})
    by_file: dict[str, list[tuple[int, Change, list[int]]]] = {}
    for i, c in enumerate(changes):
        if not c.breaking or c.auto:
            continue
        for u in pl.usages.get(i, []):
            entry = next((e for e in by_file.setdefault(u.file, []) if e[0] == i), None)
            if entry:
                entry[2].append(u.line)
            else:
                by_file[u.file].append((i, c, [u.line]))
    for file, items in by_file.items():
        path = Path(root, file)
        text = path.read_text(encoding="utf8")
        prompt = build_prompt(file, text, items, spec_context(new_raw, [c for _, c, _ in items]))
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            for i, _, _ in items:
                result.unresolved[i] = f"Claude did not return a fix ({response.stop_reason})."
            continue
        data = json.loads(next(b.text for b in response.content if b.type == "text"))
        for e in data["edits"]:
            count = text.count(e["search"]) if e["search"] else 0
            if count == 1:
                text = text.replace(e["search"], e["replace"], 1)
                result.edits.append(AIEdit(file, e["change"], e["why"], True))
            else:
                result.edits.append(AIEdit(file, e["change"], e["why"], False, f"search text found {count} times; not applied"))
        for u in data["unresolved"]:
            result.unresolved[u["change"]] = u["reason"]
        path.write_text(text, encoding="utf8", newline="")
    return result
