"""Map textual Vertica log severities to OpenTelemetry severity numbers."""

from __future__ import annotations

SEVERITY_MAP: dict[str, int] = {
    "TRACE": 1,
    "LOG": 5,
    "DEBUG": 5,
    "INFO": 9,
    "NOTICE": 10,
    "WARN": 13,
    "WARNING": 13,
    "ERROR": 17,
    "ROLLBACK": 17,
    "INTERNAL": 18,
    "FATAL": 21,
    "PANIC": 22,
}


def severity_number(text: str) -> int:
    return SEVERITY_MAP.get(text.strip().upper(), 9)
