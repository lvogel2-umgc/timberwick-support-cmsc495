"""
Author: Belqis Wahidi

Redacts personal data from customer text before it leaves the AI layer: before it is sent to
an external language model and before conversation context is reused. This is the
"sanitized_context" step from our Unit 3 design.
"""

import re

_PATTERNS = (
    # Card numbers: 13 to 19 digits, optionally separated by spaces or dashes.
    ("[card number]", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("[email]", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("[ssn]", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    (
        "[phone]",
        re.compile(r"(?<!\w)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b"),
    ),
)


def redact(text: str) -> str:
    """Replace card numbers, emails, SSNs, and phone numbers with placeholders."""
    for placeholder, pattern in _PATTERNS:
        text = pattern.sub(placeholder, text)
    return text
