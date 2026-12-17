"""Decision record 01. The expected responses are deliberately independent of the compiler."""

import json
from pathlib import Path

import pytest


def example():
    from engine.contract import compile_contract

    return compile_contract(
        json.loads(Path("contracts/order.json").read_bytes()),
        json.loads(Path("contracts/access.json").read_bytes()),
    )


def test_two_purposes_keep_different_values():
    from engine.project import project

    contract = example()
    order = json.loads(Path("fixtures/order.json").read_bytes())
    assert project(contract, "status", 41, 9001, order).data == {
        "number": "9001",
        "status": "processing",
        "date_created_gmt": "2026-11-21T14:00:00",
    }
    assert project(contract, "returns", 41, 9001, order).data == {
        "number": "9001",
        "status": "processing",
        "line_items": [{"product_id": 721, "quantity": 2}, {"product_id": 314, "quantity": 1}],
    }


@pytest.mark.parametrize("change", ["owner", "order", "missing", "quantity"])
def test_incomplete_or_mismatched_order_never_returns_a_subset(change):
    from engine.project import project

    order = json.loads(Path("fixtures/order.json").read_bytes())
    if change == "owner":
        order["customer_id"] = 47
    elif change == "order":
        order["id"] = 9912
    elif change == "missing":
        del order["line_items"][1]["quantity"]
    else:
        order["line_items"][0]["quantity"] = True
    assert project(example(), "returns", 41, 9001, order).data is None
