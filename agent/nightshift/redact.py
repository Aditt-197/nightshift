"""Scrub secrets out of cluster output before the model, the audit log or a report sees it.

RBAC already stops us reading Secret objects. This catches the other way secrets leak:
people print them in logs and paste them into ConfigMaps and env vars. It is pattern
matching, so treat it as a safety net, not a guarantee.
"""
from __future__ import annotations

import re

MASK = "[REDACTED]"
_SECRET_WORD = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credentials?)"
SECRET_NAME_RE = re.compile(_SECRET_WORD, re.IGNORECASE)

_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL), MASK),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"), MASK),                       # JWTs
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), MASK),                           # AWS key ids
    (re.compile(r"\b(?:gh[pousr]_|sk-|xox[abprs]-)[\w-]{16,}"), MASK),              # GitHub, OpenAI-style, Slack
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), rf"\1 {MASK}"),
    (re.compile(r"(\w+://[^\s:/@]+:)[^\s@/]+(@)"), rf"\1{MASK}\2"),                 # scheme://user:pass@host
    # password=hunter2, "api_key": "abc", DB_PASSWORD: abc
    (re.compile(rf"(?i)([\w-]*{_SECRET_WORD}[\w-]*[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}}]+)"), rf"\1{MASK}"),
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_value(name: str, value: str) -> str:
    """For key/value data, where the key's name is the best clue."""
    return MASK if SECRET_NAME_RE.search(name) else redact(value)
