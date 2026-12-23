"""Load an OpenAPI 3 document into a small normalised model that is easy to diff.

Every object schema gets a name: components keep theirs, inline request/response
bodies and nested objects get a synthetic one (``createPayment.request``,
``Payment.card``), so changes inside them are reported and located the same way.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
_PARAM = re.compile(r"\{[^}]*\}")


@dataclass(frozen=True)
class Prop:
    name: str
    type: str
    required: bool
    enum: tuple[str, ...] = ()
    renamed_from: str | None = None


@dataclass
class Schema:
    name: str
    props: dict[str, Prop] = field(default_factory=dict)
    in_request: bool = False
    in_response: bool = False


@dataclass(frozen=True)
class Param:
    name: str
    location: str
    type: str
    required: bool
    renamed_from: str | None = None


@dataclass
class Operation:
    method: str
    path: str
    operation_id: str | None
    params: dict[tuple[str, str], Param]
    request: str | None
    responses: dict[str, str]
    renamed_from: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.method, normalise_path(self.path))

    @property
    def label(self) -> str:
        return f"{self.method.upper()} {self.path}"


@dataclass
class Spec:
    title: str
    version: str
    operations: dict[tuple[str, str], Operation]
    schemas: dict[str, Schema]
    raw: dict = field(repr=False, default_factory=dict)


def normalise_path(path: str) -> str:
    """``/payments/{payment_id}`` and ``/payments/{id}`` are the same endpoint for a client."""
    return _PARAM.sub("{}", path.rstrip("/") or "/")


def read_document(source: str) -> dict:
    if re.match(r"^https?://", source):
        with urllib.request.urlopen(source, timeout=30) as r:  # noqa: S310 - user-supplied spec URL
            text = r.read().decode("utf8")
    else:
        text = Path(source).read_text(encoding="utf8")
    return parse_text(text)


def parse_text(text: str) -> dict:
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    import yaml

    return yaml.safe_load(text)


class _Loader:
    def __init__(self, doc: dict):
        self.doc = doc
        self.components = (doc.get("components") or {}).get("schemas") or {}
        self.schemas: dict[str, Schema] = {}

    def resolve(self, node: Any) -> Any:
        seen = 0
        while isinstance(node, dict) and "$ref" in node and seen < 50:
            ref = node["$ref"]
            if not ref.startswith("#/"):
                raise ValueError(f"only local $refs are supported, got {ref!r}")
            target: Any = self.doc
            for part in ref[2:].split("/"):
                target = target[part.replace("~1", "/").replace("~0", "~")]
            node, seen = target, seen + 1
        return node

    def ref_name(self, node: Any) -> str | None:
        if isinstance(node, dict) and isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/components/schemas/"):
            return node["$ref"].rsplit("/", 1)[1]
        return None

    def type_of(self, node: Any, hint: str, usage: str) -> str:
        name = self.ref_name(node)
        node_r = self.resolve(node) or {}
        for key in ("allOf", "oneOf", "anyOf"):
            if key in node_r and len(node_r[key]) == 1:
                return self.type_of(node_r[key][0], hint, usage)
        t = node_r.get("type")
        if isinstance(t, list):  # OpenAPI 3.1: ["string", "null"]
            t = next((x for x in t if x != "null"), "any")
        if t == "array":
            return f"array<{self.type_of(node_r.get('items') or {}, hint + '[]', usage)}>"
        if t == "object" or "properties" in node_r:
            sname = name or hint
            self.object_schema(sname, node_r, usage)
            return f"object:{sname}"
        return str(t or "any")

    def object_schema(self, name: str, node: dict, usage: str) -> Schema:
        s = self.schemas.get(name)
        first = s is None
        if s is None:
            s = self.schemas[name] = Schema(name)
        if usage == "request":
            if s.in_request and not first:
                return s
            s.in_request = True
        else:
            if s.in_response and not first:
                return s
            s.in_response = True
        node = self.resolve(node)
        props, required = dict(node.get("properties") or {}), set(node.get("required") or [])
        for part in node.get("allOf") or []:
            part = self.resolve(part)
            props.update(part.get("properties") or {})
            required |= set(part.get("required") or [])
        for pname, pnode in props.items():
            pr = self.resolve(pnode) or {}
            s.props[pname] = Prop(
                pname,
                self.type_of(pnode, f"{name}.{pname}", usage),
                pname in required,
                tuple(str(v) for v in pr.get("enum") or ()),
                (pnode if isinstance(pnode, dict) else {}).get("x-renamed-from") or pr.get("x-renamed-from"),
            )
        return s

    def body_schema(self, content: dict | None, hint: str, usage: str) -> str | None:
        if not content:
            return None
        media = content.get("application/json") or next(iter(content.values()), None) or {}
        if "schema" not in media:
            return None
        t = self.type_of(media["schema"], hint, usage)
        m = re.search(r"object:([^>]+)", t)
        return m.group(1) if m else None

    def load(self) -> Spec:
        ops: dict[tuple[str, str], Operation] = {}
        for path, item in (self.doc.get("paths") or {}).items():
            item = self.resolve(item) or {}
            shared = item.get("parameters") or []
            for method in METHODS:
                op = item.get(method)
                if not op:
                    continue
                op_id = op.get("operationId")
                hint = op_id or f"{method}{re.sub(r'[^A-Za-z0-9]+', '_', path)}"
                params: dict[tuple[str, str], Param] = {}
                for p in [*shared, *(op.get("parameters") or [])]:
                    p = self.resolve(p)
                    loc = p.get("in", "query")
                    params[(loc, p["name"])] = Param(
                        p["name"],
                        loc,
                        self.type_of(p.get("schema") or {}, f"{hint}.{p['name']}", "request"),
                        bool(p.get("required")) or loc == "path",
                        p.get("x-renamed-from"),
                    )
                body = self.resolve(op.get("requestBody")) or {}
                req = self.body_schema(body.get("content"), f"{hint}.request", "request")
                resps = {}
                for status, resp in (op.get("responses") or {}).items():
                    resp = self.resolve(resp) or {}
                    name = self.body_schema(resp.get("content"), f"{hint}.response{status}", "response")
                    if name:
                        resps[str(status)] = name
                o = Operation(method, path, op_id, params, req, resps, op.get("x-renamed-from"))
                ops[o.key] = o
        for name, node in self.components.items():  # unused components are still part of the contract
            if name not in self.schemas and (self.resolve(node) or {}).get("type", "object") == "object":
                self.object_schema(name, node, "response")
        info = self.doc.get("info") or {}
        return Spec(str(info.get("title", "API")), str(info.get("version", "?")), ops, self.schemas, self.doc)


def load(source: str | dict) -> Spec:
    doc = source if isinstance(source, dict) else read_document(source)
    if isinstance(doc, dict) and "swagger" in doc:
        raise ValueError("Swagger 2.0 is not supported; convert the spec to OpenAPI 3 first")
    if not isinstance(doc, dict) or "paths" not in doc:
        raise ValueError("not an OpenAPI document (no 'paths')")
    return _Loader(doc).load()
