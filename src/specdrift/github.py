"""Commit the fix on a branch and open a pull request with the GitHub CLI."""

from __future__ import annotations

import re
import subprocess


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check)  # noqa: S603, S607


def branch_name(title: str, version: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{title}-{version}".lower()).strip("-")
    return f"specdrift/{slug}"[:80]


def open_pr(branch: str, title: str, body: str, draft: bool, base: str | None = None) -> str | None:
    """Returns the PR URL, or None if this branch was already proposed."""
    if _git("ls-remote", "--exit-code", "--heads", "origin", branch, check=False).returncode == 0:
        return None
    _git("checkout", "-B", branch)
    _git("add", "-A")
    if _git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    _git("commit", "-m", title)
    _git("push", "-u", "origin", branch)
    cmd = ["gh", "pr", "create", "--head", branch, "--title", title, "--body-file", "-"]
    if base:
        cmd += ["--base", base]
    if draft:
        cmd.append("--draft")
    r = subprocess.run(cmd, input=body, capture_output=True, text=True, check=True)  # noqa: S603
    return r.stdout.strip().splitlines()[-1]
