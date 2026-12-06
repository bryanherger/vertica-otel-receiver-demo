"""Tail Vertica log files and convert them to OTLP logs.

The parser understands the common ``vertica.log`` layout::

    2026-01-02 03:04:05.678 Init Session:0x... [Main] <INFO> message

It also understands spread's bracketed timestamps and plain Python logging
lines.  Unknown formats are still forwarded with the timestamp of the poll, so a
format change degrades gracefully instead of losing log data.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..config import LogFileConfig, LogsCollectorConfig
from ..models import CollectorResult, LogEvent, Resource
from ..otlp.severity import severity_number
from ..state import StateStore
from .base import CollectorContext

LOGGER = logging.getLogger(__name__)

_ISO_RE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,9})?)\s+(?P<rest>.*)$"
)
_SPREAD_RE = re.compile(
    r"^\[(?P<timestamp>[A-Za-z]{3}\s+\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\s+\d{2}:\d{2}:\d{2})\]\s*(?P<rest>.*)$"
)
_COMPONENT_RE = re.compile(r"\[([^\]]+)\]")
_SEVERITY_ANGLE_RE = re.compile(r"<([A-Za-z]+)>")
_SEVERITY_WORD_RE = re.compile(
    r"^(TRACE|LOG|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ROLLBACK|INTERNAL|FATAL|PANIC)\b",
    re.IGNORECASE,
)
_NODE_RE = re.compile(r"\b(v_[A-Za-z0-9_]+_node\d+)\b", re.IGNORECASE)
_ERROR_CODE_RE = re.compile(r"\b([0-9A-Z]{5})/(\d{4})\b")
_THREAD_RE = re.compile(r"^((?:Init |Spread |SafetyShutdown )?(?:Session|Client|ResourceManager|SafetyShutdown)\S*)", re.IGNORECASE)


@dataclass
class ParsedLine:
    timestamp_ns: int | None
    rest: str
    severity_text: str
    component: str
    thread: str
    node: str
    error_code: str
    error_detail: str
    event_name: str | None


def _parse_timestamp(raw: str, tz: ZoneInfo) -> int | None:
    normalized = raw.replace(",", ".")
    try:
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            parsed = datetime.strptime(raw, "%a %d %b %Y %H:%M:%S")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return int(parsed.timestamp() * 1_000_000_000)
    except ValueError:
        return None


def _derive_event(text: str) -> str | None:
    lowered = text.lower()
    if "new log" in lowered:
        return "vertica.log.rotation"
    if "left the cluster" in lowered:
        return "vertica.node.left_cluster"
    if "node down" in lowered:
        return "vertica.node.down"
    if "shutdown in progress" in lowered:
        return "vertica.cluster.shutdown"
    if "out of memory" in lowered:
        return "vertica.memory.pressure"
    return None


def parse_line(line: str, tz: ZoneInfo) -> ParsedLine | None:
    line = line.rstrip("\r\n")
    if not line.strip():
        return None
    iso_match = _ISO_RE.match(line)
    spread_match = _SPREAD_RE.match(line)
    if iso_match:
        timestamp_ns = _parse_timestamp(iso_match.group("timestamp"), tz)
        rest = iso_match.group("rest")
    elif spread_match:
        timestamp_ns = _parse_timestamp(spread_match.group("timestamp"), tz)
        rest = spread_match.group("rest")
    else:
        return ParsedLine(
            timestamp_ns=None,
            rest=line,
            severity_text="INFO",
            component="",
            thread="",
            node="",
            error_code="",
            error_detail="",
            event_name=None,
        )

    component_match = _COMPONENT_RE.search(rest)
    component = component_match.group(1) if component_match else ""
    severity_match = _SEVERITY_ANGLE_RE.search(rest)
    if severity_match:
        severity_text = severity_match.group(1).upper()
    else:
        word_match = _SEVERITY_WORD_RE.match(rest.strip())
        severity_text = word_match.group(1).upper() if word_match else "INFO"
    node_match = _NODE_RE.search(rest)
    node = node_match.group(1) if node_match else ""
    error_match = _ERROR_CODE_RE.search(rest)
    error_code = error_match.group(1) if error_match else ""
    error_detail = error_match.group(2) if error_match else ""
    thread_match = _THREAD_RE.match(rest.strip())
    thread = thread_match.group(1) if thread_match else ""
    return ParsedLine(
        timestamp_ns=timestamp_ns,
        rest=rest.strip(),
        severity_text=severity_text,
        component=component,
        thread=thread,
        node=node,
        error_code=error_code,
        error_detail=error_detail,
        event_name=_derive_event(rest),
    )


def _resource_for(
    context: CollectorContext, file_config: LogFileConfig, node: str
) -> Resource:
    extra = {
        "vertica.log.file": file_config.path,
        "vertica.log.component": file_config.component,
    }
    if node:
        return context.resource_for_node(node).merged(extra)
    return context.base_resource.merged(extra)


def parse_lines(
    lines: list[str],
    context: CollectorContext,
    file_config: LogFileConfig,
    tz: ZoneInfo,
    *,
    derive_events: bool,
    multiline: bool,
) -> list[LogEvent]:
    events: list[LogEvent] = []
    current: LogEvent | None = None
    current_lines = 0

    def flush() -> None:
        nonlocal current, current_lines
        if current is not None:
            if current_lines > 1:
                current.attributes["vertica.log.multiline_lines"] = max(0, current_lines - 1)
            events.append(current)
        current = None
        current_lines = 0

    for line in lines:
        parsed = parse_line(line, tz)
        if parsed is None:
            continue
        if parsed.timestamp_ns is None:
            # Vertica stack traces and continuation lines are indented.  Only
            # merge those into the previous record; an unindented line in a
            # file without timestamps (for example Spread's dbLog) is its own
            # event rather than one giant multiline record.
            if multiline and current is not None and line[:1].isspace():
                current.body += "\n" + line.rstrip("\r\n")
                current_lines += 1
                continue
            parsed.timestamp_ns = time.time_ns()
        flush()
        resource = _resource_for(context, file_config, parsed.node)
        attributes: dict[str, Any] = {
            "vertica.log.file": file_config.path,
            "vertica.log.component": parsed.component or file_config.component,
            "vertica.log.severity": parsed.severity_text,
        }
        if parsed.thread:
            attributes["vertica.log.thread"] = parsed.thread
        if parsed.node:
            attributes["vertica.node.name"] = parsed.node
        if parsed.error_code:
            attributes["vertica.error.code"] = parsed.error_code
            attributes["vertica.error.detail"] = parsed.error_detail
        body = parsed.rest
        event_name = parsed.event_name if derive_events else None
        if event_name:
            attributes["event.name"] = event_name
        current = LogEvent(
            body=body,
            resource=resource,
            timestamp_ns=parsed.timestamp_ns,
            observed_timestamp_ns=time.time_ns(),
            severity_text=parsed.severity_text,
            severity_number=severity_number(parsed.severity_text),
            attributes=attributes,
            event_name=event_name,
        )
        current_lines = 1
    flush()
    return events


@dataclass
class FileCheckpoint:
    inode: int
    offset: int
    size: int
    mtime_ns: int

    def to_dict(self) -> dict[str, int]:
        return {
            "inode": self.inode,
            "offset": self.offset,
            "size": self.size,
            "mtime_ns": self.mtime_ns,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> FileCheckpoint:
        return cls(
            inode=int(raw.get("inode", 0)),
            offset=int(raw.get("offset", 0)),
            size=int(raw.get("size", 0)),
            mtime_ns=int(raw.get("mtime_ns", 0)),
        )


class FileTailer:
    def __init__(self, path: Path, max_bytes: int, start_at: str):
        self.path = path
        self.max_bytes = max(1024, max_bytes)
        self.start_at = start_at

    def read(self, checkpoint: FileCheckpoint | None) -> tuple[list[str], FileCheckpoint | None, str | None]:
        try:
            stat = self.path.stat()
        except OSError as exc:
            return [], checkpoint, f"{self.path}: {exc}"
        if checkpoint is None:
            offset = 0 if self.start_at == "beginning" else stat.st_size
            checkpoint = FileCheckpoint(
                inode=stat.st_ino,
                offset=offset,
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
            )
        elif checkpoint.inode != stat.st_ino or stat.st_size < checkpoint.offset:
            # Rotation or truncation: start at the beginning of the new file.
            checkpoint = FileCheckpoint(
                inode=stat.st_ino,
                offset=0,
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
            )
        else:
            checkpoint = FileCheckpoint(
                inode=stat.st_ino,
                offset=min(checkpoint.offset, stat.st_size),
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
            )
        if checkpoint.offset >= stat.st_size:
            return [], checkpoint, None
        try:
            with self.path.open("rb") as handle:
                handle.seek(checkpoint.offset)
                data = handle.read(self.max_bytes)
        except OSError as exc:
            return [], checkpoint, f"{self.path}: {exc}"
        lines: list[str] = []
        consumed = 0
        for raw_line in data.splitlines(keepends=True):
            if not raw_line.endswith(b"\n") and len(raw_line) < len(data):
                # A partial line in the middle of a read is unusual; treat it as
                # text but do not advance beyond the last complete newline.
                break
            if raw_line.endswith(b"\n"):
                lines.append(raw_line.decode("utf-8", errors="replace"))
                consumed += len(raw_line)
            else:
                # Do not consume an unterminated final line yet.
                break
        new_checkpoint = FileCheckpoint(
            inode=stat.st_ino,
            offset=checkpoint.offset + consumed,
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
        )
        return lines, new_checkpoint, None


class LogCollector:
    name = "logs"

    def __init__(self, config: LogsCollectorConfig):
        self.config = config
        self.interval = config.interval
        try:
            self.tz = ZoneInfo(config.timezone)
        except Exception as exc:
            from ..config import ConfigError

            raise ConfigError(f"unknown log timezone {config.timezone!r}: {exc}") from exc
        self._warned: set[str] = set()

    def collect(self, context: CollectorContext) -> CollectorResult:
        state_path = context.config.resolve_path(context.config.service.state_dir)
        store = StateStore(state_path)
        state = store.read_json(self.config.checkpoint_file, default={"files": {}})
        if not isinstance(state, dict):
            state = {"files": {}}
        files_state = state.get("files")
        if not isinstance(files_state, dict):
            files_state = {}
        new_files_state = dict(files_state)
        result = CollectorResult()
        total_lines = 0
        for file_config in self.config.files:
            path = context.config.resolve_path(file_config.path)
            start_at = file_config.start_at or self.config.start_at
            raw_checkpoint = files_state.get(str(path))
            checkpoint = (
                FileCheckpoint.from_dict(raw_checkpoint)
                if isinstance(raw_checkpoint, dict)
                else None
            )
            tailer = FileTailer(path, self.config.max_bytes_per_poll, start_at)
            lines, new_checkpoint, error = tailer.read(checkpoint)
            if error:
                if str(path) not in self._warned:
                    LOGGER.warning("log collector: %s", error)
                    self._warned.add(str(path))
                continue
            self._warned.discard(str(path))
            if new_checkpoint is not None:
                new_files_state[str(path)] = new_checkpoint.to_dict()
            total_lines += len(lines)
            if lines:
                result.logs.extend(
                    parse_lines(
                        lines,
                        context,
                        file_config,
                        self.tz,
                        derive_events=self.config.derive_events,
                        multiline=self.config.multiline,
                    )
                )
        result.stats = {"lines": total_lines, "events": len(result.logs)}
        if new_files_state != files_state:
            new_state = {"files": new_files_state}

            def commit() -> None:
                store.write_json(self.config.checkpoint_file, new_state)

            result.commit = commit
        return result
