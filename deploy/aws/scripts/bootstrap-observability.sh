#!/bin/bash
# Bootstrap the observability node (Collector + Prometheus + Loki + Grafana).
#
# Run as root on the observability instance after uploading the project tarball:
#
#   sudo S3_BUCKET=... GRAFANA_PASSWORD_PARAM=/vertica-otel-demo/grafana-admin-password \
#     bash bootstrap-observability.sh
set -euo pipefail

: "${S3_BUCKET:?S3_BUCKET is required}"
: "${PROJECT_TARBALL_KEY:=artifacts/vertica-otel-demo.tar.gz}"
: "${GRAFANA_PASSWORD_PARAM:=/vertica-otel-demo/grafana-admin-password}"
: "${AWS_REGION:=us-east-1}"
export AWS_DEFAULT_REGION="$AWS_REGION"

log() { echo "==> $*"; }

log "installing Docker, Compose, and utilities"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y jq curl ca-certificates unzip xfsprogs docker.io

if ! command -v aws >/dev/null 2>&1 || ! aws --version 2>&1 | grep -q 'aws-cli/2'; then
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  rm -rf /tmp/aws
  unzip -q /tmp/awscliv2.zip -d /tmp
  /tmp/aws/install --update
fi

if ! docker compose version >/dev/null 2>&1; then
  apt-get install -y docker-compose-v2 || apt-get install -y docker-compose
fi
systemctl enable --now docker
if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  echo "Docker Compose is not available" >&2
  exit 1
fi

log "preparing the data volume"
DATA_DEVICE=""
for candidate in /dev/nvme1n1 /dev/xvdf /dev/sdf; do
  if [ -b "$candidate" ]; then
    DATA_DEVICE="$candidate"
    break
  fi
done
if [ -z "$DATA_DEVICE" ]; then
  echo "could not find the extra EBS data disk" >&2
  lsblk >&2
  exit 1
fi
for _ in $(seq 1 30); do
  [ -b "$DATA_DEVICE" ] && break
  sleep 2
done
if ! blkid "$DATA_DEVICE" >/dev/null 2>&1; then
  mkfs.xfs -f "$DATA_DEVICE"
fi
mkdir -p /data
if ! mountpoint -q /data; then
  mount "$DATA_DEVICE" /data
fi
DATA_UUID="$(blkid -s UUID -o value "$DATA_DEVICE")"
if ! grep -q "$DATA_UUID" /etc/fstab; then
  echo "UUID=$DATA_UUID /data xfs defaults,nofail 0 2" >>/etc/fstab
fi

log "moving Docker storage onto the data volume"
systemctl stop docker || true
mkdir -p /data/docker
if [ ! -f /etc/docker/daemon.json ]; then
  cat >/etc/docker/daemon.json <<'JSON'
{
  "data-root": "/data/docker",
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "50m",
    "max-file": "5"
  }
}
JSON
fi
systemctl start docker

log "downloading demo project"
rm -rf /opt/vertica-otel-demo
mkdir -p /opt/vertica-otel-demo
aws s3 cp "s3://$S3_BUCKET/$PROJECT_TARBALL_KEY" /tmp/vertica-otel-demo.tar.gz
tar -xzf /tmp/vertica-otel-demo.tar.gz -C /opt/vertica-otel-demo --strip-components=1
cd /opt/vertica-otel-demo/deploy/aws/observability

log "reading generated Grafana password from SSM"
GRAFANA_ADMIN_PASSWORD="$(aws ssm get-parameter \
  --name "$GRAFANA_PASSWORD_PARAM" \
  --with-decryption \
  --query 'Parameter.Value' \
  --output text)"
if [ -z "$GRAFANA_ADMIN_PASSWORD" ]; then
  echo "empty Grafana password from $GRAFANA_PASSWORD_PARAM" >&2
  exit 1
fi
umask 077
cat >.env <<EOF
AWS_REGION=$AWS_REGION
S3_BUCKET=$S3_BUCKET
GRAFANA_ADMIN_PASSWORD=$GRAFANA_ADMIN_PASSWORD
EOF

log "starting the observability stack"
"${COMPOSE[@]}" up -d

log "waiting for Grafana"
GRAFANA_READY=0
for _ in $(seq 1 36); do
  if curl -fsS --max-time 5 http://127.0.0.1:3000/api/health >/dev/null 2>&1; then
    echo "Grafana is ready"
    GRAFANA_READY=1
    break
  fi
  sleep 5
done
if [ "$GRAFANA_READY" -ne 1 ]; then
  echo "Grafana did not become ready" >&2
  "${COMPOSE[@]}" ps >&2 || true
  exit 1
fi

log "container status"
"${COMPOSE[@]}" ps
log "Collector scrape target check"
COLLECTOR_UP=0
for _ in $(seq 1 12); do
  COLLECTOR_UP="$(curl -fsS --max-time 5 --get http://127.0.0.1:9090/api/v1/query \
    --data-urlencode 'query=count(up{job="otel-collector"} == 1)' \
    | jq -r '.data.result[0].value[1] // "0"' || echo 0)"
  if [ "${COLLECTOR_UP:-0}" -gt 0 ] 2>/dev/null; then
    break
  fi
  sleep 5
done
log "otel-collector scrape targets up: $COLLECTOR_UP"
log "Grafana: http://<observability-public-ip>:3000 (admin / password from SSM)"
