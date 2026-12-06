# Logs

## Supported files

The receiver tails any newline-delimited file, but the parser is tuned for:

- `vertica.log` — database events, session events, errors, shutdowns
- `spread.log` — cluster messaging events
- `agent.log` — management-agent / Python logging output
- `adminTools.log` — admin tooling output

Paths vary by installation. On a standard single-node install the database log is under the catalog path:

```text
/home/dbadmin/<database>/<node>_catalog/vertica.log
```

`v_catalog.nodes.catalog_path` points at the `Catalog` directory; the log is one level above it. The receiver does not query that path automatically because the service account may not have read permission. Configure explicit paths.

## Parsing

The parser understands the common Vertica format:

```text
2026-01-02 03:04:07.200 Init Session:0xabc123 [Main] <ERROR> @v_eedb_node0001: 57V03/4748: Shutdown in progress.
```

It extracts:

- timestamp
- severity (`<ERROR>` or a leading severity word)
- component (`[Main]`, `[Comms]`, ...)
- thread/session token (`Init Session:...`, `Spread Client:...`)
- node name (`v_..._nodeNNNN`)
- Vertica error code/detail (`57V03/4748`)

Spread's bracketed format is also supported:

```text
[Thu 15 Dec 2016 01:49:48] G_handle_reg_memb: ...
```

Unknown formats are forwarded as `INFO` records with the current timestamp. This avoids losing data when Vertica changes a message format.

## Severity mapping

| Vertica | OTel severity | Number |
|---|---|---|
| `TRACE` | TRACE | 1 |
| `LOG`, `DEBUG` | DEBUG | 5 |
| `INFO` | INFO | 9 |
| `NOTICE` | INFO2 | 10 |
| `WARNING`, `WARN` | WARN | 13 |
| `ERROR`, `ROLLBACK` | ERROR | 17 |
| `INTERNAL` | ERROR2 | 18 |
| `FATAL` | FATAL | 21 |
| `PANIC` | FATAL2 | 22 |

## Attributes

| Attribute | Description |
|---|---|
| `vertica.log.file` | Source file path |
| `vertica.log.component` | Component from brackets or file config |
| `vertica.log.severity` | Original severity text |
| `vertica.log.thread` | Session/thread token when present |
| `vertica.node.name` | Node parsed from the line |
| `vertica.error.code` | Vertica error code, if present |
| `vertica.error.detail` | Vertica error detail, if present |
| `vertica.log.multiline_lines` | Number of continuation lines merged into the body |
| `event.name` | Derived event name, when enabled |

Derived event names include:

- `vertica.log.rotation` — `New log`
- `vertica.node.left_cluster` — `left the cluster`
- `vertica.node.down` — `Node Down`
- `vertica.cluster.shutdown` — `Shutdown in progress`
- `vertica.memory.pressure` — `Out of memory`

Disable with `collectors.logs.derive_events: false`.

## Checkpoints and rotation

Checkpoints are stored in `service.state_dir/collectors.logs.checkpoint_file` as JSON:

```json
{
  "files": {
    "/path/to/vertica.log": {
      "inode": 12345,
      "offset": 987654,
      "size": 987654,
      "mtime_ns": 1760000000000000000
    }
  }
}
```

Behavior:

- New file with no checkpoint: `start_at: end` skips existing content; `beginning` reads from the start.
- File grows: reads from the previous offset.
- Inode changes (rotation): reads the new file from the beginning.
- File shrinks (truncation): reads from the beginning.
- Final line without a newline: held until a newline arrives, so a record is never split in a way that loses its tail.

Checkpoints are committed only after the OTLP export succeeds. If the exporter is down, the same log lines are retried on the next poll (at-least-once).

## Multiline records

When `multiline: true`, lines without a timestamp are appended to the previous log record. A common example is a stack trace or a multi-line error detail. The body keeps the newlines and `vertica.log.multiline_lines` records the number of continuation lines.

If the file is truncated between the timestamp line and its continuation lines, the continuation may be emitted as a separate record. This is rare and preferable to losing the continuation.

## Timezones

Vertica writes naive local timestamps. Set `collectors.logs.timezone` to the database host's timezone, for example:

```yaml
timezone: America/New_York
```

The default is `UTC`. If timestamps already include an offset, the offset is preserved and the configured timezone is not applied.

## Performance

- `max_bytes_per_poll` caps work per file per interval.
- Set `interval` to `10s`–`30s`; logs are not a high-frequency metrics source.
- `start_at: end` avoids replaying a large historical log on first run.
- If the receiver account cannot read a log file, the collector logs a warning once per path and continues.
- The process must run with the `verticadba` supplementary group (or equivalent ACL) to read `vertica.log` under `/home/dbadmin`. On systemd, set `SupplementaryGroups=verticadba`; in Docker, add the host GID with `--group-add`.

## Security

Logs can contain SQL literals, user names, host names, and error details. Treat the OTLP backend and any Collector debug exporter as sensitive. The receiver does not redact log bodies by default; use backend-side retention and access controls.
