from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

HEX32_RE = re.compile(r"[0-9a-f]{32}")
HEX64_RE = re.compile(r"[0-9a-f]{64}")


def is_hex32(value: object) -> bool:
    return isinstance(value, str) and bool(HEX32_RE.fullmatch(value))


def is_hex64(value: object) -> bool:
    return isinstance(value, str) and bool(HEX64_RE.fullmatch(value))


def is_int(value: object, lo: int | None = None, hi: int | None = None) -> bool:
    return type(value) is int and (lo is None or value >= lo) and (hi is None or value <= hi)


def is_finite_num(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def dumps_json(obj: object, *, sort_keys: bool = False, indent: int | None = None, compact: bool = False) -> str:
    kw: dict = {"ensure_ascii": False, "allow_nan": False, "sort_keys": sort_keys}
    if indent is not None:
        kw["indent"] = indent
    elif compact:
        kw["separators"] = (",", ":")
    return json.dumps(obj, **kw)


def sha256_json(obj: object) -> str:
    return hashlib.sha256(dumps_json(obj, sort_keys=True, compact=True).encode("utf-8")).hexdigest()


def tagged_values(rows: list[str], prefix: str) -> list[str]:
    return [row.split("|", 1)[1] for row in rows if row.startswith(prefix)]


def tagged_parts(rows: list[str], prefix: str) -> list[list[str]]:
    return [row.split("|") for row in rows if row.startswith(prefix)]


def fmt_num(value: object, *, strip_dot0: bool = False) -> str:
    if value is None:
        return "unknown"
    text = str(value)
    return text.removesuffix(".0") if strip_dot0 else text


