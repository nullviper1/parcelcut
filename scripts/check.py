"""Compile a policy and compare its candidate revision. Nonzero status keeps the old version."""

import argparse
import json
from pathlib import Path

from engine.artifacts import consumer_api, sarif, schema_export
from engine.contract import compare, compile_contract
from parcelcut_sdk.codec import load


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n", encoding="utf8", newline="\n")


def review(spec, access, next_spec, next_access, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        plan = compile_contract(spec, access)
        delta = compare(plan, next_spec, next_access)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        write(out / "changes.json", {"eligible": False, "reason": "unsupported_contract"})
        write(
            out / "changes.sarif",
            sarif([("R1", True, "Unsupported or ambiguous contract", "contract")]),
        )
        return False
    write(out / "changes.json", delta)
    findings = [
        (
            "R1"
            if e["change"] in {"identity_changed", "expanded_access"}
            else "R5"
            if not e["blocks"]
            else "R3",
            e["blocks"],
            e["change"],
            e["scope"] + e["path"],
        )
        for e in delta["changes"]
    ]
    write(out / "changes.sarif", sarif(findings))
    if delta["eligible"]:
        candidate = compile_contract(next_spec, next_access)
        for key, doc in schema_export(candidate).items():
            write(out / (key + ".schema.json"), doc)
        write(out / "consumer.json", consumer_api(candidate))
    return delta["eligible"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--current", type=Path, default=Path("contracts"))
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if a.out.exists():
        p.error("select an unused output directory")
    try:
        ok = review(
            load(a.current / "order.json"),
            load(a.current / "access.json"),
            load(a.candidate / "order.json"),
            load(a.candidate / "access.json"),
            a.out,
        )
    except (OSError, ValueError):
        p.error("invalid or unavailable input")
    print("Eligible for review" if ok else "Hold revision", a.out)
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
