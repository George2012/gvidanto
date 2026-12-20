"""Small text and file helpers shared by the modules that store things."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

MASK = "[redacted]"

# Token-like strings. Nothing that matches is ever stored or printed.
_SECRETS = (
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), MASK),
    (re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\1 " + MASK),
    (re.compile(r"(?i)(authorization\s*[:=]\s*)\S+(\s+\S+)?"), r"\1" + MASK),
    (re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), MASK),
    (re.compile(r"(?<=://)[^/\s:@]{8,}(?=@)"), MASK),
)


def redact(text: str) -> str:
    """Mask token-like strings and credentials inside URLs."""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def squeeze(text: str) -> str:
    """Collapse every run of white space, so that copies can be compared."""
    return " ".join(text.split())


def tail(text: str, *, lines: int = 40, limit: int = 4000) -> str:
    """The end of an output: at most ``lines`` lines and ``limit`` characters."""
    kept = "\n".join(text.splitlines()[-lines:])
    return kept[-limit:]


def write_text_atomic(path: os.PathLike[str] | str, text: str) -> None:
    """Write a UTF-8 file so that a reader never sees half of it."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json_atomic(path: os.PathLike[str] | str, value: Any) -> None:
    write_text_atomic(path, dump_json(value))


def read_json(path: os.PathLike[str] | str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
