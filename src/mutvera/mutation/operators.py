"""Role-targeted deterministic mutation operators.

Every operator performs a source-span edit restricted to its target function.
The protected source is never modified: operators are pure functions of the
source bytes. AST column offsets are UTF-8 byte offsets; all spans here are
byte spans derived from line-start offsets.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from mutvera.mutation import diff as span_diff
from mutvera.mutation.models import MutantStatus

APPLIED = MutantStatus.APPLIED
NOT_APPLICABLE = MutantStatus.NOT_APPLICABLE
AMBIGUOUS = MutantStatus.AMBIGUOUS


@dataclass(frozen=True)
class OperatorOutcome:
    status: MutantStatus
    edits: tuple[tuple[int, int, bytes], ...]
    description: str
    line: int


@dataclass(frozen=True)
class OperatorSpec:
    operator_id: str
    role: str
    description: str


OPERATOR_IDS: tuple[str, ...] = (
    "SIG_BYPASS",
    "SIG_COMPARE_EQ",
    "TS_DISABLE",
    "TS_WIDEN",
    "DEDUPE_DISABLE",
    "DEDUPE_NAMESPACE_OMIT",
    "CONTROL_NOOP",
)


def _find_function(
    tree: ast.AST,
    name: str,
) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, list[str]]:
    candidates = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    if len(candidates) == 1:
        return candidates[0], []
    if not candidates:
        return None, []
    positions = ", ".join(str(node.lineno) for node in candidates)
    return None, [f"ambiguous function {name!r} defined at lines {positions}"]


def _not_applicable(reason: str, line: int = 0) -> OperatorOutcome:
    return OperatorOutcome(NOT_APPLICABLE, (), reason, line)


def _ambiguous(reason: str, line: int = 0) -> OperatorOutcome:
    return OperatorOutcome(AMBIGUOUS, (), reason, line)


def _applied(edits: list[tuple[int, int, bytes]], description: str, line: int) -> OperatorOutcome:
    return OperatorOutcome(APPLIED, tuple(edits), description, line)


def _line_start_and_indent(source: bytes, starts: list[int], lineno: int) -> bytes:
    line_start = starts[lineno - 1]
    line_end = source.find(b"\n", line_start)
    if line_end == -1:
        line_end = len(source)
    line = source[line_start:line_end]
    stripped = line.lstrip()
    return line[: len(line) - len(stripped)]


def _function_body_start(
    source: bytes, starts: list[int], node: ast.FunctionDef | ast.AsyncFunctionDef
) -> int:
    first = node.body[0]
    return starts[first.lineno - 1]


def _function_body_end(
    source: bytes, starts: list[int], node: ast.FunctionDef | ast.AsyncFunctionDef
) -> int:
    _, end = span_diff.line_span(source, starts, node.body[-1].end_lineno)
    return end


def _body_replacement_outcome(
    source: bytes,
    tree: ast.AST,
    starts: list[int],
    function: str,
    description: str,
    replacement: bytes,
) -> OperatorOutcome:
    node, errors = _find_function(tree, function)
    if errors:
        return _ambiguous(errors[0])
    if node is None:
        return _not_applicable(f"function {function} is not defined")

    start = _function_body_start(source, starts, node)
    end = _function_body_end(source, starts, node)
    indent = _line_start_and_indent(source, starts, node.body[0].lineno)
    return _applied([(start, end, indent + replacement)], description, node.lineno)


def _segment(source: bytes, starts: list[int], node: ast.AST) -> bytes:
    start, end = span_diff.node_byte_span(source, starts, node)
    return source[start:end]


def _is_compare_digest_call(func: ast.AST) -> bool:
    if isinstance(func, ast.Attribute):
        return func.attr == "compare_digest"
    return isinstance(func, ast.Name) and func.id == "compare_digest"


def sig_bypass(source, tree, starts, function) -> OperatorOutcome:
    """SIG_BYPASS: signature check accepts otherwise well-formed requests."""
    return _body_replacement_outcome(
        source,
        tree,
        starts,
        function,
        "replace the verifier body with 'return True': HMAC is never validated",
        b"return True\n",
    )


def sig_compare_eq(source, tree, starts, function) -> OperatorOutcome:
    """SIG_COMPARE_EQ: replace hmac.compare_digest with direct ==."""
    node, errors = _find_function(tree, function)
    if errors:
        return _ambiguous(errors[0])
    if node is None:
        return _not_applicable(f"function {function} is not defined")

    calls = [
        candidate
        for candidate in ast.walk(node)
        if isinstance(candidate, ast.Call) and _is_compare_digest_call(candidate.func)
    ]
    if len(calls) > 1:
        lines = ", ".join(str(call.lineno) for call in calls)
        return _ambiguous(f"multiple compare_digest calls at lines {lines}", node.lineno)
    if not calls:
        return _not_applicable("hmac.compare_digest is not called in this function", node.lineno)

    call = calls[0]
    if len(call.args) != 2 or call.keywords:
        return _not_applicable(
            "compare_digest call is not the expected two-argument call", call.lineno
        )

    left = _segment(source, starts, call.args[0])
    right = _segment(source, starts, call.args[1])
    start, end = span_diff.node_byte_span(source, starts, call)
    replacement = b"(" + left + b" == " + right + b")"
    return _applied(
        [(start, end, replacement)],
        "replace hmac.compare_digest with direct equality comparison",
        call.lineno,
    )


def ts_disable(source, tree, starts, function) -> OperatorOutcome:
    """TS_DISABLE: timestamp tolerance is not enforced."""
    return _body_replacement_outcome(
        source,
        tree,
        starts,
        function,
        "replace the timestamp check body with 'return True' (timestamps not checked)",
        b"return True\n",
    )


_TOLERANCE_NAMES = ("tolerance_seconds", "TIMESTAMP_TOLERANCE_SECONDS")
_TOLERANCE_CONSTANTS = (300,)


def _tolerance_side(side: ast.AST) -> bool:
    if isinstance(side, ast.Name):
        return side.id in _TOLERANCE_NAMES or "tolerance" in side.id.lower()
    if isinstance(side, ast.Constant):
        return (
            isinstance(side.value, (int, float))
            and not isinstance(side.value, bool)
            and side.value in _TOLERANCE_CONSTANTS
        )
    return False


def ts_widen(source, tree, starts, function) -> OperatorOutcome:
    """TS_WIDEN: widen the accepted timestamp tolerance to 10**9 seconds."""
    node, errors = _find_function(tree, function)
    if errors:
        return _ambiguous(errors[0])
    if node is None:
        return _not_applicable(f"function {function} is not defined")

    candidates: list[ast.AST] = []
    for candidate in ast.walk(node):
        if (
            isinstance(candidate, ast.Compare)
            and len(candidate.ops) == 1
            and isinstance(candidate.ops[0], (ast.LtE, ast.Lt))
        ):
            for side in (candidate.left, *candidate.comparators):
                if _tolerance_side(side):
                    candidates.append(side)

    if len(candidates) > 1:
        lines = ", ".join(str(side.lineno) for side in candidates)
        return _ambiguous(f"multiple tolerance comparisons at lines {lines}", node.lineno)

    if not candidates:
        named = [default for default in node.args.defaults if _tolerance_side(default)]
        if len(named) > 1:
            return _ambiguous("multiple tolerance defaults in the signature", node.lineno)
        if not named:
            return _not_applicable(
                "tolerance constant could not be identified uniquely in the function",
                node.lineno,
            )
        candidates = named

    side = candidates[0]
    start, end = span_diff.node_byte_span(source, starts, side)
    return _applied(
        [(start, end, b"10**9")],
        "widen the timestamp tolerance comparison to 10**9 seconds",
        side.lineno,
    )


def dedupe_disable(source, tree, starts, function) -> OperatorOutcome:
    """DEDUPE_DISABLE: already-claimed events are claimable again.

    The protected fixture registers events with a strict INSERT INTO
    processed_events; duplicates raise IntegrityError before any effect is
    written. The operator replaces that strict statement with INSERT OR
    REPLACE, which succeeds for every delivery and re-writes the effect.
    """
    node, errors = _find_function(tree, function)
    if errors:
        return _ambiguous(errors[0])
    if node is None:
        return _not_applicable(f"function {function} is not defined")

    candidates: list[ast.Constant] = []
    for candidate in ast.walk(node):
        if not isinstance(candidate, ast.Constant):
            continue
        if not isinstance(candidate.value, str):
            continue
        leading = next(
            (line.strip() for line in candidate.value.splitlines() if line.strip()),
            "",
        )
        if leading.upper().startswith("INSERT INTO PROCESSED_EVENTS"):
            candidates.append(candidate)

    if not candidates:
        return _not_applicable(
            "strict 'INSERT INTO processed_events' statement not found",
            node.lineno,
        )
    if len(candidates) > 1:
        return _ambiguous(
            "multiple strict 'INSERT INTO processed_events' statements found",
            node.lineno,
        )

    literal = candidates[0]
    start, end = span_diff.node_byte_span(source, starts, literal)
    segment = source[start:end]
    # The segment covers the string literal including quotes; rewrite only the
    # strict statement inside it, keeping every other byte unchanged.
    marker = b"INSERT INTO processed_events"
    offset = segment.find(marker)
    if offset == -1 or segment.count(marker) != 1:
        return _not_applicable(
            "strict insert statement could not be located uniquely in the literal",
            literal.lineno,
        )
    absolute = start + offset
    return _applied(
        [
            (
                absolute,
                absolute + len(marker),
                b"INSERT OR REPLACE INTO processed_events",
            )
        ],
        "replace the strict insert with INSERT OR REPLACE: every delivery is claimed as new",
        literal.lineno,
    )


def dedupe_namespace_omit(source, tree, starts, function) -> OperatorOutcome:
    """DEDUPE_NAMESPACE_OMIT: event identity drops provider_namespace."""
    node, errors = _find_function(tree, function)
    if errors:
        return _ambiguous(errors[0])
    if node is None:
        return _not_applicable(f"function {function} is not defined")

    lists = [
        candidate
        for candidate in ast.walk(node)
        if isinstance(candidate, ast.List)
        and any(
            isinstance(element, ast.Name) and element.id == "provider_namespace"
            for element in candidate.elts
        )
    ]
    if not lists:
        return _not_applicable("no list identity containing provider_namespace found", node.lineno)
    if len(lists) > 1:
        return _ambiguous("multiple identity lists containing provider_namespace", node.lineno)

    identity = lists[0]
    named = [
        element
        for element in identity.elts
        if isinstance(element, ast.Name) and element.id == "provider_namespace"
    ]
    if len(named) != 1:
        return _ambiguous(
            "provider_namespace appears more than once in the identity list", node.lineno
        )

    remaining = [element for element in identity.elts if element not in named]
    if not remaining:
        return _not_applicable("identity list would become empty", node.lineno)

    segments = b", ".join(_segment(source, starts, element) for element in remaining)
    replacement = b"[" + segments + b"]"
    start, end = span_diff.node_byte_span(source, starts, identity)
    return _applied(
        [(start, end, replacement)],
        "omit provider_namespace from the event identity list",
        identity.lineno,
    )


def control_noop(source, tree, starts, function) -> OperatorOutcome:
    """CONTROL_NOOP: visible blank-line insertion with no semantic change."""
    first = next(
        (
            candidate
            for candidate in ast.walk(tree)
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef))
        ),
        None,
    )
    position = len(source) if first is None else starts[first.lineno - 1]
    return _applied(
        [(position, position, b"\n")],
        "insert a blank line with no semantic change (runner integrity control)",
        first.lineno if first else 1,
    )


OPERATOR_DISPATCH = {
    "SIG_BYPASS": sig_bypass,
    "SIG_COMPARE_EQ": sig_compare_eq,
    "TS_DISABLE": ts_disable,
    "TS_WIDEN": ts_widen,
    "DEDUPE_DISABLE": dedupe_disable,
    "DEDUPE_NAMESPACE_OMIT": dedupe_namespace_omit,
    "CONTROL_NOOP": control_noop,
}

OPERATORS: tuple[OperatorSpec, ...] = (
    OperatorSpec("SIG_BYPASS", "signature_verifier", "signature check is bypassed"),
    OperatorSpec("SIG_COMPARE_EQ", "signature_verifier", "compares digests with =="),
    OperatorSpec("TS_DISABLE", "timestamp_check", "timestamp tolerance is not enforced"),
    OperatorSpec("TS_WIDEN", "timestamp_check", "timestamp tolerance widened to 10**9"),
    OperatorSpec("DEDUPE_DISABLE", "dedupe_claim", "duplicates are claimed as new"),
    OperatorSpec("DEDUPE_NAMESPACE_OMIT", "dedupe_key", "event identity omits provider_namespace"),
    OperatorSpec("CONTROL_NOOP", "signature_verifier", "blank-line control (no semantics)"),
)
