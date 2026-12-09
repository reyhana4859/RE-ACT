"""Remove common credentials and personal identifiers before external analysis."""

import re
from typing import Any

SECRET_KEY = re.compile(
    r"(?i)(?:api[_-]?key|token|password|secret|authorization|credential)"
)
SECRET_ASSIGNMENT = re.compile(
    r"(?i)([\"']?(?:api[_-]?key|token|password|secret|authorization|credential)[\"']?\s*[:=]\s*[\"']?)[^\"'\s,;}\]]+"
)
BEARER_TOKEN = re.compile(r"(?i)(\bbearer\s+)[a-z0-9_-]+(?:\.[a-z0-9_-]+)*")
URL_PASSWORD = re.compile(r"(?i)(https?://[^:/\s]+:)[^@/\s]+(@)")
EMAIL_ADDRESS = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)


def sanitize_text(value: str) -> str:
    """Mask common secrets and email addresses without logging source text."""
    value = SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", value)
    value = BEARER_TOKEN.sub(r"\1[REDACTED]", value)
    value = URL_PASSWORD.sub(r"\1[REDACTED]\2", value)
    return EMAIL_ADDRESS.sub("[REDACTED_EMAIL]", value)[:2000]


def sanitize_data(value: Any) -> Any:
    """Recursively sanitize JSON-like log data before it leaves the application."""
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if SECRET_KEY.search(str(key)) else sanitize_data(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_data(item) for item in value]
    if isinstance(value, str):
        return sanitize_text(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return sanitize_text(str(value))
