# AWS demo environment: Vertica → receiver → Collector → Prometheus/Loki/Grafana

This guide builds a self-contained AWS demo of the Vertica OpenTelemetry receiver.
The default stack uses **10 vCPU** of Running On-Demand Standard capacity: an
8-vCPU `m6i.2xlarge` for Vertica and a 2-vCPU `t3.large` for observability. If
your account has a 6-vCPU quota, use `vertica_instance_type = "m6i.xlarge"` (4
vCPU) instead. The core demo uses two EC2 instances and leaves room for a load
generator or a small Vertica cluster later.

The demo proves the complete path:

```text
Vertica node
  ├─ Vertica 26.3 (single-node demo database)
  ├─ vertica-otel receiver
  │    ├─ /v1/metrics
  │    ├─ v_catalog / v_monitor
  │    └─ vertica.log, editor.log, dbLog, agent.log
  │
  └── OTLP/HTTP :4318
            │
            ▼
Observability node
  ├─ OpenTelemetry Collector
  │    ├─ prometheus exporter :8889
  │    └─ OTLP/HTTP → Loki native endpoint
  ├─ Prometheus :9090
  ├─ Loki :3100
  └─ Grafana :3000
```

> Status: the Terraform configuration has been `terraform fmt`/`terraform validate` checked and the complete stack was deployed successfully on 2026-12-04 using Vertica `26.3.0-3`. Treat a new account or region as a lab deployment and inspect the plan before applying. The Vertica package and license are **not** included in this repository; you must obtain them from Rocket Software / your Vertica account. Screenshots from the validated run are in [demo-walkthrough.md](demo-walkthrough.md).

## 1. What you need

### AWS account and quota

- Permission to create: VPC, subnets, security groups, EC2 instances, EBS volumes, S3 bucket, IAM role/instance profile, SSM parameters, Elastic IPs.
- At least **10 vCPU quota** for the default `m6i.2xlarge` (8 vCPU) plus `t3.large` (2 vCPU). Check **Service Quotas → EC2 → Running On-Demand Standard instances**.
- An existing EC2 key pair in the target region.
- Your public IP address in CIDR form for SSH/Grafana access.
- AWS CLI v2 and Terraform **1.6+** locally. Terraform 1.9.8 was used to validate the configuration.

### Vertica package/license

You need a Vertica **26.3.0-3 amd64 `.deb`** package and a valid Vertica license appropriate for a single-node demo. Vertica 26.3 no longer supports the Community Edition license, so a trial or enterprise license file is required. Obtain both from Rocket Software / your Vertica account. The demo does not redistribute Vertica.

Upload your license to S3 and set
`vertica_license_key = "install/vertica_license.xml"` in `terraform.tfvars`.
`install_vertica -L` takes a **file path**, not a boolean flag.

