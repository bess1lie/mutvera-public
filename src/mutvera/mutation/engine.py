"""Deterministic mutation engine.

One operator is applied per fresh temporary copy of the authorized project.
The original project is never modified. Operators that cannot be safely
applied produce explicit NOT_APPLICABLE/AMBIGUOUS/INVALID statuses instead of
falling back to another transformation.
"""

from __future__ import annotations

import ast
from pathlib import Path

from mutvera.mutation import diff as span_diff
from mutvera.mutation.models import Mutant, MutantStatus, mutant_id, sha256_hex
from mutvera.mutation.operators import OPERATOR_DISPATCH, OPERATORS, OperatorOutcome
from mutvera.project import temporary_project_copy
from mutvera.scope import ValidatedScope

ROLE_FILE_SEPARATOR = "::"


def parse_role_spec(spec: str) -> tuple[str, str]:
    if ROLE_FILE_SEPARATOR not in spec:
        raise ValueError(f"role spec must use 'path.py::function': {spec!r}")
    relative, function = spec.split(ROLE_FILE_SEPARATOR, 1)
    return relative, function


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _attempt_operator(
    operator_id: str,
    source: bytes,
    relative_file: str,
    function: str,
) -> Mutant:
    role = next(spec.role for spec in OPERATORS if spec.operator_id == operator_id)
    original_sha256 = sha256_hex(source)
    mutant_id_value = mutant_id(operator_id, role, relative_file, function)

    try:
        starts = span_diff.line_start_offsets(source)
    except ValueError as exc:
        return _trivial_mutant(
            operator_id,
            role,
            relative_file,
            function,
            MutantStatus.INVALID,
            f"source span computation failed: {exc}",
            original_sha256,
        )

    try:
        tree = ast.parse(source, filename=relative_file)
    except (SyntaxError, ValueError, UnicodeDecodeError) as exc:
        return _trivial_mutant(
            operator_id,
            role,
            relative_file,
            function,
            MutantStatus.INVALID,
            f"source does not parse as UTF-8 Python: {exc}",
            original_sha256,
        )

    try:
        source.decode("utf-8")
    except UnicodeDecodeError as exc:
        return _trivial_mutant(
            operator_id,
            role,
            relative_file,
            function,
            MutantStatus.INVALID,
            f"source is not valid UTF-8: {exc}",
            original_sha256,
        )

    target = OPERATOR_DISPATCH[operator_id](source, tree, starts, function)
    return _finish_operator(
        operator_id, role, relative_file, function, source, original_sha256, mutant_id_value, target
    )


def _trivial_mutant(
    operator_id: str,
    role: str,
    relative_file: str,
    function: str,
    status: MutantStatus,
    description: str,
    original_sha256: str,
) -> Mutant:
    return Mutant(
        id=mutant_id(operator_id, role, relative_file, function),
        operator_id=operator_id,
        role=role,
        file=relative_file,
        function=function,
        line=0,
        status=status,
        description=description,
        unified_diff="",
        original_sha256=original_sha256,
        mutated_sha256=original_sha256,
    )


def _finish_operator(
    operator_id: str,
    role: str,
    relative_file: str,
    function: str,
    source: bytes,
    original_sha256: str,
    mutant_id_value: str,
    outcome: OperatorOutcome,
) -> Mutant:
    if outcome.status is not MutantStatus.APPLIED:
        return Mutant(
            id=mutant_id_value,
            operator_id=operator_id,
            role=role,
            file=relative_file,
            function=function,
            line=outcome.line,
            status=outcome.status,
            description=outcome.description,
            unified_diff="",
            original_sha256=original_sha256,
            mutated_sha256=original_sha256,
        )

    try:
        mutated = span_diff.apply_edits(source, list(outcome.edits))
    except ValueError as exc:
        return Mutant(
            id=mutant_id_value,
            operator_id=operator_id,
            role=role,
            file=relative_file,
            function=function,
            line=outcome.line,
            status=MutantStatus.INVALID,
            description=f"edit span rejected: {exc}",
            unified_diff="",
            original_sha256=original_sha256,
            mutated_sha256=original_sha256,
        )

    try:
        compile(mutated, relative_file, "exec")
    except SyntaxError as exc:
        return Mutant(
            id=mutant_id_value,
            operator_id=operator_id,
            role=role,
            file=relative_file,
            function=function,
            line=outcome.line,
            status=MutantStatus.INVALID,
            description=f"mutated source does not compile: {exc}",
            unified_diff="",
            original_sha256=original_sha256,
            mutated_sha256=original_sha256,
        )

    mutated_sha256 = sha256_hex(mutated)
    diff_text = span_diff.unified_diff(source, mutated, relative_file=relative_file)

    if operator_id == "CONTROL_NOOP":
        if span_diff.normalized_ast(source, relative_file) != span_diff.normalized_ast(
            mutated, relative_file
        ):
            return Mutant(
                id=mutant_id_value,
                operator_id=operator_id,
                role=role,
                file=relative_file,
                function=function,
                line=outcome.line,
                status=MutantStatus.INVALID,
                description="CONTROL_NOOP changed the normalized AST; control invalid",
                unified_diff=diff_text,
                original_sha256=original_sha256,
                mutated_sha256=mutated_sha256,
            )
        if not diff_text:
            return Mutant(
                id=mutant_id_value,
                operator_id=operator_id,
                role=role,
                file=relative_file,
                function=function,
                line=outcome.line,
                status=MutantStatus.INVALID,
                description="CONTROL_NOOP produced an empty diff; control invalid",
                unified_diff="",
                original_sha256=original_sha256,
                mutated_sha256=mutated_sha256,
            )

    return Mutant(
        id=mutant_id_value,
        operator_id=operator_id,
        role=role,
        file=relative_file,
        function=function,
        line=outcome.line,
        status=MutantStatus.APPLIED,
        description=outcome.description,
        unified_diff=diff_text,
        original_sha256=original_sha256,
        mutated_sha256=mutated_sha256,
    )


def generate_mutants(scope: ValidatedScope) -> list[Mutant]:
    """Generate all seven mutant candidates from a validated scope."""
    mutants: list[Mutant] = []
    for operator in OPERATORS:
        spec = scope.roles[operator.role]
        relative_file, function = parse_role_spec(spec)

        try:
            with temporary_project_copy(
                scope.project_root, max_copy_mb=scope.max_copy_mb
            ) as project:
                source = _read_bytes(project.destination / relative_file)
                if source is None:
                    mutant = _trivial_mutant(
                        operator.operator_id,
                        operator.role,
                        relative_file,
                        function,
                        MutantStatus.NOT_APPLICABLE,
                        f"role file does not exist: {relative_file}",
                        sha256_hex(b""),
                    )
                else:
                    mutant = _attempt_operator(
                        operator.operator_id, source, relative_file, function
                    )
        except Exception as exc:  # never abort a complete listing
            mutant = _trivial_mutant(
                operator.operator_id,
                operator.role,
                relative_file,
                function,
                MutantStatus.INVALID,
                f"mutation attempt failed: {exc}",
                sha256_hex(b""),
            )
        mutants.append(mutant)
    return mutants
