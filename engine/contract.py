"""Compile scalar permissions into minimal closed object/array schemas and a structural diff."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal

import jsonschema_rs
from pydantic import BaseModel, ConfigDict, Field, model_validator

from parcelcut_sdk.codec import bounds, fingerprint

NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,62}")
POINTER = re.compile(r"(?:/(?:[a-zA-Z][a-zA-Z0-9_]{0,62}|\*)){1,10}")
FIELDS = {
    "string": {"minLength", "maxLength", "enum", "pattern"},
    "integer": {"minimum", "maximum", "enum"},
    "boolean": set(),
}
IDENTITY = ("/id", "/customer_id")


class Policy(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["pc/1"]
    operation: Literal["getOrder"]
    views: dict[
        Literal["status", "returns"], Annotated[list[str], Field(min_length=1, max_length=32)]
    ]

    @model_validator(mode="after")
    def unique(self):
        if set(self.views) != {"status", "returns"}:
            raise ValueError("both purposes required")
        for paths in self.views.values():
            if len(paths) != len(set(paths)) or any(not POINTER.fullmatch(p) for p in paths):
                raise ValueError("ambiguous paths")
        return self


@dataclass(frozen=True)
class Plan:
    revision: str
    tree: dict
    schemas: dict
    validators: dict
    inventory: dict


def expand(spec):
    """Resolve a strict OpenAPI profile locally. Bound expansion independently of document size."""
    bounds(spec)
    if spec.get("openapi") not in {"3.1.0", "3.1.1", "3.1.2"}:
        raise ValueError("OpenAPI 3.1 required")
    try:
        get = spec["paths"]["/wc/v3/orders/{id}"]["get"]
        if get["operationId"] != "getOrder":
            raise ValueError("operation mismatch")
        source = get["responses"]["200"]["content"]["application/json"]["schema"]
    except (KeyError, TypeError):
        raise ValueError("order operation missing") from None
    limit = 512

    def visit(raw, depth=0):
        nonlocal limit
        limit -= 1
        if limit < 0 or depth > 15 or not isinstance(raw, dict):
            raise ValueError("invalid or recursive schema")
        if "$ref" in raw:
            ref = raw["$ref"]
            prefix = "#/components/schemas/"
            if (
                len(raw) != 1
                or not isinstance(ref, str)
                or not ref.startswith(prefix)
                or not NAME.fullmatch(ref[len(prefix) :])
            ):
                raise ValueError("only local named schema references")
            try:
                definition = spec["components"]["schemas"][ref[len(prefix) :]]
            except (KeyError, TypeError):
                raise ValueError("unresolved reference") from None
            return visit(definition, depth + 1)
        node = {k: v for k, v in raw.items() if k not in {"title", "description", "example"}}
        kind = node.get("type")
        if kind == "object":
            if set(node) - {
                "type",
                "properties",
                "required",
                "additionalProperties",
            } or not isinstance(node.get("properties"), dict):
                raise ValueError("unsupported object semantics")
            if type(node.get("additionalProperties", True)) is not bool:
                raise ValueError("open maps not supported")
            props = node["properties"]
            if not all(NAME.fullmatch(n) for n in props):
                raise ValueError("unsupported property")
            required = node.get("required", [])
            if (
                not isinstance(required, list)
                or not all(isinstance(k, str) and k in props for k in required)
                or len(set(required)) != len(required)
            ):
                raise ValueError("invalid required fields")
            return dict(
                type="object",
                properties={k: visit(v, depth + 1) for k, v in props.items()},
                required=sorted(required),
            )
        if kind == "array":
            if set(node) - {"type", "items", "minItems", "maxItems"} or "items" not in node:
                raise ValueError("unsupported array")
            cap = node.get("maxItems", 250)
            low = node.get("minItems", 0)
            if type(cap) is not int or type(low) is not int or not 0 <= low <= cap <= 1000:
                raise ValueError("bad cardinality")
            return dict(
                type="array", items=visit(node["items"], depth + 1), minItems=low, maxItems=cap
            )
        if not isinstance(kind, str) or kind not in FIELDS or set(node) - FIELDS[kind] - {"type"}:
            raise ValueError("unsupported scalar constraint")
        if "pattern" in node and (
            not isinstance(node["pattern"], str) or len(node["pattern"]) > 200
        ):
            raise ValueError("unsupported pattern")
        if "enum" in node and (
            not isinstance(node["enum"], list)
            or not node["enum"]
            or not all(type(x) is {"string": str, "integer": int}[kind] for x in node["enum"])
        ):
            raise ValueError("invalid enumeration")
        jsonschema_rs.Draft202012Validator(node)
        return node

    tree = visit(source)
    if tree["type"] != "object":
        raise ValueError("order must be an object")
    return tree


def leaves(tree):
    paths = {}

    def walk(n, prefix, parents):
        if n["type"] == "object":
            for key, sub in n["properties"].items():
                walk(sub, prefix + "/" + key, parents + [{"required": key in n["required"]}])
        elif n["type"] == "array":
            walk(
                n["items"], prefix + "/*", parents + [{k: v for k, v in n.items() if k != "items"}]
            )
        else:
            paths[prefix] = {"scalar": n, "context": parents}

    walk(tree, "", [])
    return paths


def narrow(node, paths):
    if node["type"] == "object":
        fields = {}
        for k, sub in node["properties"].items():
            selected = [p[1:] for p in paths if p[0] == k]
            if selected:
                fields[k] = narrow(sub, selected)
        return dict(
            type="object", properties=fields, required=sorted(fields), additionalProperties=False
        )
    if node["type"] == "array":
        return {**node, "items": narrow(node["items"], [p[1:] for p in paths])}
    return dict(node)


def compile_contract(spec, access) -> Plan:
    policy = Policy.model_validate(access)
    source = expand(spec)
    index = leaves(source)
    for p in IDENTITY:
        if (
            index.get(p, {}).get("scalar", {}).get("type") != "integer"
            or p[1:] not in source["required"]
        ):
            raise ValueError("identity contract missing")
    views = {}
    for purpose, paths in policy.views.items():
        if not set(paths) <= set(index) or set(paths).intersection(IDENTITY):
            raise ValueError("only known non-identity leaves may be selected")
        if any(c.get("required") is False for p in paths for c in index[p]["context"]):
            raise ValueError("selected outputs must be required in source")
        views[purpose] = narrow(source, [p[1:].split("/") for p in sorted(paths)])
    return Plan(
        fingerprint({"source": spec, "policy": access}),
        source,
        views,
        {k: jsonschema_rs.Draft202012Validator(v) for k, v in views.items()},
        index,
    )


def compare(current: Plan, spec: dict, access: dict):
    """Fail closed on any selected-leaf change. Explain unrelated additions separately."""
    candidate = leaves(expand(spec))
    views = Policy.model_validate(access).views
    items = []
    used = set(IDENTITY)

    def mark(scope, path, status, block=True):
        items.append(dict(scope=scope, path=path, change=status, blocks=block))

    for key, view in sorted(current.schemas.items()):
        previous = set(leaves(view))
        proposed = set(views[key])
        used.update(previous | proposed)
        for p in sorted(previous | proposed):
            if p not in previous:
                mark(key, p, "expanded_access")
            if p not in proposed:
                mark(key, p, "consumer_field_lost")
            if p not in candidate:
                mark(key, p, "source_missing")
            elif p in previous and current.inventory[p] != candidate[p]:
                mark(key, p, "shape_changed")
    for p in IDENTITY:
        if current.inventory[p] != candidate.get(p):
            mark("all", p, "identity_changed")
    for p in sorted((current.inventory.keys() | candidate.keys()) - used):
        if current.inventory.get(p) != candidate.get(p):
            mark("none", p, "excluded", False)
    if not any(row["blocks"] for row in items):
        compile_contract(spec, access)
    return {
        "old": current.revision,
        "new": fingerprint({"source": spec, "policy": access}),
        "eligible": not any(row["blocks"] for row in items),
        "changes": items,
    }