A Vertica Marketplace AMI can replace the package install if your account has the subscription; see [Alternative: Vertica Marketplace AMI](#alternative-vertica-marketplace-ami).

### Cost expectation

Approximate **us-east-1 on-demand** costs at the time of writing (verify current pricing):

| Resource | Specification | Approx. cost |
|---|---|---|
| Vertica EC2 | `m6i.2xlarge` (8 vCPU, 32 GiB) | ~$0.38/hour |
| Observability EC2 | `t3.large` (2 vCPU, 8 GiB) | ~$0.08/hour |
| Vertica EBS | 100 GiB root + 200 GiB gp3 data | ~$24/month |
| Observability EBS | 50 GiB root + 100 GiB gp3 data | ~$12/month |
| Elastic IPs | 2 public IPv4 addresses | small hourly charge |
| S3 | artifacts + demo data | negligible |

Stop the instances when not demoing; EBS and S3 storage continue to bill. `terraform destroy` removes the EBS volumes and bucket created by the stack.

## 2. AWS architecture

### Network

| Resource | Value |
|---|---|
| VPC | `10.42.0.0/16` |
| Public subnet | `10.42.10.0/24`, first available AZ |
| Internet gateway | attached to VPC |
| Route table | `0.0.0.0/0` → IGW |
| NAT gateway | none (cost control) |
| DNS | enabled |

Both instances are in a public subnet so they can download packages and container images. They are protected by security groups; nothing except the administrator CIDR can reach SSH or Grafana.

### Security groups

**Vertica security group**

| Direction | Port | Source | Purpose |
|---|---|---|---|
| Ingress | 22/tcp | `admin_cidr` | SSH/bootstrap |
| Egress | all | `0.0.0.0/0` | package and image downloads |

The receiver and Vertica database communicate over localhost, so no database port needs to be exposed. If you want to run `vsql` from your laptop, add a temporary `5433/tcp` rule scoped to `admin_cidr`, then remove it.

**Observability security group**

| Direction | Port | Source | Purpose |
|---|---|---|---|
| Ingress | 22/tcp | `admin_cidr` | SSH/bootstrap |
| Ingress | 3000/tcp | `admin_cidr` | Grafana |
| Ingress | 9090/tcp | `admin_cidr` | Prometheus UI/API |
| Ingress | 3100/tcp | `admin_cidr` | Loki API |
| Ingress | 4317/tcp | Vertica security group | OTLP/gRPC from receiver |
| Ingress | 4318/tcp | Vertica security group | OTLP/HTTP from receiver |
| Egress | all | `0.0.0.0/0` | image pulls and AWS APIs |

The receiver is configured for OTLP/HTTP, so 4318 is the active path; 4317 is available if you switch to gRPC.

### Instances and storage

| Instance | Type | Root EBS | Extra EBS | Role |
|---|---|---|---|---|
| `vertica` | `m6i.2xlarge` | 100 GiB gp3, 6000 IOPS, 250 MB/s | 200 GiB gp3, mounted `/data` | Vertica + receiver |
| `observability` | `t3.large` | 50 GiB gp3 | 100 GiB gp3, mounted `/data` | Collector + Prometheus + Loki + Grafana |

The extra volumes are formatted XFS and mounted at `/data` by the bootstrap scripts. Docker's data root on the observability node is moved to `/data/docker`, so container images and volumes live on the EBS data volume.

### S3

Terraform creates a private, encrypted, versioned bucket with:

- `install/vertica_26.3.0-3_amd64.deb` — your Vertica package
- `install/vertica_license.xml` — your Vertica trial/enterprise license
- `artifacts/vertica-otel-demo.tar.gz` — this repository at a commit
- optional demo backup/archive prefixes

The bucket blocks all public access. The instance role can read/write only this bucket and read the generated SSM parameters.

### IAM and SSM

The instances use one IAM role with:

- `AmazonSSMManagedInstanceCore` for Session Manager
- S3 read/write on the demo bucket
- `ssm:GetParameter` for the generated dbadmin and Grafana passwords
- `kms:Decrypt` for the default SSM key

Terraform generates two passwords and stores them as **SSM SecureString** parameters:

```text
/vertica-otel-demo/dbadmin-password
/vertica-otel-demo/grafana-admin-password
```

They are never placed in EC2 user data, Terraform outputs, or git. The receiver writes its copy to `/etc/vertica-otel/db-password` and `/etc/vertica-otel/metrics-password` with mode `0600`.

## 3. Deploy the AWS infrastructure

### 3.1 Prepare Terraform

```bash
cd /path/to/vertica-otel-receiver/deploy/aws/terraform
cp terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars`:

```hcl
aws_region = "us-east-1"
admin_cidr = "203.0.113.10/32" # your public IP
key_name   = "my-ec2-key"

# optional
# vertica_instance_type       = "m6i.2xlarge"
# observability_instance_type = "t3.large"
# vertica_data_volume_size    = 200
# observability_data_volume_size = 100
```

Find your public IP with:

```bash
curl -s https://checkip.amazonaws.com
```

Initialize and review:

```bash
terraform init
terraform fmt -check
terraform validate
terraform plan -out demo.tfplan
terraform apply demo.tfplan
```

The stack creates **2 EC2 instances**, **2 EBS data volumes**, **2 Elastic IPs**, a VPC, security groups, IAM role/profile, SSM parameters, and an S3 bucket.

### 3.2 Save the outputs

```bash
terraform output
```

Important values:

```bash
terraform output -raw s3_bucket
terraform output -raw vertica_public_ip
terraform output -raw observability_public_ip
terraform output -raw vertica_private_ip
terraform output -raw observability_private_ip
terraform output -raw grafana_url
terraform output -raw db_password_parameter
terraform output -raw grafana_password_parameter
```

### 3.3 Upload the Vertica package and project tarball

From the repository root:

```bash
export BUCKET="$(terraform -chdir=deploy/aws/terraform output -raw s3_bucket)"

# Your Vertica 26.3.0-3 .deb
aws s3 cp /path/to/vertica_26.3.0-3_amd64.deb \
  "s3://$BUCKET/install/vertica_26.3.0-3_amd64.deb"
aws s3 cp /path/to/vertica_license.xml \
  "s3://$BUCKET/install/vertica_license.xml"

# Package the current committed repository and upload it
S3_BUCKET="$BUCKET" ./deploy/aws/scripts/package-demo.sh
```

`package-demo.sh` uses `git archive`, so commit any changes you want included first. Verify:

```bash
aws s3 ls "s3://$BUCKET/install/"
aws s3 ls "s3://$BUCKET/artifacts/"
```

## 4. Bootstrap the Vertica node

SSH to the Vertica instance:

```bash
VERTICA_IP="$(terraform -chdir=deploy/aws/terraform output -raw vertica_public_ip)"
OBS_PRIVATE_IP="$(terraform -chdir=deploy/aws/terraform output -raw observability_private_ip)"
BUCKET="$(terraform -chdir=deploy/aws/terraform output -raw s3_bucket)"
DB_PARAM="$(terraform -chdir=deploy/aws/terraform output -raw db_password_parameter)"

ssh -i ~/.ssh/my-ec2-key.pem "ubuntu@$VERTICA_IP"
```

On the instance, set the values from the Terraform outputs, download/unpack the
project, and run the bootstrap script:

```bash
S3_BUCKET="<s3_bucket from terraform output>"
OBS_PRIVATE_IP="<observability_private_ip from terraform output>"
DB_PASSWORD_PARAM="<db_password_parameter from terraform output>"

aws s3 cp "s3://$S3_BUCKET/artifacts/vertica-otel-demo.tar.gz" /tmp/
tar -xzf /tmp/vertica-otel-demo.tar.gz -C /tmp

sudo S3_BUCKET="$S3_BUCKET" \
  OBS_PRIVATE_IP="$OBS_PRIVATE_IP" \
  DB_NAME=demo \
  DB_PASSWORD_PARAM="$DB_PASSWORD_PARAM" \
  AWS_REGION=us-east-1 \
  bash /tmp/vertica-otel-demo/deploy/aws/scripts/bootstrap-vertica.sh
```

The script:

1. Installs AWS CLI, Python, XFS tools, and SSH prerequisites.
2. Finds the extra EBS disk, formats it XFS, mounts it at `/data`, and adds an `/etc/fstab` entry.
3. Creates `dbadmin`, sets up local SSH keys, and installs the Vertica `.deb`.
4. Runs `install_vertica` for `localhost` with a generated dbadmin password.
5. Creates the `demo` database with data/catalog under `/data/vertica`.
6. Creates `demo.sales` and loads 20,000 sample rows.
7. Installs the receiver in `/opt/vertica-otel` with a virtual environment.
8. Writes receiver config and password files, installs the systemd unit with `SupplementaryGroups=verticadba`, and starts the service.
9. Waits for `/readyz`.

### Manual fallback for the Vertica install

If `install_vertica` rejects a flag on your package version, use the vendor command from the installation guide. The demo's expected sequence is:

```bash
sudo dpkg -i /tmp/vertica.deb
sudo /opt/vertica/sbin/install_vertica \
  -s localhost --deb /tmp/vertica.deb \
  -u dbadmin -g dbadmin -d /home/dbadmin \
  -p "$DB_PASSWORD" -Y

# To install an enterprise license instead of CE/trial:
# sudo /opt/vertica/sbin/install_vertica ... -p "$DB_PASSWORD" \
#   -Y -L /tmp/vertica_license.xml

sudo -u dbadmin /opt/vertica/bin/admintools -t create_db \
  --data_path=/data/vertica/data \
  --catalog_path=/data/vertica/catalog \
  --database=demo --password="$DB_PASSWORD" --hosts=localhost
```

Check the installer log if it exits early:

```bash
sudo tail -100 /opt/vertica/log/install.log
```

### Verify the receiver

```bash
curl -s http://127.0.0.1:8088/readyz | jq
curl -s http://127.0.0.1:8088/metrics | head
sudo systemctl status vertica-otel --no-pager
sudo journalctl -u vertica-otel -n 50 --no-pager
```

The receiver config is `/etc/vertica-otel/config.yaml`. Its `/v1/metrics` password file is `/etc/vertica-otel/metrics-password`; the database password file is `/etc/vertica-otel/db-password`.

## 5. Bootstrap the observability node

SSH to the observability instance:

```bash
OBS_IP="$(terraform -chdir=deploy/aws/terraform output -raw observability_public_ip)"
GRAFANA_PARAM="$(terraform -chdir=deploy/aws/terraform output -raw grafana_password_parameter)"

ssh -i ~/.ssh/my-ec2-key.pem "ubuntu@$OBS_IP"
```

On the instance, set the values from the Terraform outputs:

```bash
S3_BUCKET="<s3_bucket from terraform output>"
GRAFANA_PASSWORD_PARAM="<grafana_password_parameter from terraform output>"

aws s3 cp "s3://$S3_BUCKET/artifacts/vertica-otel-demo.tar.gz" /tmp/
tar -xzf /tmp/vertica-otel-demo.tar.gz -C /tmp

sudo S3_BUCKET="$S3_BUCKET" \
  GRAFANA_PASSWORD_PARAM="$GRAFANA_PASSWORD_PARAM" \
  AWS_REGION=us-east-1 \
  bash /tmp/vertica-otel-demo/deploy/aws/scripts/bootstrap-observability.sh
```

The script:

1. Installs Docker, Docker Compose, AWS CLI, and XFS tools.
2. Formats/mounts the extra EBS volume at `/data`.
3. Moves Docker's data root to `/data/docker`.
4. Unpacks the repository under `/opt/vertica-otel-demo`.
5. Reads the generated Grafana password from SSM and writes a `0600` `.env`.
6. Starts the Compose stack and waits for Grafana.

### What runs

| Container | Image | Ports | Purpose |
|---|---|---|---|
| `otel-collector` | `otel/opentelemetry-collector-contrib:0.166.0` | 4317, 4318 | OTLP receiver |
| `prometheus` | `prom/prometheus:v2.55.1` | 9090 | Metric storage/query |
| `loki` | `grafana/loki:3.2.0` | 3100 | Log storage; native OTLP endpoint |
| `grafana` | `grafana/grafana:11.2.0` | 3000 | Dashboards |

The Collector pipeline is:

```text
metrics: OTLP → prometheus exporter :8889 → Prometheus scrape
logs:    OTLP → otlp_http/loki → Loki native OTLP endpoint
```

Inspect it with:

```bash
cd /opt/vertica-otel-demo/deploy/aws/observability
sudo docker compose ps
sudo docker compose logs -f otel-collector
curl -s http://127.0.0.1:8889/metrics | head
```

## 6. Open Grafana

Get the generated password:

```bash
aws ssm get-parameter \
  --name "$(terraform -chdir=deploy/aws/terraform output -raw grafana_password_parameter)" \
  --with-decryption \
  --query Parameter.Value \
  --output text
```

Open:

```bash
terraform -chdir=deploy/aws/terraform output -raw grafana_url
```

Login:

- username: `admin`
- password: the SSM value above

Grafana is provisioned with three dashboards:

- **Vertica OpenTelemetry Overview** — nodes up, query rate, query duration, resource-pool memory, host memory, errors, ROS.
- **Vertica OpenTelemetry Logs** — Loki log volume and a searchable log panel for `{service_name="vertica"}`.
- **OTel Pipeline — Receiver to Collector** — Collector OTLP accepted/sent metric and log rates, Collector uptime, and the `otel_scope_name`/`instance` provenance on Vertica metrics.

The Prometheus and Loki data sources are provisioned automatically.

### Prove the data came through OTel

The new **OTel Pipeline — Receiver to Collector** dashboard is the visual proof:

- `otelcol_receiver_accepted_metric_points` and
  `otelcol_receiver_accepted_log_records` increase only when the Collector's
  OTLP receiver accepts traffic on `4318`/`4317`.
- `otelcol_exporter_sent_metric_points` and
  `otelcol_exporter_sent_log_records` show the Collector forwarding to the
  Prometheus and Loki exporters.
- The provenance table shows Vertica metrics arriving with
  `otel_scope_name="vertica-otel-receiver"`, `otel_scope_version="0.1.0"`, and
  `instance="otel-collector:8889"`.

The same evidence is available directly:

```promql
count by (job, instance, otel_scope_name, otel_scope_version)
  ({__name__=~"vertica_.*"})
```

```bash
# Receiver self-metrics (health port 8088 is local to the Vertica node)
ssh -i ~/.ssh/my-ec2-key.pem "ubuntu@$VERTICA_IP" \
  'curl -s localhost:8088/metrics | grep vertica_otel'

# Collector debug output and internal metrics
ssh -i ~/.ssh/my-ec2-key.pem "ubuntu@$OBS_IP" \
  'cd /opt/vertica-otel-demo/deploy/aws/observability && sudo docker compose logs --tail=50 otel-collector'
ssh -i ~/.ssh/my-ec2-key.pem "ubuntu@$OBS_IP" \
  'curl -s localhost:8888/metrics | grep otelcol_receiver_accepted'
```

Vertica log streams in Loki also carry `telemetry_sdk_name="vertica-otel-receiver"`,
`scope_name="vertica-otel-receiver"`, and `telemetry_sdk_language="python"`.

## 7. Demo script walkthrough

### 7.1 Run the smoke test

From your administrator workstation, with the repository checked out:

```bash
export VERTICA_HOST="$(terraform -chdir=deploy/aws/terraform output -raw vertica_public_ip)"
export OBS_HOST="$(terraform -chdir=deploy/aws/terraform output -raw observability_public_ip)"
export SSH_KEY="$HOME/.ssh/my-ec2-key.pem"
export AWS_REGION=us-east-1

./deploy/aws/scripts/demo-smoke.sh
```

The script:

1. Calls the receiver `/readyz` over SSH.
2. Runs 10 rounds of `demo.sales` queries.
3. Queries Prometheus for `vertica_*` series.
4. Queries Loki for `{service_name="vertica"}`.
5. Prints the Grafana/Prometheus/Loki URLs.

### 7.2 Generate query telemetry

The bootstrap created `demo.sales` with 20,000 rows. Run some queries:

```bash
ssh -i "$SSH_KEY" "ubuntu@$VERTICA_HOST" \
  "sudo -u dbadmin /opt/vertica/bin/vsql -d demo -c \"
     SELECT count(*) FROM demo.sales;
     SELECT region, round(sum(amount),2) AS revenue
       FROM demo.sales GROUP BY region ORDER BY revenue DESC;
  \""
```

For a long-running event, an intentionally expensive query (optional):

```sql
SELECT count(*)
FROM demo.sales a
CROSS JOIN demo.sales b
WHERE a.amount > 400 AND b.amount > 400;
```

The receiver emits `vertica.query.long_running` events when duration exceeds
`collectors.queries.long_running_threshold` (5s in the AWS config). Search for
them in Loki:

```bash
curl -sG "http://$OBS_HOST:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service_name="vertica"} | event_name="vertica.query.long_running"' \
  | jq '.data.result | length'
```

### 7.3 Inspect the raw `/v1/metrics` endpoint

On the Vertica instance:

```bash
sudo -u dbadmin bash -c '
  curl -sk -u "dbadmin:$(cat /etc/vertica-otel/metrics-password)" \
    https://localhost:8443/v1/metrics | head -20
'
```

You should see Prometheus exposition output such as
`vertica_up_nodes_count`, `vertica_query_requests_attempted_total`, and
`vertica_resource_pool_running_query_count`.

### 7.4 Query Prometheus

From the administrator workstation:

```bash
# List Vertica metric names known to Prometheus
curl -s "http://$OBS_HOST:9090/api/v1/label/__name__/values" \
  | jq -r '.data[]' | grep '^vertica_' | head -30

# Current query counter
curl -sG "http://$OBS_HOST:9090/api/v1/query" \
  --data-urlencode 'query=sum(vertica_query_count_total)' | jq .
```

Metric names depend on the Collector's Prometheus exporter sanitization. Use the
label values endpoint as the source of truth.

### 7.5 Query Loki

```bash
START="$(date -u -d '2 hours ago' +%s)000000000"
END="$(date -u +%s)000000000"

curl -sG "http://$OBS_HOST:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service_name="vertica"}' \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode 'limit=20' | jq '.data.result[0].values[][1]' | head
```

In Grafana Explore, use:

```logql
{service_name="vertica"}
```

and filter by structured metadata such as `severity_text` or `event_name` once you know the stream labels.

### 7.6 Show collector debugging

On the observability instance:

```bash
cd /opt/vertica-otel-demo/deploy/aws/observability
sudo docker compose logs --tail=100 otel-collector
```

The `debug` exporter prints the decoded metrics/logs, proving the Collector is
receiving valid OTLP. The `prometheus` exporter and `otlp_http/loki` exporter show
the handoff to upstream consumers. Loki 3.x ingests OTLP logs natively at
`/otlp/v1/logs`; `service.name` becomes the `service_name` Loki label.

### 7.7 S3 artifacts

```bash
aws s3 ls "s3://$BUCKET/install/"
aws s3 ls "s3://$BUCKET/artifacts/"
```

The demo bucket is private, encrypted, and versioned. It is used for the Vertica
package and project tarball, not as a telemetry store by default.

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| `terraform apply` cannot find key pair | Key pair must be in the same region; check `aws ec2 describe-key-pairs --region ...` |
| SSH timeout | `admin_cidr` must match your current public IP; security group rules; instance has public IP |
| SSM Session Manager unavailable | Ubuntu image may still be installing `amazon-ssm-agent`; use SSH and check `/var/log/cloud-init-output.log` |
| `install_vertica` fails | Check `/opt/vertica/log/install.log`; package architecture/version; disk space; SSH loopback; license/EULA flags |
| `create_db` fails | `/data` must be mounted and owned by `dbadmin`; catalog/data paths must be writable; check `admintools` output |
| Receiver cannot connect to Vertica | Check `/etc/vertica-otel/db-password`, `vsql -h localhost`, and `systemctl status vertica-otel` |
| `/v1/metrics` returns 401 | The password file must contain the dbadmin password; the endpoint may require dbadmin (not an arbitrary monitoring user) |
| Logs show permission denied | The service account must have `verticadba` as a supplementary group; check `systemctl show vertica-otel -p SupplementaryGroups` and file ACLs |
| No metrics in Prometheus | Check `curl http://observability:8889/metrics`; check Prometheus target `otel-collector:8889`; check collector logs |
| No logs in Loki | Check `docker compose logs loki otel-collector`; query `{service_name="vertica"}`; verify receiver log collection in `/readyz` |
| Grafana 502 | Wait for Prometheus/Loki; check `docker compose ps`; check Grafana logs |
| Public IP changed after stop/start | Elastic IPs are attached by Terraform; refresh outputs. If you removed EIPs, update SSH/Grafana commands |

## 9. Teardown

From the Terraform directory:

```bash
terraform destroy
```

This removes the instances, EBS volumes, Elastic IPs, security groups, VPC, IAM
role/profile, SSM parameters, and the S3 bucket (the bucket is created with
`force_destroy = true`). Confirm there are no objects you want to keep first.

## 10. Security notes

- `admin_cidr` is required; do not use `0.0.0.0/0`.
- Grafana is HTTP in this demo. The security group limits it to your IP, but for
  anything beyond a lab, put Grafana behind an ALB with ACM TLS, a VPN, or an SSH
  tunnel. Do not expose it broadly.
- OTLP traffic between the two instances is plaintext inside the VPC. Use TLS or
  a private collector endpoint if the network is not trusted.
- The generated dbadmin password is stored in SSM SecureString and in
  `/etc/vertica-otel/*-password` files with mode `0600`.
- The receiver runs as `vertica-otel` with `SupplementaryGroups=verticadba`; it
  has read access to the log files, not write access.
- Query text is disabled by default. Logs can contain SQL and operational data;
  restrict Grafana/Loki access accordingly.
- EBS volumes are encrypted; S3 public access is blocked; IMDSv2 is required.
- Rotate the generated passwords and remove the stack when the demo is over.

## 11. Alternative topologies

### Single-instance demo

Run the observability Compose stack on the Vertica node and point the receiver at
`http://127.0.0.1:4318`. This uses one EC2 instance and is cheaper, but mixes
database and observability load. The two-instance topology in this guide is
closer to a real deployment.

### Vertica Marketplace AMI

If your account has a Vertica Marketplace AMI subscription, launch that AMI
instead of the Ubuntu package install:

1. Set the Terraform AMI variable or replace the instance `ami` with the
   Marketplace AMI ID.
2. Skip the `.deb`/`install_vertica` portion of `bootstrap-vertica.sh`.
3. Keep the EBS data volume, receiver install, and systemd setup.

Marketplace AMIs vary by region and version, so they are intentionally not
hard-coded here.

### Small Vertica cluster

With a 6-instance quota, you could run three Vertica nodes plus one observability
node (4 instances). The current Terraform stack is single-node. A cluster demo
would need:

- additional instances in the same subnet/AZ (or a placement group),
- shared `dbadmin` SSH keys,
- `install_vertica --hosts node1,node2,node3`,
- a multi-node `create_db`,
- one receiver per node for local log access, or a log-forwarding sidecar.

That is outside this MVP guide.

## 12. File map

```text
deploy/aws/
  terraform/
    versions.tf
    variables.tf
    main.tf
    outputs.tf
    terraform.tfvars.example
  scripts/
    cloud-init-common.sh
    bootstrap-vertica.sh
    bootstrap-observability.sh
    package-demo.sh
    demo-smoke.sh
  config/
    vertica-otel-aws.yaml
  observability/
    docker-compose.yaml
    otel-collector-config.yaml
    loki-config.yaml
    prometheus.yml
    grafana/provisioning/...
```

The receiver itself is documented in [configuration.md](configuration.md),
[metrics.md](metrics.md), [logs.md](logs.md), and
[semantic-conventions.md](semantic-conventions.md).
