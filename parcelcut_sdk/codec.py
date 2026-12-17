"""Bound data before any schema traversal, hashing or database work."""

import hashlib
import json
import math
from pathlib import Path

MAX_BYTES = 262144


def encode(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def fingerprint(value) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON member")
    return result


def bounds(value):
    todo = [(value, 0)]
    count = 0
    while todo:
        v, level = todo.pop()
        count += 1
        if level > 22 or count > 24000:
            raise ValueError("excessive structure")
        if isinstance(v, dict):
            for k, child in v.items():
                if len(k) > 128 or not k or not k.isprintable():
                    raise ValueError("invalid key")
                todo.append((child, level + 1))
        elif isinstance(v, list):
            if len(v) > 1024:
                raise ValueError("array too large")
            todo.extend((child, level + 1) for child in v)
        elif isinstance(v, str):
            if len(v) > 8192 or any(0xD800 <= ord(c) <= 0xDFFF for c in v):
                raise ValueError("invalid string")
        elif type(v) is float and not math.isfinite(v):
            raise ValueError("non-finite")
        elif type(v) is int and abs(v) > 2**53 - 1:
            raise ValueError("integer precision")


def decode(raw: bytes):
    if len(raw) > MAX_BYTES:
        raise ValueError("oversize")
    try:
        result = json.loads(raw.decode("utf8"), object_pairs_hook=unique)
        bounds(result)
        return result
    except RecursionError:
        raise ValueError("too deep") from None


def load(path):
    with Path(path).open("rb") as f:
        return decode(f.read(MAX_BYTES + 1))
