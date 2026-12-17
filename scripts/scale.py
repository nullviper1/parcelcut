"""Measure parsing, projection and the three-request HTTP workflow on synthetic orders."""

import argparse
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter, perf_counter_ns

from app.site import read_config
from engine.project import project
from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.codec import decode, encode, load
from parcelcut_sdk.identity import read_key
from scripts.check import write
from scripts.evaluate import baseline, pct
from scripts.provision import demo
from scripts.smoke import serve


def batch(name, count, workers, operation):
    def job(n):
        start = perf_counter_ns()
        operation(n)
        return (perf_counter_ns() - start) / 1e6

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        latency = list(pool.map(job, range(count)))
    duration = perf_counter() - start
    return {
        "mode": name,
        "count": count,
        "workers": workers,
        "ops_per_sec": round(count / duration, 2),
        "p50_ms": pct(latency, 0.5),
        "p95_ms": pct(latency, 0.95),
        "p99_ms": pct(latency, 0.99),
    }


def scale(count):
    raw = load("fixtures/order.json")
    orders = []
    for n in (1, 10, 50, 100):
        row = {**raw, "line_items": (raw["line_items"] * n)[:n], "additional_note": "excluded"}
        orders.append((encode(row), baseline(row, "returns")))
    results = []
    with tempfile.TemporaryDirectory() as folder:
        site = Path(folder) / "demo"
        demo(site)
        plan, roster = read_config(site / "config", site / "root.pub")

        def local(n, *, compiled):
            body, wanted = orders[n % 4]
            order = decode(body)
            result = (
                project(plan, "returns", 41, 9001, order).data
                if compiled
                else baseline(order, "returns")
            )
            if result != wanted:
                raise RuntimeError("mismatch")

        for use_plan in (False, True):
            results.append(
                batch(
                    "compiled" if use_plan else "static",
                    count,
                    1,
                    lambda n, use=use_plan: local(n, compiled=use),
                )
            )
        url = os.environ.get("PC_SCALE_DATABASE") or (site / "database").read_text()
        with serve(plan, roster, url) as address, connection(address) as c:
            merchant = Merchant(
                c, roster, "north-returns", read_key(site / "agents/north-returns.key")
            )

            def online(n):
                body, wanted = orders[n % 4]
                if merchant.project("returns", 41, 9001, decode(body)) != wanted:
                    raise RuntimeError("HTTP mismatch")

            for workers in (1, 4):
                results.append(batch("signed_http", count, workers, online))
            reader = Merchant(
                c, roster, "north-auditor", read_key(site / "agents/north-auditor.key")
            )
            if reader.read("metrics")["events"]["released"] != count * 2:
                raise RuntimeError("unreconciled audit")
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--count", default=100, type=int)
    args = p.parse_args()
    if not 4 <= args.count <= 5000:
        p.error("count must be 4..5000")
    data = scale(args.count)
    print(json.dumps(data, indent=2))
    write(Path("reports/scale.json"), data)
