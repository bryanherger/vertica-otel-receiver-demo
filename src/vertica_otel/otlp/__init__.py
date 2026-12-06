"""OTLP serialization helpers."""

from __future__ import annotations

from .builder import (
    build_logs_request,
    build_metrics_request,
    message_to_dict,
)
from .severity import severity_number

__all__ = [
    "build_logs_request",
    "build_metrics_request",
    "message_to_dict",
    "severity_number",
]
