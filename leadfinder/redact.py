"""Strip credentials from text before it is stored or logged."""
import re

_PATTERNS = [
    (re.compile(r"(/bot)\d+:[A-Za-z0-9_-]+"), r"\1[redacted]"),
    (re.compile(r"([?&](?:key|api_key|token)=)[^&\s'\"]+", re.I), r"\1[redacted]"),
]


def redact(value):
    text = str(value)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text
