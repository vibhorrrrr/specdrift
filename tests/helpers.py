from __future__ import annotations

import copy


def api(paths=None, schemas=None, version="1"):
    return {"openapi": "3.0.3", "info": {"title": "T", "version": version}, "paths": paths or {}, "components": {"schemas": schemas or {}}}


def op(op_id=None, params=None, body=None, resp=None, **extra):
    o = {"responses": {"200": {"content": {"application/json": {"schema": resp or {"type": "object", "properties": {}}}}}}}
    if op_id:
        o["operationId"] = op_id
    if params:
        o["parameters"] = params
    if body:
        o["requestBody"] = {"content": {"application/json": {"schema": body}}}
    o.update(extra)
    return o


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def obj(required=(), **props):
    return {"type": "object", "required": list(required), "properties": props}


def evolve(doc, fn):
    d = copy.deepcopy(doc)
    fn(d)
    d["info"]["version"] = "2"
    return d
