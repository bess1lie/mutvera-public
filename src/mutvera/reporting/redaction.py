"""Field-aware redaction for report output.

Applies only to report representations; the original source and execution
results remain unchanged. Identical input always yields identical output.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

# (label, pattern, keep_label) pairs applied in order.
_PATTERNS: tuple[tuple[str, re.Pattern[str], bool], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE), keep)
    for label, pattern, keep in [
        ("synthetic_secret", r"mutvera-demo-secret-not-real", False),
        (
            "private_key_block",
            r"-----BEGIN [A-Z ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+PRIVATE KEY-----",
            False,
        ),
        ("authorization_line", r"(?mi)^(authorization)[^\n]*$", True),
        ("bearer_token", r"\bbearer\s+[A-Za-z0-9._=\-+/]{6,}\b", True),
        ("aws_access_key", r"AKIA[0-9A-Z]{16}", False),
        ("github_token", r"gh[pousr]_[A-Za-z0-9]{36,}", False),
        ("github_fine_grained", r"github_pat_[A-Za-z0-9_]{22,}", False),
        ("slack_token", r"xox[abprs]-[A-Za-z0-9\-]{10,}", False),
        ("openai_style_key", r"sk-[A-Za-z0-9_\-]{16,}", False),
        ("google_api_key", r"AIza[0-9A-Za-z_\-]{35}", False),
        ("telegram_bot_token", r"\b\d{8,10}:[A-Za-z0-9_\-]{30,}\b", False),
        ("jwt_token", r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b", False),
        (
            "labeled_secret",
            r"(password|passwd|secret|token|api[_-]?key|private[_-]?key|credential|secret[_-]?key)(\s*[:=]\s*|\s+)([^\s,;]{4,})",
            True,
        ),
        (
            "synthetic_test_marker",
            r"(FAKE_API_KEY|NOT_REAL_|TEST_ONLY_CREDENTIALS?|SYNTHETIC_DO_NOT_USE)_[A-Za-z0-9_\-]+",
            False,
        ),
        ("long_hex", r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])", False),
    ]
)


def redact_text(value: str) -> str:
    redacted = value
    for label, pattern, keep_label in _PATTERNS:
        if keep_label:
            if label == "authorization_line":
                redacted = pattern.sub(lambda m: m.group(1) + ": " + REDACTED, redacted)
            elif label == "labeled_secret":
                redacted = pattern.sub(lambda m: m.group(1) + m.group(2) + REDACTED, redacted)
            elif label == "bearer_token":
                redacted = pattern.sub(
                    lambda m: m.group(0).split(" ")[0] + " " + REDACTED, redacted
                )
        else:
            redacted = pattern.sub(REDACTED, redacted)
    return redacted


def redact_string_maybe(value: str, *, preserve_hashes: bool = False) -> str:
    if not preserve_hashes:
        return redact_text(value)
    preserved: list[str] = []

    def _hold(match: re.Match[str]) -> str:
        captured = match.group(0)
        preserved.append(captured)
        return f"\x00PRES{len(preserved) - 1}\x00"

    digest_re = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{64}(?![0-9a-fA-F])")
    held = digest_re.sub(_hold, value)
    redacted = redact_text(held)
    for index, original in enumerate(preserved):
        redacted = redacted.replace(f"\x00PRES{index}\x00", original)
    return redacted
