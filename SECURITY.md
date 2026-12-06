# Security policy

## Supported versions

The project is currently at 0.1.x (MVP). Security fixes are applied to the
latest release.

## Reporting a vulnerability

Please report security issues privately to the maintainers rather than opening
a public issue. Include:

- affected version
- configuration relevant to the issue
- a minimal reproduction
- impact assessment

Do not include real credentials, customer data, or production log contents.

## Security notes

- Use a dedicated `SYSMONITOR` database user rather than `dbadmin` where possible.
- Prefer `password_env` and `headers_env` over literal secrets in YAML.
- Use TLS for Vertica and OTLP in production.
- Query text is disabled by default.
- Bind the health server to loopback unless it is behind a trusted network or proxy.

See [docs/security.md](docs/security.md) for the full security guidance.
