from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from vertica_otel.collectors.base import CollectorContext
from vertica_otel.collectors.logs import (
    FileTailer,
    LogCollector,
    parse_line,
    parse_lines,
)
from vertica_otel.config import AppConfig, LogFileConfig, LogsCollectorConfig
from vertica_otel.models import Resource
from vertica_otel.selfmetrics import SelfMetrics

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _context(tmp_path: Path) -> CollectorContext:
    config = AppConfig()
    config.service.state_dir = str(tmp_path / "state")
    config.source_path = tmp_path / "config.yaml"
    return CollectorContext(
        config=config,
        client=None,  # type: ignore[arg-type]
        base_resource=Resource({"service.name": "vertica", "db.system": "vertica"}),
        self_metrics=SelfMetrics(),
    )


def test_parse_vertica_line() -> None:
    line = (
        "2026-01-02 03:04:07.200 Init Session:0xabc123 [Main] <ERROR> "
        "@v_eedb_node0001: 57V03/4748: Shutdown in progress."
    )
    parsed = parse_line(line, ZoneInfo("UTC"))
    assert parsed is not None
    assert parsed.timestamp_ns is not None
    assert parsed.severity_text == "ERROR"
    assert parsed.component == "Main"
    assert parsed.thread.startswith("Init Session")
    assert parsed.node == "v_eedb_node0001"
    assert parsed.error_code == "57V03"
    assert parsed.error_detail == "4748"
    assert parsed.event_name == "vertica.cluster.shutdown"


def test_parse_spread_timestamp() -> None:
    parsed = parse_line("[Thu 15 Dec 2016 01:49:48] hello", ZoneInfo("UTC"))
    assert parsed is not None
    assert parsed.timestamp_ns is not None
    assert parsed.rest == "hello"


def test_parse_lines_multiline_and_events() -> None:
    context = _context(Path("/tmp"))
    file_config = LogFileConfig(path=str(FIXTURES / "vertica.log"), component="vertica")
    events = parse_lines(
        (FIXTURES / "vertica.log").read_text(encoding="utf-8").splitlines(keepends=True),
        context,
        file_config,
        ZoneInfo("UTC"),
        derive_events=True,
        multiline=True,
    )
    assert len(events) == 4
    warning = next(event for event in events if event.severity_text == "WARNING")
    assert "continuation line one" in warning.body
    assert "continuation line two" in warning.body
    assert warning.attributes["vertica.log.multiline_lines"] == 2
    assert warning.event_name == "vertica.memory.pressure"
    assert events[1].event_name == "vertica.node.left_cluster"
    assert events[0].event_name == "vertica.log.rotation"


def test_unindented_untimestamped_lines_are_separate_events() -> None:
    context = _context(Path("/tmp"))
    file_config = LogFileConfig(path="/tmp/spread.log", component="spread")
    events = parse_lines(
        ["line one\n", "line two\n", "    continuation\n", "line three\n"],
        context,
        file_config,
        ZoneInfo("UTC"),
        derive_events=False,
        multiline=True,
    )
    assert len(events) == 3
    assert events[0].body == "line one"
    assert events[1].body == "line two\n    continuation"
    assert events[2].body == "line three"


def test_file_tailer_read_and_append(tmp_path: Path) -> None:
    path = tmp_path / "vertica.log"
    path.write_text("first line\nsecond line\n", encoding="utf-8")
    tailer = FileTailer(path, max_bytes=1024, start_at="beginning")
    lines, checkpoint, error = tailer.read(None)
    assert error is None
    assert lines == ["first line\n", "second line\n"]
    assert checkpoint is not None
    assert checkpoint.offset == path.stat().st_size
    with path.open("a", encoding="utf-8") as handle:
        handle.write("third line\n")
    lines, checkpoint2, error = tailer.read(checkpoint)
    assert error is None
    assert lines == ["third line\n"]
    assert checkpoint2 is not None
    assert checkpoint2.offset == path.stat().st_size


def test_file_tailer_does_not_consume_partial_line(tmp_path: Path) -> None:
    path = tmp_path / "vertica.log"
    path.write_text("complete\npartial", encoding="utf-8")
    tailer = FileTailer(path, max_bytes=1024, start_at="beginning")
    lines, checkpoint, _ = tailer.read(None)
    assert lines == ["complete\n"]
    assert checkpoint is not None
    assert checkpoint.offset == len("complete\n")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(" line\n")
    lines, _, _ = tailer.read(checkpoint)
    assert lines == ["partial line\n"]


def test_file_tailer_handles_truncation(tmp_path: Path) -> None:
    path = tmp_path / "vertica.log"
    path.write_text("old content\n", encoding="utf-8")
    tailer = FileTailer(path, max_bytes=1024, start_at="beginning")
    lines, checkpoint, _ = tailer.read(None)
    assert lines == ["old content\n"]
    path.write_text("new\n", encoding="utf-8")
    lines, checkpoint2, _ = tailer.read(checkpoint)
    assert lines == ["new\n"]
    assert checkpoint2 is not None


def test_log_collector_commits_checkpoint(tmp_path: Path) -> None:
    log_path = tmp_path / "vertica.log"
    log_path.write_text("2026-01-02 03:04:05.678 INFO New log\n", encoding="utf-8")
    context = _context(tmp_path)
    config = LogsCollectorConfig(
        files=[LogFileConfig(path=str(log_path), component="vertica")],
        start_at="beginning",
        timezone="UTC",
    )
    collector = LogCollector(config)
    result = collector.collect(context)
    assert len(result.logs) == 1
    assert result.commit is not None
    result.commit()
    state_file = tmp_path / "state" / "logs.json"
    assert state_file.exists()


def test_log_collector_start_at_end_skips_existing(tmp_path: Path) -> None:
    log_path = tmp_path / "vertica.log"
    log_path.write_text("2026-01-02 03:04:05.678 INFO Existing\n", encoding="utf-8")
    context = _context(tmp_path)
    config = LogsCollectorConfig(
        files=[LogFileConfig(path=str(log_path), component="vertica")],
        start_at="end",
        timezone="UTC",
    )
    collector = LogCollector(config)
    result = collector.collect(context)
    assert result.logs == []
    assert result.commit is not None
    result.commit()
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("2026-01-02 03:04:06.000 INFO New\n")
    result = collector.collect(context)
    assert len(result.logs) == 1
    assert "New" in result.logs[0].body
