"""A fake Ledgerly server driven by an OpenAPI file: it rejects requests the spec
does not allow and answers with the spec's examples. Point LEDGERLY_SPEC at
spec-v1.yaml or spec-v2.yaml to test the client against either version."""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parents[2]


class ApiError(Exception):
    pass


class FakeLedgerly:
    def __init__(self, spec_path: str | None = None):
        path = spec_path or os.environ.get("LEDGERLY_SPEC") or str(HERE / "spec-v1.yaml")
        self.doc = yaml.safe_load(Path(path).read_text(encoding="utf8"))
        self.schemas = self.doc["components"]["schemas"]

    def _schema(self, node):
        return self.schemas[node["$ref"].rsplit("/", 1)[1]] if "$ref" in node else node

    def _example(self, node):
        node = self._schema(node)
        if node.get("type") == "array":
            return [self._example(node["items"]) for _ in range(2)]
        if node.get("type") == "object":
            return {k: self._example(v) for k, v in node.get("properties", {}).items()}
        return node.get("example")

    def __call__(self, method, path, query, body):
        for template, item in self.doc["paths"].items():
            if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path) and method.lower() in item:
                op = item[method.lower()]
                break
        else:
            raise ApiError(f"404 {method} {path}")
        allowed = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
        unknown = set(query or {}) - allowed
        if unknown:
            raise ApiError(f"400 unknown query parameters {sorted(unknown)}")
        if "requestBody" in op:
            schema = self._schema(op["requestBody"]["content"]["application/json"]["schema"])
            missing = set(schema.get("required", [])) - set(body or {})
            extra = set(body or {}) - set(schema["properties"])
            if missing or extra:
                raise ApiError(f"400 missing {sorted(missing)} unknown {sorted(extra)}")
        status, resp = next(iter(op["responses"].items()))
        return self._example(resp["content"]["application/json"]["schema"])
