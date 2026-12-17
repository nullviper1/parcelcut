"""Only merchant-side dependencies. An enrolled workload receives one private key."""

from pathlib import Path

from parcelcut_sdk.client import Merchant, connection
from parcelcut_sdk.identity import public, read_key, read_roster


def merchant(http, *, actor, config, pin, private_key):
    roster = read_roster(Path(config), pin)
    key = read_key(private_key)
    if actor not in roster.members or roster.members[actor].key != public(key):
        raise ValueError("key does not match approved workload")
    return Merchant(http, roster, actor, key)


__all__ = ["Merchant", "connection", "merchant"]
