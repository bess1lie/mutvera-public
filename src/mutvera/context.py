"""Agent-facing remediation context for failed properties and survived mutants.

For a given finding ID (a mutation operator ID or a property ID), this module
builds ``context.json`` and ``remediation.md`` describing what the finding
means, the expected behavior in plain English, the relevant function source
(redacted), constraints for the coding agent, and the exact command to verify a
fix.

Proofix does NOT call any model; all text is derived from the local project and
the bundled property/mutation documentation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutvera.errors import ProofixError
from mutvera.mutation.operators import OPERATOR_IDS, OPERATORS
from mutvera.pack_adapter import ALL_PROPERTY_IDS
from mutvera.runner import redact_secrets
from mutvera.scope import ValidatedScope

CONSTRAINTS: tuple[str, ...] = (
    "Do not modify unrelated files.",
    "Do not access the network.",
    "Add a regression test that reproduces the finding.",
    'Then run the verification command below ("mutvera prove" for a property, '
    '"mutvera audit-suite" for a mutant) to confirm the fix.',
)

# Mapping from property ID prefix to the scope role that implements it.
_PROPERTY_ROLE: dict[str, str] = {
    "WH-SIG": "signature_verifier",
    "WH-TS": "timestamp_check",
    "WH-DEDUP": "dedupe_claim",
    "WH-CMP": "signature_verifier",
}

# Plain-English expected behavior per property (from docs/properties.md).
_PROPERTY_EXPECTED_BEHAVIOR: dict[str, str] = {
    "WH-SIG-001": "A request without the signature header is rejected with "
    "HTTP 401 and no side effect is persisted.",
    "WH-SIG-002": "A structurally valid header with a valid timestamp and an "
    "incorrect HMAC is rejected with HTTP 401 and no side effect "
    "is persisted.",
    "WH-SIG-003": "The verifier operates on the exact raw request body bytes; "
    "a body signed over different bytes is rejected without side "
    "effects.",
    "WH-TS-001": "Timestamps more than 300 seconds in the past or future are "
    "rejected; timestamps within the tolerance are accepted.",
    "WH-DEDUP-001": "Delivering the same valid event twice returns two HTTP 200 "
    "responses but exactly one persisted side effect.",
    "WH-DEDUP-002": "The event identity does not depend on raw query-string "
    "ordering; differently ordered parameters produce one side "
    "effect.",
    "WH-DEDUP-003": "Deduplication is durable in SQLite: recreating the app "
    "against the same database file prevents a duplicate side "
    "effect.",
    "WH-DEDUP-004": "Concurrent duplicate deliveries all return HTTP 200 and "
    "result in exactly one persisted side effect.",
    "WH-DEDUP-005": "Events sharing an event_id under different provider "
    "namespaces are independent side effects; replaying one of "
    "them is deduplicated.",
    "WH-CMP-001": "The signature verifier calls hmac.compare_digest, does not "
    "compare digests with ==, and is not a trivial return True.",
}


@dataclass(frozen=True)
class FindingContext:
    finding_id: str
    finding_type: str  # "mutant" or "property"
    expected_behavior: str
    description: str
    relevant_function: str
    relevant_source_redacted: str
    constraints: tuple[str, ...]
    verify_command: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "finding_type": self.finding_type,
            "expected_behavior": self.expected_behavior,
            "description": self.description,
            "relevant_function": self.relevant_function,
            "relevant_source_redacted": self.relevant_source_redacted,
            "constraints": list(self.constraints),
            "verify_command": self.verify_command,
        }


def _operator_spec(operator_id: str):
    for spec in OPERATORS:
        if spec.operator_id == operator_id:
            return spec
    return None


def _read_function_source(scope: ValidatedScope, role: str) -> tuple[str, str]:
    """Return (relevant_function, redacted source of the role's file)."""
    role_spec = scope.roles.get(role, "")
    if "::" not in role_spec:
        raise ProofixError(f"invalid role spec for {role}: {role_spec!r}")
    relative, _function = role_spec.split("::", 1)
    path = scope.project_root / relative
    if not path.is_file():
        raise ProofixError(f"role file does not exist: {path}")
    source = path.read_text(encoding="utf-8")
    return role_spec, redact_secrets(source)


def build_finding_context(scope: ValidatedScope, finding_id: str) -> FindingContext:
    """Build the agent-facing context for a finding ID.

    ``finding_id`` is either a mutation operator ID (survived mutant) or a
    property ID (failed property).
    """
    if finding_id in OPERATOR_IDS:
        spec = _operator_spec(finding_id)
        if spec is None:
            raise ProofixError(f"unknown operator: {finding_id!r}")
        relevant_function, source = _read_function_source(scope, spec.role)
        return FindingContext(
            finding_id=finding_id,
            finding_type="mutant",
            expected_behavior=spec.description,
            description=f"Mutation {finding_id}: {spec.description}",
            relevant_function=relevant_function,
            relevant_source_redacted=source,
            constraints=CONSTRAINTS,
            verify_command=(
                f"mutvera audit-suite --scope {scope.scope_path} "
                f"--tests tests/  # then confirm {finding_id} is killed"
            ),
        )

    if finding_id in ALL_PROPERTY_IDS:
        for prefix, role in _PROPERTY_ROLE.items():
            if finding_id.startswith(prefix):
                relevant_function, source = _read_function_source(scope, role)
                expected = _PROPERTY_EXPECTED_BEHAVIOR[finding_id]
                return FindingContext(
                    finding_id=finding_id,
                    finding_type="property",
                    expected_behavior=expected,
                    description=f"Property {finding_id}: {expected}",
                    relevant_function=relevant_function,
                    relevant_source_redacted=source,
                    constraints=CONSTRAINTS,
                    verify_command=(
                        f"mutvera prove --scope {scope.scope_path} "
                        f"--before examples/vuln_nodedup --after examples/protected "
                        f"--property {finding_id}"
                    ),
                )
        raise ProofixError(f"no role mapped for property: {finding_id!r}")

    raise ProofixError(
        f"unknown finding ID {finding_id!r}; expected a mutation operator ID "
        f"or one of {', '.join(ALL_PROPERTY_IDS)}"
    )


def render_remediation(ctx: FindingContext) -> str:
    lines: list[str] = [
        f"# Remediation context: {ctx.finding_id}",
        "",
        "## Finding",
        f"- ID: {ctx.finding_id}",
        f"- Type: {ctx.finding_type}",
        f"- Description: {ctx.description}",
        "",
        "## Expected behavior",
        f"- {ctx.expected_behavior}",
        "",
        "## Relevant function",
        f"- {ctx.relevant_function}",
        "```python",
        ctx.relevant_source_redacted,
        "```",
        "",
        "## Constraints for the coding agent",
    ]
    for constraint in ctx.constraints:
        lines.append(f"- {constraint}")
    lines.extend(
        [
            "",
            "## Verify the fix",
            "```text",
            ctx.verify_command,
            "```",
            "",
            "Proofix does not call any model; this context is derived from the "
            "local project and the bundled property/mutation documentation.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_context_files(out_dir: Path, ctx: FindingContext) -> tuple[Path, Path]:
    """Write context.json and remediation.md; refuse to overwrite existing files."""
    resolved = out_dir.resolve()
    if not resolved.exists():
        resolved.mkdir(parents=True)
    context_path = resolved / "context.json"
    remediation_path = resolved / "remediation.md"
    if context_path.exists() or remediation_path.exists():
        existing = sorted(str(p.name) for p in (context_path, remediation_path) if p.exists())
        raise ProofixError(
            f"out-dir already contains context files: {', '.join(existing)}; "
            "refusing to overwrite existing mutvera context files"
        )

    context_path.write_text(
        json.dumps(ctx.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    remediation_path.write_text(render_remediation(ctx), encoding="utf-8")
    return context_path, remediation_path


__all__ = [
    "FindingContext",
    "build_finding_context",
    "render_remediation",
    "write_context_files",
]
