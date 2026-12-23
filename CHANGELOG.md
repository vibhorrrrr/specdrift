# Changelog

## 0.1.1 (2026-12-23)
- Published on PyPI as `specdrift-cli` (the name `specdrift` is too close to the existing `spec-drift`); the command and import name stay `specdrift`.
- Fix: printing the report no longer crashes on consoles that are not UTF-8 (Windows).

## 0.1.0 (2026-12-23)
- First release: OpenAPI 3 diff from a client's point of view (moved and removed endpoints, renamed, removed, retyped and newly required parameters and fields, removed enum values), renames from `operationId`, `x-renamed-from` or a conservative heuristic.
- Usage finder and rewriter for Python (tokenizer-based) and TypeScript/JavaScript; path matching for f-strings, `%`, `.format`, concatenation and template literals.
- Optional Claude-proposed fixes for non-mechanical changes (structured output, applied only when unambiguous, marked in the PR).
- `specdrift diff` and `specdrift run` (snapshot, fix, test, report, pull request with `gh`), and a composite GitHub Action.
