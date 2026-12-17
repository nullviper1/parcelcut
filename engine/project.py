"""Serialize only what is explicitly selected. Never emit a partial order on failure."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from engine.contract import Plan
from parcelcut_sdk.codec import bounds

RULES = {
    "R1": (25, "Approved store, scope and revision"),
    "R2": (25, "Verified customer and order match"),
    "R3": (20, "Required fields and cardinality"),
    "R4": (20, "Closed output and semantic validation"),
    "R5": (10, "Unclassified input fields omitted"),
}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool
    data: dict[str, Any] | None
    risk: int
    gaps: dict[str, str]
    unclassified: int


def decide(gaps, data=None, unknown=0):
    allowed = not set(gaps).difference({"R5"})
    return Decision(
        accepted=allowed,
        data=data if allowed else None,
        risk=sum(RULES[k][0] for k in gaps),
        gaps=gaps,
        unclassified=unknown,
    )


def extras(node, value):
    if node["type"] == "object" and isinstance(value, dict):
        props = node["properties"]
        return sum(extras(props[k], v) if k in props else 1 for k, v in value.items())
    if node["type"] == "array" and isinstance(value, list):
        return sum(extras(node["items"], item) for item in value)
    return 0


def select(node, value):
    kind = node["type"]
    if kind == "object":
        if type(value) is not dict:
            raise ValueError("object")
        return {k: select(v, value[k]) for k, v in node["properties"].items()}
    if kind == "array":
        if type(value) is not list or not node["minItems"] <= len(value) <= node["maxItems"]:
            raise ValueError("cardinality")
        return [select(node["items"], entry) for entry in value]
    if type(value) is not {"boolean": bool, "integer": int, "string": str}[kind]:
        raise ValueError("type")
    return value


def project(
    plan: Plan, purpose: str, customer: int, order_id: int, order: dict, *, authorized=True
):
    gaps = {}
    if not authorized or purpose not in plan.schemas:
        gaps["R1"] = "unapproved_purpose_or_revision"
    try:
        bounds(order)
        if type(order) is not dict:
            raise ValueError("order")
    except (ValueError, TypeError):
        return decide(
            {
                **gaps,
                "R2": "identity_unavailable",
                "R3": "invalid_structure",
                "R4": "unverified",
                "R5": "inventory_unavailable",
            }
        )
    ids = (customer, order_id, order.get("customer_id"), order.get("id"))
    if not all(type(v) is int and 1 <= v <= 2147483647 for v in ids) or ids[:2] != ids[2:]:
        gaps["R2"] = "owner_or_order_mismatch"
    unknown = extras(plan.tree, order)
    if unknown:
        gaps["R5"] = "unknown_fields_dropped"
    if "R1" in gaps or "R2" in gaps:
        return decide({**gaps, "R3": "not_evaluated", "R4": "not_evaluated"}, unknown=unknown)
    try:
        data = select(plan.schemas[purpose], order)
    except (KeyError, ValueError, TypeError):
        return decide(
            {**gaps, "R3": "missing_or_invalid_field", "R4": "unverified"}, unknown=unknown
        )
    if not plan.validators[purpose].is_valid(data):
        gaps["R4"] = "output_constraint"
    if "date_created_gmt" in data:
        try:
            datetime.strptime(data["date_created_gmt"], "%Y-%m-%dT%H:%M:%S")
        except (ValueError, TypeError):
            gaps["R4"] = "calendar_constraint"
    return decide(gaps, data, unknown)
