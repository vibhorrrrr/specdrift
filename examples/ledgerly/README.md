# Demo: Ledgerly API 1.0.0 → 2.0.0

A fictional payments API and a hand-written Python client for it.

- `spec-v1.yaml`, `spec-v2.yaml`: the API before and after. v2 moves `/charges` to `/payments`, renames `limit`, `customer_email` and `amount_cents`, requires a new `currency` and drops `fee_cents`.
- `client/`: the client, written against v1, and its tests. `tests/fake_ledgerly.py` is a fake server that enforces whichever spec `LEDGERLY_SPEC` points to.

Run it yourself (from this folder, on a copy if you want to keep the original):

```bash
cd client
python -m pytest -q                                     # 6 passed against v1
LEDGERLY_SPEC=../spec-v2.yaml python -m pytest -q       # 6 failed against v2

specdrift run --spec ../spec-v1.yaml                    # store the snapshot
LEDGERLY_SPEC=../spec-v2.yaml specdrift run --spec ../spec-v2.yaml \
    --fix --exclude "tests/*" --test "python -m pytest -q"
# 5 changes rewritten; 4 passed, 2 failed: the two changes listed under "Needs you"
```
