"""Issue public site metadata. Private material stays with each signer."""

import argparse
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from engine.contract import compile_contract
from parcelcut_sdk.codec import encode, load
from parcelcut_sdk.identity import PERMISSIONS, Roster, public, read_key, sign


def keypair(path):
    key = Ed25519PrivateKey.generate()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600), "wb") as f:
        f.write(key.private_bytes_raw())
    return public(key)


def approve(source, access, directory, secret, out):
    plan = compile_contract(source, access)
    roster = Roster(version="pc/1", revision=plan.revision, **directory)
    if public(secret) in {p.key for p in roster.members.values()}:
        raise ValueError("keep approver offline")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for filename, doc in [
        ("order", source),
        ("access", access),
        ("roster", sign(roster, secret).model_dump()),
    ]:
        (out / (filename + ".json")).write_bytes(encode(doc) + b"\n")
    return roster


def demo(dest, contracts=Path("contracts")):
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = keypair(dest / "approver/offline.key")
    (dest / "root.pub").write_text(root, encoding="ascii")
    people = {}
    for store in ("north", "coast"):
        for role in PERMISSIONS:
            actor = store + "-" + role
            people[actor] = {
                "role": role,
                "store": store,
                "key": keypair(dest / "agents" / (actor + ".key")),
            }
    (dest / "members.json").write_bytes(encode({"site": "demo", "members": people}))
    roster = approve(
        load(contracts / "order.json"),
        load(contracts / "access.json"),
        load(dest / "members.json"),
        read_key(dest / "approver/offline.key"),
        dest / "config",
    )
    (dest / "database").write_text(
        "sqlite:///" + (dest / "ledger.db").resolve().as_posix(), encoding="ascii"
    )
    return roster


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    trial = commands.add_parser("demo")
    trial.add_argument("directory", type=Path)
    key = commands.add_parser("keygen")
    key.add_argument("path", type=Path)
    issue = commands.add_parser("approve")
    for name in ["schema", "policy", "members", "key", "out"]:
        issue.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.action == "demo":
        print("Demo revision", demo(args.directory).revision)
    elif args.action == "keygen":
        print(keypair(args.path))
    else:
        print(
            "Approved",
            approve(
                load(args.schema),
                load(args.policy),
                load(args.members),
                read_key(args.key),
                args.out,
            ).revision,
        )


if __name__ == "__main__":
    main()
