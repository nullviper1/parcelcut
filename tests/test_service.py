import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.server import make
from app.site import read_config
from app.store import Forbidden, Offline, Store, audit, config
from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.codec import encode, fingerprint, load
from parcelcut_sdk.identity import Intent, Request, read_key, sign
from scripts.provision import demo


@pytest.fixture
def site(tmp_path):
    demo(tmp_path / "org")
    root = tmp_path / "org"
    p, r = read_config(root / "config", root / "root.pub")
    t = [1000]
    s = Store((root / "database").read_text(), r, lambda: t[0])
    s.initialize()
    with TestClient(make(p, s)) as c:

        def client(actor):
            return Merchant(c, r, actor, read_key(root / "agents" / (actor + ".key")))

        yield c, s, p, client, t, root


def body():
    return Request(
        store="north",
        customer_id=41,
        order_id=9001,
        order=load("fixtures/order.json"),
        purpose="status",
    )


def post(c, g, data):
    return c.post("/v1/project", json=data, headers={"Authorization": "Bearer " + g.token})


def test_projection_http(site):
    c, s, p, client, t, root = site
    q = body().model_dump()
    q["order"]["unknown_extension"] = "value"
    a = client("north-assistant")
    g = a.authorize("status", q)
    res = post(c, g, q)
    assert res.status_code == 200
    assert res.headers["x-parcelcut-unclassified"] == "1"
    assert res.headers["x-parcelcut-risk"] == "10"
    assert res.headers["cache-control"] == "no-store"
    assert set(res.json()) == {"date_created_gmt", "number", "status"}
    assert post(c, g, q).status_code == 403
    q["customer_id"] = 22
    r = post(c, a.authorize("status", q), q)
    assert r.status_code == 409 and "data" not in r.json() and "R2" in r.json()["rules"]
    log = client("north-auditor").read("audit")["events"]
    assert all(e["store"] == "north" for e in log)
    assert {"released", "held"} <= {e["code"] for e in log}
    # An already-spent opaque grant cannot identify a store. Keep the refusal
    # in the operator ledger without attributing it to an unverified customer.
    with s.engine.connect() as db:
        assert db.scalar(select(audit.c.store).where(audit.c.code == "refused")) == "unknown"
    assert all(e["code"] != "refused" for e in log)
    raw = (root / "ledger.db").read_bytes()
    for private in (b"qa@example.invalid", b"Canvas roll", b"Synthetic street", g.token.encode()):
        assert private not in raw


@pytest.mark.parametrize(
    "role,action",
    [
        ("assistant", "returns"),
        ("returns", "status"),
        ("auditor", "retire"),
        ("admin", "status"),
        ("assistant", "metrics"),
    ],
)
def test_role_boundary(site, role, action):
    client = site[3]
    with pytest.raises(httpx.HTTPStatusError) as e:
        client("north-" + role).authorize(action, {})
    assert e.value.response.status_code == 403


def test_store_isolation_and_binding(site):
    c, s, p, client, t, root = site
    other = client("coast-assistant")
    q = body().model_dump()
    g = other.authorize("status", q)
    assert post(c, g, q).status_code == 403
    a = client("north-assistant")
    g = a.authorize("status", q)
    assert post(c, g, {**q, "order_id": 2}).status_code == 403
    assert post(c, g, q).status_code == 403
    with pytest.raises(httpx.HTTPStatusError):
        client("coast-admin").retire("north-returns")
    assert client("north-auditor").read("metrics")["retired"] == 0


def test_retirement_across_workers(site):
    c, s, p, client, t, root = site
    second = Store((root / "database").read_text(), s.roster, s.clock)
    a = client("north-assistant")
    q = body()
    g = a.authorize("status", q.model_dump())
    challenge = second.issue(
        Intent(store="north", actor=a.actor, action="status", digest=fingerprint(q.model_dump()))
    )
    client("north-admin").retire(a.actor)
    with pytest.raises(Forbidden):
        second.invoke(g.token, "status", q, p)
    with pytest.raises(Forbidden):
        second.exchange(sign(challenge, a.key))
    second.initialize()
    with pytest.raises(Forbidden):
        second.issue(
            Intent(
                store="north", actor=a.actor, action="status", digest=fingerprint(q.model_dump())
            )
        )
    assert client("coast-assistant").project("status", 41, 9001, q.order)["number"] == "9001"
    second.close()


@pytest.mark.parametrize("age,success", [(29, True), (30, False), (31, False)])
def test_proof_window(site, age, success):
    c, s, p, client, t, root = site
    a = client("north-auditor")
    intent = Intent(
        store=a.store, actor=a.actor, action="audit", digest=fingerprint({"store": "north"})
    )
    challenge = s.issue(intent)
    t[0] += age
    proof = sign(challenge, a.key)
    assert (c.post("/v1/exchange", json=proof.model_dump()).status_code == 200) == success
    assert c.post("/v1/exchange", json=proof.model_dump()).status_code == 403


