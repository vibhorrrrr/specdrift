"""specdrift command line.

specdrift diff OLD NEW            classify changes; exit 1 if any is breaking
specdrift run --spec URL [...]    compare with the snapshot, fix the client, test, open a PR
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import __version__, rewrite
from .diff import Change, diff
from .report import TestRun, render
from .spec import load, read_document


def _print_changes(changes: list[Change]) -> None:
    if not changes:
        print("No client-visible changes.")
        return
    for c in changes:
        tag = "BREAKING" if c.breaking else "info    "
        fix = "auto-fix" if c.auto else ("manual  " if c.breaking else "        ")
        print(f"{tag} {fix} {c.kind:22} {c.where:28} {c.detail}")


def cmd_diff(a: argparse.Namespace) -> int:
    changes = diff(load(a.old), load(a.new))
    if a.json:
        print(json.dumps([c.__dict__ for c in changes], indent=2))
    else:
        _print_changes(changes)
    return 1 if any(c.breaking for c in changes) else 0


def cmd_run(a: argparse.Namespace) -> int:
    new_raw = read_document(a.spec)
    new = load(new_raw)
    snap = Path(a.snapshot)
    if not snap.exists():
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(json.dumps(new_raw, indent=2, sort_keys=True) + "\n", encoding="utf8")
        print(f"Snapshot created at {snap} for {new.title} {new.version}. Future runs compare against it.")
        return 0
    old_raw = json.loads(snap.read_text(encoding="utf8"))
    old = load(old_raw)
    changes = diff(old, new)
    if not changes:
        print(f"{new.title}: no client-visible changes since {old.version}.")
        return 0
    _print_changes(changes)

    exclude = tuple(a.exclude) + (str(snap).replace("\\", "/"),)
    files = rewrite.source_files(a.src, exclude)
    pl = rewrite.plan(changes, files)
    ai = None
    if a.fix:
        changed = rewrite.apply(pl, a.src)
        print(f"Rewrote {sum(len(pl.edits_for(i)) for i in range(len(changes)))} places in {len(changed)} file(s).")
        if a.llm:
            from .llm import propose

            ai = propose(changes, pl, a.src, new_raw)
            print(f"Claude proposed {sum(e.applied for e in ai.edits)} edit(s).")
    snap.write_text(json.dumps(new_raw, indent=2, sort_keys=True) + "\n", encoding="utf8")

    test = None
    if a.test:
        r = subprocess.run(a.test, shell=True, capture_output=True, text=True)  # noqa: S602 - the repo's own test command
        test = TestRun(a.test, r.returncode == 0, r.stdout + r.stderr)
        print(f"Tests: {'passed' if test.passed else 'failed'}")

    body = render(new.title, old.version, new.version, changes, pl, a.fix, ai, test)
    if a.report:
        Path(a.report).write_text(body, encoding="utf8")
    if a.pr:
        from .github import branch_name, open_pr

        breaking = sum(c.breaking for c in changes)
        title = f"Update for {new.title} {new.version}" + (f" ({breaking} breaking change{'s' if breaking != 1 else ''})" if breaking else "")
        manual_left = "### Needs you" in body
        url = open_pr(branch_name(new.title, new.version), title, body, draft=manual_left or (test is not None and not test.passed), base=a.base)
        print(url or "A pull request for this version already exists; nothing to do.")
    elif not a.report:
        print()
        print(body)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # reports contain → and emoji; never crash on a legacy console encoding
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="specdrift", description="Spot breaking API changes and fix the client code that uses them.")
    p.add_argument("--version", action="version", version=f"specdrift {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("diff", help="compare two OpenAPI files (paths or URLs)")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_diff)

    r = sub.add_parser("run", help="compare the upstream spec with the snapshot and update this repo")
    r.add_argument("--spec", required=True, help="URL or path of the upstream OpenAPI spec")
    r.add_argument("--snapshot", default=".specdrift/spec.json", help="where the last seen spec is stored")
    r.add_argument("--src", default=".", help="client code to scan and fix")
    r.add_argument("--exclude", action="append", default=[], help="glob of files to leave alone (repeatable)")
    r.add_argument("--fix", action="store_true", help="rewrite mechanical changes (renamed paths, fields, parameters)")
    r.add_argument("--llm", action="store_true", help="ask Claude to propose fixes for the rest (needs specdrift[llm])")
    r.add_argument("--test", help="command that runs your tests after fixing, e.g. 'pytest -q'")
    r.add_argument("--pr", action="store_true", help="commit to a branch and open a pull request (needs gh)")
    r.add_argument("--base", help="base branch for the pull request")
    r.add_argument("--report", help="also write the pull request body to this file")
    r.set_defaults(func=cmd_run)

    a = p.parse_args(argv)
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
