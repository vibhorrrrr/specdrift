from helpers import api, evolve, obj, op, ref

from specdrift import diff, load

STR, INT = {"type": "string"}, {"type": "integer"}


def kinds(a, b):
    return {(c.kind, c.old, c.new, c.auto, c.confidence) for c in diff(load(a), load(b))}


BASE = api(
    {
        "/orders": {
            "get": op("listOrders", [{"name": "limit", "in": "query", "schema": INT}], resp=ref("Order")),
            "post": op("createOrder", body=ref("OrderCreate"), resp=ref("Order")),
        },
        "/orders/{order_id}": {"get": op("getOrder", [{"name": "order_id", "in": "path", "required": True, "schema": STR}], resp=ref("Order"))},
    },
    {
        "Order": obj(["id"], id=STR, total_cents=INT, buyer_email=STR, state={"type": "string", "enum": ["open", "paid"]}),
        "OrderCreate": obj(["total_cents"], total_cents=INT, buyer_email=STR, note=STR),
    },
)


def test_no_changes():
    assert diff(load(BASE), load(BASE)) == []


def test_path_rename_by_operation_id():
    def f(d):
        d["paths"]["/purchases"] = d["paths"].pop("/orders")

    ks = kinds(BASE, evolve(BASE, f))
    assert ("path_renamed", "/orders", "/purchases", True, "high") in ks


def test_path_param_name_change_is_not_breaking():
    def f(d):
        item = d["paths"].pop("/orders/{order_id}")
        item["get"]["parameters"][0]["name"] = "id"
        d["paths"]["/orders/{id}"] = item

    assert all(not c.breaking for c in diff(load(BASE), load(evolve(BASE, f))))


def test_x_renamed_from_on_operation():
    def f(d):
        item = d["paths"].pop("/orders")
        item["post"]["operationId"] = "placeOrder"
        item["post"]["x-renamed-from"] = "/orders"
        item["get"]["operationId"] = "listPurchases"
        item["get"]["x-renamed-from"] = "/orders"
        d["paths"]["/v2/purchases"] = item

    ks = kinds(BASE, evolve(BASE, f))
    assert ("path_renamed", "/orders", "/v2/purchases", False, "high") in ks  # segment count changed: not mechanical


def test_operation_removed():
    def f(d):
        del d["paths"]["/orders/{order_id}"]

    assert ("operation_removed", "/orders/{order_id}", None, False, "high") in kinds(BASE, evolve(BASE, f))


def test_field_rename_heuristic_and_explicit():
    def f(d):
        for s in ("Order", "OrderCreate"):
            p = d["components"]["schemas"][s]["properties"]
            p["total_minor"] = p.pop("total_cents")
            p["receipt_email"] = dict(p.pop("buyer_email"), **{"x-renamed-from": "buyer_email"})
        d["components"]["schemas"]["OrderCreate"]["required"] = ["total_minor"]

    ks = kinds(BASE, evolve(BASE, f))
    assert ("field_renamed", "total_cents", "total_minor", True, "medium") in ks
    assert ("field_renamed", "buyer_email", "receipt_email", True, "high") in ks
    renamed = [c for c in diff(load(BASE), load(evolve(BASE, f))) if c.kind == "field_renamed" and c.old == "total_cents"]
    assert len(renamed) == 1 and renamed[0].where == "Order, OrderCreate"


def test_ambiguous_rename_is_not_guessed():
    def f(d):
        p = d["components"]["schemas"]["Order"]["properties"]
        del p["buyer_email"]
        p["buyer_mail"] = STR
        p["buyer_emails"] = STR

    ks = kinds(BASE, evolve(BASE, f))
    assert any(k[0] == "field_removed" and k[1] == "buyer_email" for k in ks)
    assert not any(k[0] == "field_renamed" for k in ks)


def test_rename_needs_same_type():
    def f(d):
        p = d["components"]["schemas"]["Order"]["properties"]
        del p["total_cents"]
        p["total_cent"] = STR

    assert not any(k[0] == "field_renamed" for k in kinds(BASE, evolve(BASE, f)))


