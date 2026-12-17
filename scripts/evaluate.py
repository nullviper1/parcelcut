"""Evaluate full synthetic orders, their exact expected outputs and independently authored migrations."""

import json
import math
import sys
from copy import deepcopy
from pathlib import Path
from time import perf_counter_ns

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.artifacts import sarif
from engine.contract import compare, compile_contract
from engine.project import project
from parcelcut_sdk.codec import encode, load
from scripts.check import write


def source():
    return load("contracts/order.json"), load("contracts/access.json")


def baseline(order, purpose):
    """A maintained static nested mapping. It selects fields but has no schema-change gate."""
    if purpose == "status":
        return {k: order[k] for k in ("number", "status", "date_created_gmt")}
    if purpose == "returns":
        return {
            "number": order["number"],
            "status": order["status"],
            "line_items": [
                {"product_id": line["product_id"], "quantity": line["quantity"]}
                for line in order["line_items"]
            ],
        }
    raise ValueError("unknown use")


def candidate(base, edit):
    spec, views = deepcopy(base)
    order = spec["components"]["schemas"]["Order"]
    item = spec["components"]["schemas"]["Item"]
    props = order["properties"]
    match edit:
        case "private":
            props["staff_note"] = {"type": "string"}
        case "billing":
            del props["billing"]["properties"]["phone"]
        case "changed":
            props["status"] = {"type": "integer"}
        case "optional":
            item["required"].remove("quantity")
        case "missing":
            item["required"].remove("product_id")
            del item["properties"]["product_id"]
        case "broad":
            order["required"].append("total")
            views["views"]["status"].append("/total")
        case "lost":
            views["views"]["returns"].remove("/number")
        case "cap":
            props["line_items"]["maxItems"] = 25
        case "narrow":
            props["status"]["enum"].remove("completed")
        case "id":
            order["required"].remove("customer_id")
        case "description":
            props["number"]["description"] = "Display number"
        case "unchanged":
            pass
        case _:
            raise ValueError("unknown fixture")
    return spec, views


def migration_suite():
    import jsonschema_rs

    base = source()
    plan = compile_contract(*base)
    old = load("fixtures/order.json")
    results = []
    for test in load("fixtures/migrations.json"):
        spec, views = candidate(base, test["edit"])
        diff = compare(plan, spec, views)
        # Common CI baseline: check a known good order against the new response
        # schema and confirm the existing application mapping still works.
        from engine.contract import expand

        sample_valid = jsonschema_rs.Draft202012Validator(expand(spec)).is_valid(old)
        snapshots_match = all(plan.validators[p].is_valid(baseline(old, p)) for p in plan.schemas)
        results.append(
            {
                **test,
                "baseline": sample_valid and snapshots_match,
                "observed": diff["eligible"],
                "changes": diff["changes"],
            }
        )
    return results


def pct(data, fraction):
    return round(sorted(data)[math.ceil(len(data) * fraction) - 1], 4)


def evaluate(rounds=50):
    plan = compile_contract(*source())
    tests = load("fixtures/benchmark_data.json")
    counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    failures = []
    timings = []
    findings = []
    raw = out = 0
    for iteration in range(rounds):
        for case in tests:
            order = case["order"]
            start = perf_counter_ns()
            result = project(plan, case["purpose"], 41, 9001, order, authorized=case["approved"])
            timings.append((perf_counter_ns() - start) / 1e6)
            if iteration:
                continue
            goal = case["expect"]["allow"]
            counts[
                ("t" if result.accepted == goal else "f") + ("n" if result.accepted else "p")
            ] += 1
            wanted = baseline(order, case["purpose"]) if goal else None
            if (
                result.accepted != goal
                or result.data != wanted
                or sorted(result.gaps) != case["expect"]["rules"]
            ):
                failures.append(case["id"])
            if result.accepted:
                raw += len(encode(order))
                out += len(encode(result.data))
            findings.extend(
                (rule, rule != "R5", msg, case["id"]) for rule, msg in result.gaps.items()
            )
    migrations = migration_suite()
    for row in migrations:
        if row["eligible"] != row["observed"]:
            failures.append(row["edit"])
    tp = counts["tp"]
    stats = {
        "cases": len(tests),
        **counts,
        "precision": tp / max(1, tp + counts["fp"]),
        "recall": tp / max(1, tp + counts["fn"]),
        "f1": 2 * tp / max(1, 2 * tp + counts["fp"] + counts["fn"]),
        "p50_ms": pct(timings, 0.5),
        "p95_ms": pct(timings, 0.95),
        "calls": len(timings),
        "input_bytes": raw,
        "output_bytes": out,
        "migrations": len(migrations),
        "unsafe": sum(not r["eligible"] for r in migrations),
        "baseline_missed": sum(r["baseline"] and not r["eligible"] for r in migrations),
        "gate_missed": sum(r["observed"] and not r["eligible"] for r in migrations),
        "mismatches": failures,
    }
    return stats, sarif(findings), migrations


if __name__ == "__main__":
    stats, results, migrations = evaluate()
    for name, doc in [
        ("metrics.json", stats),
        ("findings.sarif", results),
        ("migrations.json", migrations),
    ]:
        write(Path("reports") / name, doc)
    print(json.dumps(stats, indent=2))
    if stats["mismatches"] or stats["cases"] != 20:
        raise SystemExit(1)
