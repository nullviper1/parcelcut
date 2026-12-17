"""A self-contained, synthetic merchant demonstration. No production order input."""

import argparse
import json
import tempfile
import time
from html import escape
from pathlib import Path

from app.site import read_config
from engine.contract import leaves
from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.codec import encode, load
from parcelcut_sdk.identity import read_key
from scripts.check import review, write
from scripts.evaluate import baseline, candidate, migration_suite, source
from scripts.provision import demo
from scripts.smoke import serve

START = time.perf_counter()


def render(result):
    def pane(name):
        row = result["tasks"][name]
        items = "".join("<li>" + escape(p) + "</li>" for p in row["allowed"])
        text = escape(json.dumps(row["example"], indent=2))
        return f"""<section class="view {name}">
        <div class="rules"><div class="eyebrow">Approved fields</div>
        <ul>{items}</ul><div class="count">{len(row["allowed"])} of {result["leaves"]} paths</div></div>
        <div class="body"><div class="eyebrow">Actual response &nbsp; / &nbsp; {row["bytes"]} bytes</div>
        <pre>{text}</pre></div></section>"""

    rows = []
    for change in result["migrations"]:
        label = "Hold" if not change["observed"] else "Pass"
        tag = "Pass" if change["baseline"] else "Hold"
        detail = "".join(
            f"<li>{escape(c['scope'])} &nbsp; {escape(c['path'])} &nbsp; {escape(c['change'].replace('_', ' '))}</li>"
            for c in change["changes"]
        )
        if not detail:
            detail = "<li>Approved paths, constraints and ownership unchanged.</li>"
        rows.append(
            f'<details><summary><b>{escape(change["name"])}</b><span>{tag}</span><span>{label}</span><i aria-hidden="true"></i></summary><ul>{detail}</ul></details>'
        )
    template = Path(__file__).with_name("pilot.html").read_text(encoding="utf8")
    return (
        template.replace("@revision", result["revision"][:12])
        .replace("@panels", pane("status") + pane("returns"))
        .replace("@changes", "".join(rows))
        .replace("@fail", str(result["stops"]))
        .replace("@miss", str(result["missed"]))
    )


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder) / "site"
        demo(base)
        plan, roster = read_config(base / "config", base / "root.pub")
        order = load("fixtures/order.json")
        tasks = {}
        with serve(plan, roster, (base / "database").read_text()) as url, connection(url) as c:
            for purpose, actor in [("status", "north-assistant"), ("returns", "north-returns")]:
                sdk = Merchant(c, roster, actor, read_key(base / "agents" / (actor + ".key")))
                data = sdk.project(purpose, 41, 9001, order)
                if data != baseline(order, purpose):
                    raise RuntimeError("unexpected task result")
                if not tasks:
                    first = round((time.perf_counter() - START) * 1000, 2)
                tasks[purpose] = {
                    "example": data,
                    "allowed": sorted(leaves(plan.schemas[purpose])),
                    "bytes": len(encode(data)),
                }
        changes = sorted(migration_suite(), key=lambda c: (c["eligible"], c["edit"] != "broad"))
        result = {
            "revision": plan.revision,
            "leaves": len(plan.inventory),
            "tasks": tasks,
            "first_verified_ms": first,
            "stops": sum(not r["observed"] for r in changes),
            "missed": sum(r["baseline"] and not r["eligible"] for r in changes),
            "migrations": changes,
        }
        write(out / "evidence.json", result)
        (out / "index.html").write_text(render(result), encoding="utf8", newline="\n")
        current = source()
        proposed = candidate(current, "broad")
        for name, doc in zip(["order", "access"], proposed, strict=True):
            write(out / "candidate" / (name + ".json"), doc)
        if not review(*current, *current, out / "stable") or review(
            *current, *proposed, out / "expansion"
        ):
            raise RuntimeError("unexpected migration")
        print("Verified two signed tasks. First result in", first, "ms. Report", out / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.out)
