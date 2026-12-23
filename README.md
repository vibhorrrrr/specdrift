# specdrift

[![CI](https://github.com/vibhorrrrr/specdrift/actions/workflows/ci.yml/badge.svg)](https://github.com/vibhorrrrr/specdrift/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**An API you depend on renamed a field overnight. specdrift notices, fixes your code, runs your tests and opens a pull request.**

It watches an upstream OpenAPI spec. When the spec changes, it classifies every change from a client's point of view, rewrites the mechanical ones in your code (moved endpoints, renamed fields and parameters), points at the exact lines for the rest, and opens a PR that explains all of it. If you want, Claude proposes fixes for the changes that need judgement.

```
upstream spec changed
        │
        ▼
  diff against snapshot ──► 7 breaking changes, 2 additions
        │
        ▼
  find usages in your code (Python, TypeScript, JavaScript)
        │
        ├── renamed path / field / parameter ──► rewritten
        ├── needs a decision ──► exact file:line in the PR   (or a Claude-proposed fix, marked for review)
        ▼
  run your tests ──► open a PR  (a draft if anything is left for you)
```

## What a pull request looks like

This is the real PR body for the demo in [`examples/ledgerly`](examples/ledgerly): a payments API renames `/charges` to `/payments`, renames two fields (`customer_email`, `amount_cents`) and a query parameter (`limit`), adds a required `currency` and drops `fee_cents`.

> ## Ledgerly API changed: 1.0.0 → 2.0.0
>
> **7 breaking changes.** specdrift fixed 5 automatically; 2 need you.
> Tests (`pytest -q`): ❌ failing, see below.
>
> ### Fixed automatically
>
> | Change | Where in the API | How sure | Edited |
> |---|---|---|---|
> | Endpoint moved `/charges` → `/payments` | GET, POST | stated in the spec | `ledgerly/client.py` L17, L23 |
> | Endpoint moved `/charges/{charge_id}` → `/payments/{payment_id}` | GET | stated in the spec | `ledgerly/client.py` L20 |
> | Parameter renamed `limit` → `page_size` | GET /payments | stated in the spec | `ledgerly/client.py` L23 |
> | Field renamed `customer_email` → `receipt_email` | Payment, PaymentCreate | stated in the spec | `ledgerly/client.py` L16, L35 |
> | Field renamed `amount_cents` → `amount_minor` | Payment, PaymentCreate | inferred, please check | `ledgerly/client.py` L16, L27, L31, L35 |
>
> ### Needs you
>
> - **New required field `currency` (string) in `PaymentCreate`; requests without it will be rejected.** Used at `ledgerly/client.py:17`.
> - **Field `fee_cents` was removed from `Payment`.** Used at `ledgerly/client.py:31`.

The client's tests go from 6 of 6 failing against the new API to 4 of 6 passing; the two that still fail are exactly the two changes listed under *Needs you*.

## Use it as a GitHub Action

```yaml
# .github/workflows/specdrift.yml
name: specdrift
on:
  schedule: [{ cron: "0 6 * * *" }]   # every morning
  workflow_dispatch: {}
permissions:
  contents: write
  pull-requests: write
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: vibhorrrrr/specdrift@v0
        with:
          spec: https://api.example.com/openapi.json
          src: .
          exclude: tests/*
          test-command: pip install -e . && pytest -q
          # llm: "true"
          # anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

Turn on **Settings → Actions → General → Allow GitHub Actions to create and approve pull requests**. The first run stores a snapshot of the spec (`.specdrift/spec.json`); later runs compare against it, and each PR updates the snapshot so the same change is never proposed twice.

Pull requests opened with the default `GITHUB_TOKEN` do not trigger your other workflows. Your tests still run inside specdrift (the result is in the PR), but if you also want CI on the PR, pass a fine-grained token or GitHub App token as `token:` and to `actions/checkout`.

## Use it from the command line

```bash
pip install "git+https://github.com/vibhorrrrr/specdrift"   # add [llm] for Claude-proposed fixes; PyPI release coming

specdrift diff old.yaml new.yaml # classify changes; exits 1 if any is breaking
specdrift run --spec https://api.example.com/openapi.json --src . --exclude "tests/*" \
              --fix --test "pytest -q"      # add --pr to commit to a branch and open a PR with gh
```

`specdrift diff` is also useful on the other side of the API: run it in the API's own CI against the published spec, and a change that would break clients fails the build.

## What it detects

| Change | Breaking | Fixed automatically |
|---|---|---|
| Endpoint moved (`/charges` → `/payments`, path params in the same places) | yes | yes |
| Endpoint moved with a different shape (`/charges` → `/v2/billing/charges`) | yes | no, usages listed |
| Endpoint removed | yes | no, usages listed |
| Query, header or cookie parameter renamed | yes | yes, in files that call that endpoint |
| Parameter removed, newly required, or retyped | yes | no, usages listed |
| Field renamed (request or response body, nested objects included) | yes | yes, unless the name is too common to rewrite safely (`id`, `status`, `type`, ...) |
| Field removed or retyped | yes | no, usages listed |
| New required field in a request body | yes | no, the calls that send it are listed |
| Enum value removed from a request field | yes | no |
| New endpoints, optional parameters, response fields | no | reported |

A path parameter renamed in the spec (`{charge_id}` → `{payment_id}`) is not a change for clients, so it is not reported.

### How renames are recognised

1. **Stated in the spec**: the operation keeps its `operationId`, or the new name carries `x-renamed-from: old_name` (works on operations, parameters and properties).
2. **Inferred**: the old name disappeared, a new one with the same type appeared, the names are similar, and each is the other's only plausible partner. Anything ambiguous is reported as removed and added instead, never guessed. Inferred renames are labelled in the PR.

### How code is rewritten

- **Python** is read with the tokenizer: string literals (`"amount_cents"`, also inside f-strings), attribute access (`obj.amount_cents`), keyword arguments and class-level annotations (`TypedDict`, dataclasses, pydantic models). Your function's own parameters and free text are left alone.
- **TypeScript and JavaScript**: quoted keys, property access (`a.b`, `a?.b`, not method calls), interface and type fields, object literal keys.
- **Paths** are matched however you build them: `"/charges"`, `f"/charges/{cid}"`, `"/charges/%s" % cid`, `"/charges/{}".format(cid)`, `"/charges/" + cid`, `` `/charges/${id}` ``, with or without a query string. Similar paths such as `/charges-archive` are not touched.
- All edits are computed on the original text and applied at once, so chained renames (`a → b`, `b → c`) cannot cascade.

## Claude-proposed fixes (optional)

With `--llm` (`llm: "true"` in the Action), specdrift sends each file that still has a breaking change to Claude (`claude-opus-5-5`, structured output) with the relevant part of the new spec. Claude answers with search-and-replace edits; an edit is applied only if its search text occurs exactly once. The instructions are strict: never invent business data (a new required `currency` becomes a function parameter, not a hard-coded guess), and if a removed field has no replacement, say so instead of faking it. Every applied edit is marked 🤖 in the PR, and Claude's reasons for anything it would not fix are quoted under *Needs you*.

## What specdrift is not

- **Not a code generator.** If you generate your client from the spec, regenerate it. specdrift is for hand-written clients and the code around generated ones.
- **Not a type checker.** It finds usages by name and by path. Data passed through many layers under other names is not followed; your tests are the safety net, which is why the PR includes their result.
- **OpenAPI 3.x only** (JSON or YAML, local `$ref`s). Swagger 2.0, GraphQL and gRPC are not supported yet.

## Development

```bash
pip install -e ".[dev,llm]"
python -m pytest -q --cov=specdrift
python -m ruff check . && python -m mypy src/specdrift
```

MIT licensed.
