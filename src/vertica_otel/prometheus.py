"""A small Prometheus text-exposition parser.

Vertica exposes a Prometheus-format endpoint at ``/v1/metrics``.  The receiver
does not depend on the Prometheus client library for parsing, because the text
format is simple and a local parser keeps deployments small.  The parser is
deliberately tolerant: malformed lines are reported as warnings and skipped so
one bad metric cannot stop a scrape.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


class PrometheusParseError(ValueError):
    """Raised only for structurally unusable input."""


@dataclass(frozen=True)
class PromSample:
    name: str
    labels: dict[str, str]
    value: float
    timestamp_ms: int | None = None


@dataclass
class ParsedPrometheus:
    samples: list[PromSample] = field(default_factory=list)
    types: dict[str, str] = field(default_factory=dict)
    help: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _parse_value(raw: str) -> float:
    lowered = raw.strip().lower()
    if lowered in {"nan", "+nan", "-nan"}:
        return math.nan
    if lowered in {"+inf", "inf"}:
        return math.inf
    if lowered == "-inf":
        return -math.inf
    return float(raw)


def _parse_labels(text: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index] in " \t,":
            index += 1
        if index >= length:
            break
        start = index
        while index < length and text[index] not in "= \t,":
            index += 1
        name = text[start:index].strip()
        while index < length and text[index] in " \t":
            index += 1
        if index >= length or text[index] != "=":
            raise PrometheusParseError(f"expected '=' after label {name!r}")
        index += 1
        while index < length and text[index] in " \t":
            index += 1
        if index >= length or text[index] != '"':
            raise PrometheusParseError(f"expected quoted value for label {name!r}")
        index += 1
        value_chars: list[str] = []
        while index < length:
            char = text[index]
            if char == "\\":
                index += 1
                if index >= length:
                    raise PrometheusParseError("dangling escape in label value")
                escaped = text[index]
                value_chars.append({"n": "\n", "t": "\t", "r": "\r"}.get(escaped, escaped))
                index += 1
                continue
            if char == '"':
                index += 1
                break
            value_chars.append(char)
            index += 1
        else:
            raise PrometheusParseError(f"unterminated value for label {name!r}")
        labels[name] = "".join(value_chars)
    return labels


def _split_metric_line(line: str) -> tuple[str, dict[str, str], str]:
    """Return (metric_name, labels, remainder_after_labels)."""

    index = 0
    length = len(line)
    while index < length and line[index] not in "{ \t":
        index += 1
    name = line[:index]
    if not name:
        raise PrometheusParseError("empty metric name")
    while index < length and line[index] in " \t":
        index += 1
    if index < length and line[index] == "{":
        depth = 0
        in_quote = False
        escaped = False
        start = index
        while index < length:
            char = line[index]
            if in_quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_quote = False
            else:
                if char == '"':
                    in_quote = True
                elif char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        index += 1
                        break
            index += 1
        else:
            raise PrometheusParseError("unterminated label set")
        labels = _parse_labels(line[start + 1 : index - 1])
        return name, labels, line[index:]
    return name, {}, line[index:]


def parse_prometheus(text: str) -> ParsedPrometheus:
    """Parse Prometheus text exposition data."""

    parsed = ParsedPrometheus()
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("# HELP "):
                parts = line[7:].split(None, 1)
                if len(parts) == 2:
                    parsed.help[parts[0]] = parts[1]
            elif line.startswith("# TYPE "):
                parts = line[7:].split(None, 1)
                if len(parts) == 2:
                    parsed.types[parts[0]] = parts[1].strip().lower()
            continue
        try:
            name, labels, remainder = _split_metric_line(line)
            # Strip an optional exemplar.  Examples are after a space-hash and
            # are not needed for the metrics themselves.
            if " #" in remainder:
                remainder = remainder.split(" #", 1)[0]
            fields = remainder.split()
            if not fields:
                raise PrometheusParseError("missing sample value")
            value = _parse_value(fields[0])
            timestamp_ms: int | None = None
            if len(fields) > 1:
                try:
                    timestamp_ms = int(float(fields[1]))
                except ValueError as exc:
                    raise PrometheusParseError("invalid sample timestamp") from exc
            parsed.samples.append(
                PromSample(name=name, labels=labels, value=value, timestamp_ms=timestamp_ms)
            )
        except (PrometheusParseError, ValueError) as exc:
            parsed.warnings.append(f"line {line_number}: {exc}")
    if parsed.warnings and not parsed.samples:
        raise PrometheusParseError("no valid samples found: " + "; ".join(parsed.warnings[:3]))
    return parsed