def test_common_names_are_reported_not_rewritten():
    def f(d):
        p = d["components"]["schemas"]["Order"]["properties"]
        p["status"] = dict(p.pop("state"), **{"x-renamed-from": "state"})

    def g(d):
        p = d["components"]["schemas"]["Order"]["properties"]
        p["state"] = dict(p.pop("status"), **{"x-renamed-from": "status"})

    renamed_to_common = next(c for c in diff(load(BASE), load(evolve(BASE, f))) if c.kind == "field_renamed")
    assert renamed_to_common.auto  # `state` is a fine name to rewrite
    with_status = evolve(BASE, f)
    from_common = next(c for c in diff(load(with_status), load(evolve(with_status, g))) if c.kind == "field_renamed")
    assert from_common.old == "status" and not from_common.auto and "too common" in from_common.detail


def test_required_field_and_param():
    def f(d):
        d["components"]["schemas"]["OrderCreate"]["properties"]["currency"] = STR
        d["components"]["schemas"]["OrderCreate"]["required"].append("currency")
        d["paths"]["/orders"]["get"]["parameters"].append({"name": "tenant", "in": "query", "required": True, "schema": STR})

    cs = diff(load(BASE), load(evolve(BASE, f)))
    req = next(c for c in cs if c.kind == "field_required_added")
    assert req.new == "currency" and req.methods == ("POST",) and req.paths == ("/orders",)
    assert any(c.kind == "param_required_added" and c.new == "tenant" for c in cs)


def test_required_field_in_response_only_is_not_breaking():
    def f(d):
        d["components"]["schemas"]["Order"]["properties"]["currency"] = STR
        d["components"]["schemas"]["Order"]["required"].append("currency")

    assert all(not c.breaking for c in diff(load(BASE), load(evolve(BASE, f))))


def test_param_rename_type_change_and_enum_removed():
    def f(d):
        d["paths"]["/orders"]["get"]["parameters"] = [{"name": "page_size", "in": "query", "schema": INT, "x-renamed-from": "limit"}]
        d["components"]["schemas"]["Order"]["properties"]["total_cents"] = STR
        d["components"]["schemas"]["Order"]["properties"]["state"]["enum"] = ["open"]

    cs = diff(load(BASE), load(evolve(BASE, f)))
    assert any(c.kind == "param_renamed" and (c.old, c.new) == ("limit", "page_size") for c in cs)
    t = next(c for c in cs if c.kind == "field_type_changed")
    assert t.needle == "total_cents" and (t.old, t.new) == ("integer", "string")
    assert any(c.kind == "enum_value_removed" for c in cs)


def test_openapi_31_nullable_types_and_allof():
    a = api({"/x": {"get": op("x", resp=ref("X"))}}, {"Base": obj(id=STR), "X": {"allOf": [ref("Base"), obj(n={"type": ["integer", "null"]})]}})
    b = evolve(a, lambda d: d["components"]["schemas"]["X"]["allOf"][1]["properties"].__setitem__("n", {"type": ["string", "null"]}))
    cs = diff(load(a), load(b))
    assert [(c.kind, c.old, c.new) for c in cs] == [("field_type_changed", "integer", "string")]


def test_inline_bodies_and_nested_objects():
    a = api({"/p": {"post": op("pay", body=obj(card=obj(number=STR, exp_month=INT)))}})
    b = evolve(
        a,
        lambda d: d["paths"]["/p"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["card"]["properties"].__setitem__(
            "expiry_month",
            d["paths"]["/p"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["card"]["properties"].pop("exp_month"),
        ),
    )
    cs = diff(load(a), load(b))
    assert [(c.kind, c.old, c.new, c.where) for c in cs] == [("field_renamed", "exp_month", "expiry_month", "pay.request.card")]


def test_not_openapi():
    import pytest

    with pytest.raises(ValueError):
        load({"swagger": "2.0"})
