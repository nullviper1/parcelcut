from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.server import factory
from app.site import read_config
from app.store import Store
from parcelcut_sdk import merchant
from parcelcut_sdk.codec import load
from parcelcut_sdk.identity import read_key
from scripts.check import review
from scripts.evaluate import candidate, source
from scripts.provision import approve, demo
from scripts.validate import verify


def test_installed_profile_and_key_separation(tmp_path, monkeypatch):
    root = tmp_path / "trial"
    demo(root)
    for name, path in [
        ("PC_CONFIG", "config"),
        ("PC_PIN", "root.pub"),
        ("PC_DATABASE_FILE", "database"),
    ]:
        monkeypatch.setenv(name, str(root / path))
    plan, roster = read_config(root / "config", root / "root.pub")
    ledger = Store((root / "database").read_text(), roster)
    ledger.initialize()
    ledger.close()
    with TestClient(factory()) as http:
        args = {"actor": "north-assistant", "config": root / "config", "pin": root / "root.pub"}
        with pytest.raises(ValueError):
            merchant(http, **args, private_key=root / "agents/north-returns.key")
        api = merchant(http, **args, private_key=root / "agents/north-assistant.key")
        assert (
            api.project("status", 41, 9001, load("fixtures/order.json"))["status"] == "processing"
        )
        assert http.get("/ready").headers["x-parcelcut-revision"] == plan.revision


def test_rollback_retains_retired_members(tmp_path):
    from app.server import make
    from app.store import Offline
    from parcelcut_sdk.client import Merchant

    root = tmp_path / "org"
    demo(root)
    old, people = read_config(root / "config", root / "root.pub")
    db = (root / "database").read_text()
    ledger = Store(db, people)
    ledger.initialize()
    with TestClient(make(old, ledger)) as http:
        Merchant(http, people, "north-admin", read_key(root / "agents/north-admin.key")).retire(
            "north-assistant"
        )
    new = approve(
        *candidate(source(), "private"),
        load(root / "members.json"),
        read_key(root / "approver/offline.key"),
        root / "candidate",
    )
    candidate_store = Store(db, new)
    with pytest.raises(Offline):
        candidate_store.initialize()
    candidate_store.close()
    restored = Store(db, people)
    with TestClient(make(old, restored)) as http:
        assert (
            Merchant(
                http, people, "north-auditor", read_key(root / "agents/north-auditor.key")
            ).read("metrics")["retired"]
            == 1
        )


def test_invalid_profile_holds_cli(tmp_path):
    out = tmp_path / "report"
    spec, policy = source()
    spec["openapi"] = "3.0.3"
    assert not review(*source(), spec, policy, out)
    assert not load(out / "changes.json")["eligible"] and not (out / "consumer.json").exists()
    assert load(out / "changes.sarif")["runs"][0]["results"][0]["level"] == "error"


def test_examples_and_consumer_specs():
    verify()
    assert len(list(Path("schemas").glob("*.json"))) == 10
