"""Accept only source and policy documents signed by the merchant approver."""

from engine.contract import compile_contract
from parcelcut_sdk.codec import fingerprint, load
from parcelcut_sdk.identity import read_roster


def read_config(root, trust):
    roster = read_roster(root, trust)
    source = load(root / "order.json")
    access = load(root / "access.json")
    if fingerprint({"source": source, "policy": access}) != roster.revision:
        raise ValueError("revision mismatch")
    return compile_contract(source, access), roster
