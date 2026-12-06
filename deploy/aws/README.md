# AWS demo assets

The full guide is [docs/aws-demo.md](../../docs/aws-demo.md).

This directory contains:

- `terraform/` — VPC, security groups, two EC2 instances, EBS volumes, S3 artifact bucket, IAM/SSM wiring
- `scripts/cloud-init-common.sh` — first-boot packages for both instances
- `scripts/bootstrap-vertica.sh` — Vertica install, demo database, receiver install
- `scripts/bootstrap-observability.sh` — Docker Compose stack with Collector, Prometheus, Loki, Grafana
- `scripts/package-demo.sh` — package the committed repo and optionally upload it to S3
- `scripts/demo-smoke.sh` — verify receiver, metrics, and logs from the administrator workstation
- `config/vertica-otel-aws.yaml` — receiver config template
- `observability/` — Collector, Prometheus, Loki, and Grafana provisioning

The Vertica `.deb` package and license are **not** part of this repository. Upload
your own files to the S3 bucket created by Terraform, as described in the guide.

Quick sequence:

```bash
cd deploy/aws/terraform
cp terraform.tfvars.example terraform.tfvars
# edit admin_cidr and key_name
terraform init
terraform apply

# upload the Vertica package, license, and project tarball shown by
# `terraform output`; then run the two bootstrap scripts over SSH
```
