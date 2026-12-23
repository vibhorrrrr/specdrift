import json
from types import SimpleNamespace

from specdrift.diff import Change
from specdrift.llm import propose
from specdrift.report import render
from specdrift.rewrite import plan


class FakeClient:
    def __init__(self, payload, stop="end_turn"):
        self.payload, self.stop, self.calls = payload, stop, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])


CODE = 'def create(amount):\n    return post("/orders", {"amount": amount})\n\ndef net(o):\n    return o["amount"] - o["fee"]\n'


def setup(tmp_path):
    (tmp_path / "c.py").write_text(CODE)
    changes = [
        Change(
            "field_required_added",
            True,
            False,
            "OrderCreate",
            None,
            "currency",
            "New required field `currency`.",
            paths=("/orders",),
            methods=("POST",),
        ),
        Change("field_removed", True, False, "Order", "fee", None, "Field `fee` was removed."),
    ]
    return changes, plan(changes, {"c.py": CODE})


def test_applies_unique_edits_and_keeps_unresolved(tmp_path):
    changes, pl = setup(tmp_path)
    client = FakeClient(
        {
            "edits": [
                {
                    "change": 0,
                    "search": 'def create(amount):\n    return post("/orders", {"amount": amount})',
                    "replace": 'def create(amount, currency):\n    return post("/orders", {"amount": amount, "currency": currency})',
                    "why": "currency is now required; added a parameter",
                },
                {"change": 1, "search": "amount", "replace": "x", "why": "ambiguous search"},
            ],
            "unresolved": [{"change": 1, "reason": "No replacement for fee in the new API."}],
        }
    )
    res = propose(changes, pl, str(tmp_path), {"components": {"schemas": {"OrderCreate": {"type": "object"}}}}, client=client)
    code = (tmp_path / "c.py").read_text()
    assert "def create(amount, currency)" in code and 'o["amount"] - o["fee"]' in code
    assert [e.applied for e in res.edits] == [True, False]
    assert res.unresolved == {1: "No replacement for fee in the new API."}
    kw = client.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert "OrderCreate" in kw["messages"][0]["content"]
    body = render("Orders API", "1", "2", changes, pl, True, res)
    assert "Claude proposed fixes for 1" in body and "No replacement for fee" in body and "🤖" in body


def test_refusal_marks_unresolved(tmp_path):
    changes, pl = setup(tmp_path)
    res = propose(changes, pl, str(tmp_path), {}, client=FakeClient({}, stop="refusal"))
    assert set(res.unresolved) == {0, 1} and res.edits == []
    assert (tmp_path / "c.py").read_text() == CODE
