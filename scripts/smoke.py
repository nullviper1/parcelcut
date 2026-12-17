"""Verify two stores, role retirement and persistence against the actual HTTP transport."""

import argparse
import os
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import uvicorn

from app.server import make
from app.site import read_config
from app.store import Store
from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.codec import load
from parcelcut_sdk.identity import read_key
from scripts.provision import demo


@contextmanager
def serve(plan, roster, url):
    db = Store(url, roster)
    db.initialize()
    server = uvicorn.Server(
        uvicorn.Config(
            make(plan, db),
            log_level="error",
            access_log=False,
            proxy_headers=False,
            timeout_graceful_shutdown=2,
        )
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(128)
        task = threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True)
        task.start()
        try:
            for _ in range(120):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("service not ready")
            yield f"http://127.0.0.1:{s.getsockname()[1]}"
        finally:
            server.should_exit = True
            task.join(7)
            if task.is_alive():
                raise RuntimeError("shutdown timeout")


def require(test, reason):
    if not test:
        raise RuntimeError(reason)


def exercise(dest, url, restored=False):
    plan, roster = read_config(dest / "config", dest / "root.pub")
    order = load("fixtures/order.json")
    with connection(url) as client:

        def sdk(name):
            return Merchant(client, roster, name, read_key(dest / "agents" / (name + ".key")))

        ready = client.get("/ready").raise_for_status()
        require(ready.headers["X-Parcelcut-Revision"] == plan.revision, "revision")
        if not restored:
            status = sdk("north-assistant").project("status", 41, 9001, order)
            require(
                status == {k: order[k] for k in ("number", "status", "date_created_gmt")},
                "wrong status",
            )
            items = sdk("north-returns").project("returns", 41, 9001, order)
            require(
                items["line_items"]
                == [{"product_id": 721, "quantity": 2}, {"product_id": 314, "quantity": 1}],
                "wrong projection",
            )
            sdk("north-admin").retire("north-assistant")
        try:
            sdk("north-assistant").project("status", 41, 9001, order)
        except httpx.HTTPStatusError as exc:
            require(exc.response.status_code == 403, "retirement unavailable")
        else:
            raise RuntimeError("retirement lost")
        require(
            sdk("coast-assistant").project("status", 41, 9001, order)["number"] == "9001",
            "wrong scope",
        )
        audit = sdk("north-auditor").read("audit")["events"]
        counts = sdk("north-auditor").read("metrics")
        require(
            all(row["store"] == "north" for row in audit)
            and any(row["reference"] == "north-assistant" for row in audit),
            "bad audit",
        )
        require(counts["retired"] == 1 and counts["events"]["released"] == 2, "unexpected counts")
        print("Restart verified" if restored else "Live projection verified", counts, flush=True)


def local():
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder) / "demo"
        demo(dest)
        plan, roster = read_config(dest / "config", dest / "root.pub")
        db = os.environ.get("PC_TEST_DATABASE") or (dest / "database").read_text()
        for restart in (False, True):
            with serve(plan, roster, db) as url:
                exercise(dest, url, restart)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url")
    p.add_argument("--base", type=Path, default=Path("private/demo"))
    p.add_argument("--restart", action="store_true")
    args = p.parse_args()
    if args.url:
        exercise(args.base, args.url, args.restart)
    else:
        local()