def test_wrong_proof_burns_nonce(site):
    c, s, p, client, t, root = site
    a = client("north-auditor")
    intent = Intent(
        store=a.store, actor=a.actor, action="audit", digest=fingerprint({"store": "north"})
    )
    challenge = s.issue(intent)
    for key in [client("coast-auditor").key, a.key]:
        with pytest.raises(Forbidden):
            s.exchange(sign(challenge, key))


@pytest.mark.parametrize("age,success", [(44, True), (45, False), (46, False)])
def test_grant_window(site, age, success):
    c, s, p, client, t, root = site
    q = body().model_dump()
    g = client("north-assistant").authorize("status", q)
    t[0] += age
    assert (post(c, g, q).status_code == 200) == success


def race(s, a, p):
    q = body()
    c = s.issue(
        Intent(store=a.store, actor=a.actor, action="status", digest=fingerprint(q.model_dump()))
    )
    proof = sign(c, a.key)

    def once(f):
        try:
            return f()
        except Forbidden:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        grants = [r for r in pool.map(lambda _: once(lambda: s.exchange(proof)), range(8)) if r]
        assert len(grants) == 1
        responses = list(
            pool.map(lambda _: once(lambda: s.invoke(grants[0].token, "status", q, p)), range(8))
        )
        assert sum(r is not None and r.accepted for r in responses) == 1


def test_atomic_concurrency(site):
    c, s, p, client, t, root = site
    race(s, client("north-assistant"), p)


def test_bounded_challenges(site):
    c, s, p, client, t, root = site
    intent = Intent(
        store="north",
        actor="north-auditor",
        action="metrics",
        digest=fingerprint({"store": "north"}),
    )
    for _ in range(64):
        s.issue(intent)
    with pytest.raises(Forbidden):
        s.issue(intent)
    t[0] += 30
    assert s.issue(intent).expires == 1060


@pytest.mark.parametrize("route", ["metrics", "audit", "retire", "project"])
def test_protected(site, route):
    c = site[0]
    q = {"store": "north"}
    if route == "retire":
        q["member"] = "north-assistant"
    if route == "project":
        q = body().model_dump()
    assert c.post("/v1/" + route, json=q).status_code == 403


def test_redaction_and_caps(site):
    c = site[0]
    for content, expected in [
        (b'{"private":"hidden"}', 422),
        (b" " * 262145, 413),
        (b'{"x":0,"x":1}', 422),
    ]:
        res = c.post("/v1/project", content=content, headers={"content-type": "application/json"})
        assert res.status_code == expected and "hidden" not in res.text
    assert c.post("/v1/project", content=b"{}").status_code == 415


def test_failed_schema_and_recovery(site, tmp_path):
    c, s, p, client, t, root = site
    client("north-admin").retire("north-assistant")
    backup = tmp_path / "saved.db"
    with (
        closing(sqlite3.connect(root / "ledger.db")) as db,
        closing(sqlite3.connect(backup)) as target,
    ):
        db.backup(target)
    with s.engine.begin() as db:
        db.execute(update(config).values(version=20))
    assert c.get("/ready").status_code == 503
    assert c.get("/live").status_code == 200
    assert c.post("/v1/metrics", json={"store": "north"}).status_code == 503
    other = Store("sqlite:///" + backup.resolve().as_posix(), s.roster, s.clock)
    other.ready()
    with other.engine.connect() as db:
        assert (
            db.scalar(select(audit.c.reference).where(audit.c.action == "retire"))
            == "north-assistant"
        )
    with pytest.raises(Forbidden):
        other.issue(
            Intent(store="north", actor="north-assistant", action="status", digest="0" * 64)
        )
    other.close()


@pytest.mark.parametrize("part", ["roster", "access", "order"])
def test_modified_site_rejected(site, part):
    root = site[-1]
    dest = root / "config" / (part + ".json")
    raw = load(dest)
    if part == "roster":
        raw["data"]["site"] = "newsite"
    else:
        raw["version"] = "updated"
    dest.write_bytes(encode(raw))
    with pytest.raises(ValueError):
        read_config(root / "config", root / "root.pub")


def test_no_plaintext_remote():
    with pytest.raises(ValueError):
        connection("http://example.invalid")
    with pytest.raises(ValueError):
        connection("https://example.invalid", context=False)


def test_missing_deployment(site):
    c, s, p, client, t, root = site
    altered = s.roster.model_copy(update={"site": "destination"})
    store = Store((root / "database").read_text(), altered)
    with pytest.raises(Offline):
        store.initialize()
    store.close()


def test_postgres_replica_race_when_provisioned(site):
    if "PC_RACE_DATABASE" not in os.environ:
        # Run a second independent SQLite pool in local-only installations.
        url = (site[-1] / "database").read_text()
    else:
        url = os.environ["PC_RACE_DATABASE"]
    other = Store(url, site[1].roster, site[1].clock)
    try:
        other.initialize()
        race(other, site[3]("north-assistant"), site[2])
    finally:
        other.close()
