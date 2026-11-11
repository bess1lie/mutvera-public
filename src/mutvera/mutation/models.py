"""Typed mutation model with deterministic identities."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum


class MutantStatus(StrEnum):
    APPLIED = "APPLIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INVALID = "INVALID"
    AMBIGUOUS = "AMBIGUOUS"


@dataclass(frozen=True)
class Mutant:
    """Outcome of attempting one operator against one copy of the project."""

    id: str
    operator_id: str
    role: str
    file: str
    function: str
    line: int
    status: MutantStatus
    description: str
    unified_diff: str
    original_sha256: str
    mutated_sha256: str

    @property
    def is_control(self) -> bool:
        return self.operator_id == "CONTROL_NOOP"


def mutant_id(operator_id: str, role: str, relative_file: str, function_name: str) -> str:
    """Derive a stable mutant ID from operator, role, file and function."""
    key = f"{operator_id}|{role}|{relative_file}|{function_name}".encode()
    return f"{operator_id}-{hashlib.sha256(key).hexdigest()[:12]}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
