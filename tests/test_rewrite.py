from specdrift.diff import Change
from specdrift.rewrite import apply, path_edits, plan, py_name_spans, ts_name_spans


def rename(text, spans, new):
    for a, b in sorted(spans, reverse=True):
        text = text[:a] + new + text[b:]
    return text


PY = """
class Charge(TypedDict):
    amount_cents: int

def create(amount_cents: int, email: str):
    body = {"amount_cents": amount_cents, 'note': "amount_cents is in cents"}
    send(amount_cents=amount_cents)
    total = sum(c["amount_cents"] for c in rows) + obj.amount_cents
    return f"{row['amount_cents']}"
"""


def test_python_fields():
    out = rename(PY, py_name_spans(PY, "amount_cents"), "amount_minor")
    assert "    amount_minor: int" in out  # TypedDict field
    assert "def create(amount_cents: int" in out  # the function's own parameter is untouched
    assert '{"amount_minor": amount_cents' in out  # key renamed, variable kept
    assert '"amount_cents is in cents"' in out  # free text untouched
    assert "send(amount_minor=amount_cents)" in out  # keyword argument
    assert 'c["amount_minor"]' in out and "obj.amount_minor" in out
    assert "row['amount_minor']" in out  # inside an f-string


TS = """
interface Charge { amount_cents: number; readonly customer_email?: string }
const body = { amount_cents: 5, "customer_email": email };
const n = charge.amount_cents + charge?.amount_cents;
const msg = "amount_cents";
const fn = api.amount_cents(1);
"""


def test_typescript_fields():
    out = rename(TS, ts_name_spans(TS, "amount_cents"), "amount_minor")
    assert "{ amount_minor: number" in out
    assert "{ amount_minor: 5" in out
    assert "charge.amount_minor + charge?.amount_minor" in out
    assert '"amount_minor"' in out
    assert "api.amount_cents(1)" in out  # a method call is not a field
    out2 = rename(TS, ts_name_spans(TS, "customer_email"), "receipt_email")
    assert "readonly receipt_email?: string" in out2 and '"receipt_email": email' in out2


def test_path_forms():
    src = """
a = "/charges"
b = f"/charges/{cid}"
c = "/charges/%s" % cid
d = "/charges/{}".format(cid)
e = "/charges/" + cid
f = `/charges/${id}?expand=1`
g = BASE + "/charges?limit=5"
h = "/charges-archive"
i = "/charges/{cid}/refunds"
"""
    edits = path_edits(src, "/charges/{charge_id}", "/payments/{payment_id}") + path_edits(src, "/charges", "/payments")
    out = rename(src, [(a, b) for a, b, _ in edits], "payments")
    for s in [
        '"/payments"',
        'f"/payments/{cid}"',
        '"/payments/%s"',
        '"/payments/{}"',
        '"/payments/" + cid',
        "`/payments/${id}?expand=1`",
        '"/payments?limit=5"',
    ]:
        assert s in out, s
    assert '"/charges-archive"' in out and '"/charges/{cid}/refunds"' in out


def test_chained_renames_do_not_cascade(tmp_path):
    (tmp_path / "c.py").write_text('x = {"a": 1, "b": 2}\n')
    changes = [Change("field_renamed", True, True, "S", "a", "b", ""), Change("field_renamed", True, True, "S", "b", "c", "")]
    pl = plan(changes, {"c.py": (tmp_path / "c.py").read_text()})
    apply(pl, str(tmp_path))
    assert (tmp_path / "c.py").read_text() == 'x = {"b": 1, "c": 2}\n'


def test_params_only_in_files_that_call_the_endpoint(tmp_path):
    files = {"api.py": 'get("/orders", {"limit": 5})\n', "other.py": 'cfg = {"limit": 5}\n'}
    c = Change("param_renamed", True, True, "GET /orders", "limit", "page_size", "", paths=("/orders",))
    pl = plan([c], files)
    assert [e.file for e in pl.edits] == ["api.py"]


def test_query_string_params():
    files = {"api.ts": "fetch(`/orders?limit=${n}&sort=asc`)\n"}
    c = Change("param_renamed", True, True, "GET /orders", "limit", "page_size", "", paths=("/orders",))
    assert [(files["api.ts"][e.start : e.end], e.new) for e in plan([c], files).edits] == [("limit", "page_size")]


def test_manual_changes_report_usages():
    files = {"c.py": 'post("/orders", body)\nget("/orders")\nx = r["fee"]\n'}
    req = Change("field_required_added", True, False, "OrderCreate", None, "currency", "", paths=("/orders",), methods=("POST",))
    gone = Change("field_removed", True, False, "Order", "fee", None, "")
    pl = plan([req, gone], files)
    assert [u.line for u in pl.usages[0]] == [1] and [u.line for u in pl.usages[1]] == [3]
    assert pl.edits == []


def test_syntax_errors_are_skipped():
    assert py_name_spans("def (:\n", "x") == []
