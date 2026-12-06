# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## Demo repository

- Repackaged as a public demo/MVP repository named
  `vertica-otel-receiver-demo`.
- Replaced the Apache-2.0 license with the BSD 3-Clause license.
- Added demo screenshots and a walkthrough.
- Added an install guide for an existing Vertica cluster.
- Removed internal planning notes, the private demo run log, and the optional
  EC2-runner workflow from the published demo tree.

## [Unreleased]

- Updated the AWS demo Vertica package default to `26.3.0-3` for the current
  release test.
- Installed AWS CLI v2 explicitly in the AWS demo cloud-init and bootstrap
  scripts; Ubuntu 24.04 no longer provides the `awscli` apt package.
- Configured the swap file, swappiness, and disk readahead required by the
  Vertica installer on a default Ubuntu EC2 instance.
- Required a Vertica license for the 26.3 demo; Community Edition is no longer
  supported by the installer.
- Fixed the AWS demo log paths and granted the `verticadba` group access to the
  node catalog and `dbLog` files that the receiver reads.
- Made the Vertica bootstrap safe to re-run after the demo database exists.
- Removed a stale `/tmp/sales.csv` before seeding demo data on re-runs.
- Moved the AWS receiver health endpoint to port 8088 to avoid Vertica's own
  management listener on 8080, and fixed `editor.log` group ownership.
- Replaced the observability bootstrap's unpublished `:8889` check with a
  Prometheus scrape-target check.
- Enabled OTel Collector internal telemetry and added the
  **OTel Pipeline — Receiver to Collector** Grafana dashboard.
- Added optional Vertica enterprise license installation via
  `vertica_license_key` / `VERTICA_LICENSE_KEY`; the bootstrap script no longer
  passes `-Y` as the `-L` argument.

## [0.1.0] - 2026-12-02

### Added

- OTLP/HTTP and OTLP/gRPC exporters with headers, TLS, gzip, batching, and retries.
- Prometheus `/v1/metrics` collector with metric/label mapping and histogram reconstruction.
- SQL inventory collector for nodes, databases, subclusters, resource pools, host resources, node resources, query metrics, resource usage, and latest system samples.
- Query telemetry collector with counts, errors, duration/memory histograms, and long-running query events.
- Checkpointed Vertica log tailer with severity, component, node, error-code, multiline, and event extraction.
- Resource detection (`db.system=vertica`, database, version, mode, node identity).
- Health endpoints and Prometheus self-metrics.
- Dockerfile, Compose stack, systemd unit, Kubernetes manifests, Grafana dashboards.
- Two-instance AWS demo environment with Terraform, bootstrap scripts, Collector/Prometheus/Loki/Grafana stack, and a smoke-test script.
- Vendor Collector examples for Grafana Cloud, Datadog, Splunk, AWS CloudWatch, Azure Monitor, and New Relic.
- Unit tests, a live Vertica integration test, and a receiver -> real Collector -> upstream OTLP sink test harness.

### Known limitations

- No distributed tracing or synthetic query spans.
- Standalone Python OTLP producer rather than a Go Collector Contrib receiver.
- `/v1/metrics` authentication varies by Vertica release and may require dbadmin or a client certificate.
- Query resource-pool attribution depends on an optional `resource_acquisitions` join.
