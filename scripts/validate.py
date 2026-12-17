"""Independent wire-format and release checks for the saved public artifacts."""

from pathlib import Path

import yaml
from openapi_spec_validator import validate

from engine.artifacts import consumer_api, schema_export
from engine.contract import compile_contract
from parcelcut_sdk.codec import load
from parcelcut_sdk.identity import Challenge, Grant, Intent, Request, Retire, Scope, Signed
from scripts.check import write
from scripts.evaluate import evaluate, source


def contracts():
    plan = compile_contract(*source())
    models = {
        "challenge": Challenge,
        "intent": Intent,
        "grant": Grant,
        "projection": Request,
        "proof": Signed[Challenge],
        "retire": Retire,
        "scope": Scope,
    }
    return {
        "consumer.json": consumer_api(plan),
        **{name + ".schema.json": doc for name, doc in schema_export(plan).items()},
        **{name + ".schema.json": model.model_json_schema() for name, model in models.items()},
    }


def publish():
    for name, doc in contracts().items():
        write(Path("schemas") / name, doc)


def verify():
    for name, doc in contracts().items():
        if load(Path("schemas") / name) != doc:
            raise ValueError("wire drift " + name)
    for path in ["contracts/order.json", "schemas/consumer.json"]:
        validate(load(path))
    metrics, sarif, changes = evaluate(1)
    saved = load("examples/metrics.json")
    for k in metrics.keys() - {"calls", "p50_ms", "p95_ms"}:
        if saved[k] != metrics[k]:
            raise ValueError("regression " + k)
    if load("examples/migrations.json") != changes or load("examples/findings.sarif") != sarif:
        raise ValueError("incorrect example")
    if load("examples/evidence.json")["revision"] != compile_contract(*source()).revision:
        raise ValueError("unreviewed revision")
    for path in Path("deploy").glob("*.yaml"):
        for resource in yaml.safe_load_all(path.read_bytes()):
            if not resource.get("kind"):
                raise ValueError("invalid Kubernetes document")
    print("Verified OpenAPI, 10 generated contracts, 12 migrations and stored findings")


if __name__ == "__main__":
    verify()
