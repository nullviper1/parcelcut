"""Invoke with python -I to make sure the installed wheel works independently."""

from pathlib import Path

from parcelcut_sdk import connection, merchant
from parcelcut_sdk.codec import load


def main():
    root = Path("private/demo")
    with connection("http://127.0.0.1:8377") as c:
        sdk = merchant(
            c,
            actor="coast-assistant",
            config=root / "config",
            pin=root / "root.pub",
            private_key=root / "agents/coast-assistant.key",
        )
        result = sdk.project("status", 41, 9001, load("fixtures/order.json"))
        if result != {
            "number": "9001",
            "date_created_gmt": "2026-11-21T14:00:00",
            "status": "processing",
        }:
            raise RuntimeError("different installed output")
    print("Standalone wheel verified against store service")


if __name__ == "__main__":
    main()
