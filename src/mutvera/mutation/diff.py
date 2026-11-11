"""Source-span edits and diffs.

Python AST column offsets are UTF-8 byte offsets, not Python string character
offsets. All offsets handled here are byte offsets into the raw source bytes,
so multibyte text before a target does not shift edit positions.
"""

from __future__ import annotations

import ast
import difflib


def line_start_offsets(source: bytes) -> list[int]:
    """Byte offset of the start of every 1-based line."""
    starts = [0]
    for index, byte in enumerate(source):
        if byte == 0x0A:
            starts.append(index + 1)
    return starts


def node_byte_span(source: bytes, starts: list[int], node: ast.AST) -> tuple[int, int]:
    """Byte span [start, end) of an AST node, per UTF-8 col_offset rules."""
    if not hasattr(node, "lineno") or not hasattr(node, "end_lineno"):
        raise ValueError("node does not have source positions")
    start = starts[node.lineno - 1] + node.col_offset  # type: ignore[attr-defined]
    end = starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[attr-defined]
    if start < 0 or end > len(source) or start > end:
        raise ValueError("computed node span is outside the source")
    return start, end


def line_span(source: bytes, starts: list[int], lineno: int) -> tuple[int, int]:
    """Byte span of a full line including its trailing newline, if any."""
    start = starts[lineno - 1]
    newline = source.find(b"\n", start)
    if newline == -1:
        return start, len(source)
    return start, newline + 1


def apply_edits(source: bytes, edits: list[tuple[int, int, bytes]]) -> bytes:
    """Apply non-overlapping byte edits, verifying each span."""
    ordered = sorted(edits, key=lambda item: item[0])
    previous_end = -1
    for start, end, _ in ordered:
        if start < previous_end:
            raise ValueError("overlapping source edits rejected")
        if start < 0 or end > len(source) or start > end:
            raise ValueError("edit span is outside the source")
        previous_end = end

    output = source
    for start, end, replacement in reversed(ordered):
        output = output[:start] + replacement + output[end:]
    return output


def unified_diff(
    original: bytes,
    mutated: bytes,
    *,
    relative_file: str,
) -> str:
    """Deterministic unified diff with relative a/ and b/ paths."""
    original_lines = original.decode("utf-8").splitlines(keepends=True)
    mutated_lines = mutated.decode("utf-8").splitlines(keepends=True)
    diff = difflib.unified_diff(
        original_lines,
        mutated_lines,
        fromfile=f"a/{relative_file}",
        tofile=f"b/{relative_file}",
        lineterm="",
        n=3,
    )
    return "\n".join(diff)


def normalized_ast(source: bytes, filename: str) -> str:
    """AST dump without source positions; used for CONTROL_NOOP equality."""
    tree = ast.parse(source, filename=filename)
    return ast.dump(tree, annotate_fields=True, include_attributes=False)
