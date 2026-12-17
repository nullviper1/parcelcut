"""A site trust root approves store bindings and the exact contract revision."""

import re
from pathlib import Path
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, model_validator

from parcelcut_sdk.codec import encode, fingerprint, load

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")]
Hex = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Opaque = Annotated[str, Field(pattern="^[A-Za-z0-9_-]{43}$")]
Identifier = Annotated[int, Field(ge=1, le=2147483647)]
Action = Literal["status", "returns", "audit", "metrics", "retire"]
PERMISSIONS = {
    "assistant": {"status"},
    "returns": {"returns"},
    "auditor": {"audit", "metrics"},
    "admin": {"retire", "audit", "metrics"},
}


class Wire(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Member(Wire):
    store: Slug
    role: Literal["assistant", "returns", "admin", "auditor"]
    key: Hex


class Roster(Wire):
    version: Literal["pc/1"]
    site: Slug
    revision: Hex
    members: dict[Slug, Member] = Field(min_length=2, max_length=2000)

    @model_validator(mode="after")
    def check(self):
        if len({p.key for p in self.members.values()}) != len(self.members):
            raise ValueError("distinct keys required")
        for store in {x.store for x in self.members.values()}:
            if not any(x.role == "admin" and x.store == store for x in self.members.values()):
                raise ValueError("store has no administrator")
        return self

    @property
    def deployment(self):
        return fingerprint(self.model_dump())


class Intent(Wire):
    store: Slug
    actor: Slug
    action: Action
    digest: Hex


class Challenge(Intent):
    deployment: Hex
    nonce: Opaque
    expires: int


class Grant(Wire):
    token: Opaque
    expires: int


class Request(Wire):
    store: Slug
    purpose: Literal["status", "returns"]
    customer_id: Identifier
    order_id: Identifier
    order: dict


class Retire(Wire):
    store: Slug
    member: Slug


class Scope(Wire):
    store: Slug


class Signed[T: Wire](Wire):
    data: T
    signature: Annotated[str, Field(pattern="^[0-9a-f]{128}$")]


def message(data):
    return b"parcelcut/v1/" + type(data).__name__.encode() + b"\0" + encode(data.model_dump())


def public(key):
    return key.public_key().public_bytes_raw().hex()


def sign(data, key):
    return Signed[type(data)](data=data, signature=key.sign(message(data)).hex())


def verify(signed, pin):
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(
            bytes.fromhex(signed.signature), message(signed.data)
        )
    except (InvalidSignature, ValueError):
        return False
    return True


def read_key(path):
    return Ed25519PrivateKey.from_private_bytes(Path(path).read_bytes())


def read_roster(root, trust):
    key = Path(trust).read_text(encoding="ascii").strip()
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("invalid pin")
    attestation = Signed[Roster].model_validate(load(root / "roster.json"))
    if not verify(attestation, key) or any(m.key == key for m in attestation.data.members.values()):
        raise ValueError("approval rejected")
    return attestation.data
