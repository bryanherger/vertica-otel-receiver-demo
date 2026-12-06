# Security

## Threat model

The receiver is a read-only telemetry bridge. It connects to Vertica, reads system views and logs, and sends telemetry to an OTLP endpoint. The main risks are:

- Credential exposure in configuration, logs, or process arguments.
- Over-privileged database access.
- Sensitive SQL literals or log lines leaving the database.
- Unauthenticated access to the health/self-metrics endpoint.
- A compromised OTLP destination receiving database metadata.

## Vertica credentials

- Prefer `password_env` over a literal password in YAML.
- Use a dedicated user, not `dbadmin`, for the SQL collectors:

  ```sql
  CREATE USER otel_monitor IDENTIFIED BY '<strong-password>';
  GRANT SYSMONITOR TO otel_monitor;
  ```

- The receiver never writes the password to logs. `validate-config` redacts it.
- The optional `/v1/metrics` endpoint may require the dbadmin password. If so, treat that password as a separate secret and scope the receiver's network access carefully.

## TLS

- Use `tlsmode: verify-full` (or `verify-ca`) for Vertica whenever the server certificate is available.
- Use `https://` with `otlp.tls.ca_file` for OTLP when the Collector is not on a trusted local network.
- `insecure_skip_verify` and `insecure: true` are development conveniences. Do not use them in production.
- The receiver does not implement certificate pinning; rely on the system trust store or an explicit CA bundle.

## Query text and logs

- `collectors.queries.include_query_text` is **false** by default. SQL can contain literals, PII, or secrets.
- Log bodies are forwarded without redaction. Vertica logs can contain SQL, user names, host names, and error details.
- Configure backend retention, access control, and field-level redaction according to your data policy.
- If query text is enabled, set `query_text_max_length` to a small value.

## Health endpoint

- The default bind is `127.0.0.1:8080`.
- If you bind to `0.0.0.0`, place it behind a private network, firewall, or authenticating proxy.
- `/metrics` exposes receiver counters, not database contents. `/readyz` exposes the database name and version. Treat both as internal telemetry.

## File permissions

- Run the receiver as a dedicated unprivileged account.
- Grant read access to the specific log files, not the entire `dbadmin` home directory, where possible.
- The state directory must be writable by the service account but should not be world-readable.
- If using Kubernetes `hostPath`, use a read-only mount for logs and a separate writable volume for state.

## Network exposure

- The receiver makes outbound connections to Vertica and the OTLP endpoint. It does not need inbound access except the optional health port.
- Restrict egress to the database port and the OTLP endpoint.
- When using a Collector sidecar, bind OTLP receivers to loopback or a private pod network.

## Supply chain

- Dependencies are pinned by minimum versions in `pyproject.toml`; use a lock file or image digest pinning in production.
- The Docker image runs as a non-root user.
- Review `pip install` and Collector image versions before deployment.
- The project has no telemetry of its own beyond the configured OTLP export.

## Reporting

Please report security issues through GitHub private vulnerability reporting (Security tab → Advisories → Report a vulnerability) rather than opening a public issue. Include the affected version, configuration, and a minimal reproduction. Do not include real credentials or customer data.
