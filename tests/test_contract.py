import json
from copy import deepcopy

import jsonschema_rs
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from openapi_spec_validator import validate

from engine.artifacts import consumer_api
from engine.contract import compare, compile_contract
from engine.project import RULES, project
from parcelcut_sdk.codec import bounds, decode, load
from scripts.check import review
from scripts.evaluate import baseline, candidate, evaluate, source

BASE = source()
PLAN = compile_contract(*BASE)


def test_external_validators():
    validate(BASE[0])
    validate(consumer_api(PLAN))
    for purpose, schema in PLAN.schemas.items():
        validator = jsonschema_rs.Draft202012Validator(schema)
        output = project(PLAN, purpose, 41, 9001, load("fixtures/order.json")).data
        validator.validate(output)
        assert not validator.is_valid({**output, "extra": 0})
    assert sum(w for w, _ in RULES.values()) == 100


@pytest.mark.parametrize("purpose", ["status", "returns"])
@given(
    extra_key=st.from_regex(r"ext_[a-z]{1,12}", fullmatch=True),
    quantity=st.integers(1, 100),
    size=st.integers(1, 16),
)
@settings(max_examples=70, deadline=None)
def test_noninterference(purpose, extra_key, quantity, size):
    order = load("fixtures/order.json")
    order["line_items"] = [{"product_id": j + 1, "quantity": quantity} for j in range(size)]
    initial = baseline(order, purpose)
    # The projection must be invariant to changes in private columns and nested extension values.
    for line in order["line_items"]:
        line[extra_key] = [{"private": "synthetic"}]
    order[extra_key] = True
    order["billing"]["email"] = "unreleased@example.invalid"
    result = project(PLAN, purpose, 41, 9001, order)
    assert result.data == initial and result.risk == 10 and result.unclassified == size + 1


@pytest.mark.parametrize("index", range(12))
def test_migration_labels(index, tmp_path):
    row = load("fixtures/migrations.json")[index]
    spec, policy = candidate(BASE, row["edit"])
    validate(spec)
    out = tmp_path / "changes"
    assert review(*BASE, spec, policy, out) == row["eligible"]
    assert (out / "consumer.json").exists() == row["eligible"]
    if row["edit"] == "private":
        assert load(out / "changes.json")["changes"] == [
            {"scope": "none", "path": "/staff_note", "change": "excluded", "blocks": False}
        ]
    if not row["eligible"]:
        assert any(r["level"] == "error" for r in load(out / "changes.sarif")["runs"][0]["results"])


@pytest.mark.parametrize(
    "field",
    [
        "/billing",
        "/customer_id",
        "/id",
        "/line_items",
        "/line_items/*",
        "/status/x",
        "/missing",
        "/billing/email",
        "/status",
    ],
)
def test_invalid_selection(field):
    spec, policy = deepcopy(BASE)
    policy["views"]["status"].append(field)
    with pytest.raises(ValueError):
        compile_contract(spec, policy)


@pytest.mark.parametrize(
    "replacement",
    [
        {"$ref": "#/components/schemas/Order"},
        {"$ref": "https://example.invalid/absent"},
        {"type": "object", "oneOf": []},
        {"type": "array"},
        {"type": "string", "format": "email"},
        {"$ref": "#/components/schemas/Item", "nullable": True},
    ],
)
def test_strict_schema_profile(replacement):
    spec, policy = deepcopy(BASE)
    spec["components"]["schemas"]["Item"] = replacement
    with pytest.raises(ValueError):
        compile_contract(spec, policy)


def test_reordered_source_and_policy():
    spec, policy = deepcopy(BASE)
    policy["views"]["status"].reverse()
    spec["components"]["schemas"]["Order"]["required"].reverse()
    diff = compare(PLAN, spec, policy)
    assert diff["eligible"] and not diff["changes"]
    assert diff["new"] != diff["old"]


@pytest.mark.parametrize("count,allowed", [(0, True), (250, True), (251, False)])
def test_bounds(count, allowed):
    order = load("fixtures/order.json")
    order["line_items"] = [{"product_id": 4, "quantity": 1}] * count
    assert project(PLAN, "returns", 41, 9001, order).accepted == allowed


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":0,"a":1}',
        b" " * 262145,
        b'{"x":NaN}',
        b"[1e9999]",
        b"[" * 40 + b"]" * 40,
        b'{"big":9007199254740993}',
        b'{"q":"\\ud800"}',
    ],
)
def test_invalid_wire_input(raw):
    with pytest.raises(ValueError):
        decode(raw)


def test_report_no_data():
    stats, findings, details = evaluate(1)
    assert stats["cases"] == 20 and stats["tp"] == 12 and stats["tn"] == 8
    assert stats["precision"] == stats["recall"] == stats["f1"] == 1
    assert not stats["mismatches"] and not stats["gate_missed"]
    assert len(details) == 12 and stats["unsafe"] == 8 and stats["baseline_missed"] > 0
    assert "qa@example.invalid" not in json.dumps(findings)
    assert {r["ruleId"] for r in findings["runs"][0]["results"]} == set(RULES)


def test_unknown_identity_penalty():
    assert project(PLAN, "bad", 1, 2, None).risk == 100
    with pytest.raises(ValueError):
        bounds([0] * 1025)
