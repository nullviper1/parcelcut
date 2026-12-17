"""Local merchant adapter. Never put identifiers from real customers in shell arguments."""

import argparse
import json
from pathlib import Path

from app.site import read_config
from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.codec import load
from parcelcut_sdk.identity import read_key


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["status", "returns", "audit", "metrics", "retire"])
    cli.add_argument("--actor", required=True)
    cli.add_argument("--config", type=Path, default=Path("private/demo/config"))
    cli.add_argument("--pin", type=Path, default=Path("private/demo/root.pub"))
    cli.add_argument("--key", type=Path)
    cli.add_argument("--order", type=Path, default=Path("fixtures/order.json"))
    cli.add_argument("--disable")
    cli.add_argument("--url", default="http://127.0.0.1:8377")
    args = cli.parse_args()
    _, roster = read_config(args.config, args.pin)
    if args.actor not in roster.members:
        cli.error("unknown actor")
    key = read_key(args.key or Path("private/demo/agents") / (args.actor + ".key"))
    with connection(args.url) as http:
        sdk = Merchant(http, roster, args.actor, key)
        if args.action in {"audit", "metrics"}:
            result = sdk.read(args.action)
        elif args.action == "retire":
            if not args.disable:
                cli.error("provide --disable")
            result = sdk.retire(args.disable)
        else:
            # Fixed synthetic authenticated-session claims. Integrators must obtain these server-side.
            result = sdk.project(args.action, 41, 9001, load(args.order))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
