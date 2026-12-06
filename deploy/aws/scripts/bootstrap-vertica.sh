#!/bin/bash
# Bootstrap the Vertica + receiver demo node.
#
# Run as root on the Vertica instance after uploading artifacts to S3:
#
#   sudo S3_BUCKET=... OBS_PRIVATE_IP=10.42.10.5 DB_NAME=demo \
#     DB_PASSWORD_PARAM=/vertica-otel-demo/dbadmin-password \
#     bash bootstrap-vertica.sh
#
# Expected S3 objects (defaults match terraform variables):
#   install/vertica_26.3.0-3_amd64.deb
#   artifacts/vertica-otel-demo.tar.gz
#   install/vertica_license.xml          (required, VERTICA_LICENSE_KEY)
set -euo pipefail

: "${S3_BUCKET:?S3_BUCKET is required}"
: "${OBS_PRIVATE_IP:?OBS_PRIVATE_IP is required}"
: "${DB_NAME:=demo}"
: "${DB_PASSWORD_PARAM:=/vertica-otel-demo/dbadmin-password}"
: "${AWS_REGION:=us-east-1}"
: "${VERTICA_DEB_KEY:=install/vertica_26.3.0-3_amd64.deb}"
: "${VERTICA_LICENSE_KEY:=}"
: "${PROJECT_TARBALL_KEY:=artifacts/vertica-otel-demo.tar.gz}"
export AWS_DEFAULT_REGION="$AWS_REGION"

log() { echo "==> $*"; }

if [ -z "$VERTICA_LICENSE_KEY" ]; then
  echo "VERTICA_LICENSE_KEY is required: Vertica 26.3 no longer supports the Community Edition license." >&2
  exit 1
fi

log "installing base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y jq curl ca-certificates unzip xfsprogs python3-venv python3-pip

if ! command -v aws >/dev/null 2>&1 || ! aws --version 2>&1 | grep -q 'aws-cli/2'; then
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  rm -rf /tmp/aws
  unzip -q /tmp/awscliv2.zip -d /tmp
  /tmp/aws/install --update
fi

log "reading the generated dbadmin password from SSM"
DB_PASSWORD="$(aws ssm get-parameter \
  --name "$DB_PASSWORD_PARAM" \
  --with-decryption \
  --query 'Parameter.Value' \
  --output text)"
if [ -z "$DB_PASSWORD" ]; then
  echo "empty DB password from $DB_PASSWORD_PARAM" >&2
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

log "configuring Vertica host prerequisites"
# Vertica's installer requires at least 2 GB of swap and a readahead of at
# least 2048 sectors on the data/root disks.  A default Ubuntu EC2 instance
# has neither, so configure both before install_vertica runs.
if ! swapon --show=NAME --noheadings | grep -q .; then
  if [ ! -f /swapfile ]; then
    fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
    chmod 600 /swapfile
    mkswap /swapfile
  fi
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi
sysctl -w vm.swappiness=1
echo 'vm.swappiness=1' >/etc/sysctl.d/99-vertica.conf
for device in "$DATA_DEVICE" /dev/nvme0n1 /dev/xvda; do
  [ -b "$device" ] && blockdev --setra 2048 "$device" || true
done
cat >/etc/udev/rules.d/60-vertica-readahead.rules <<'EOF'
ACTION=="add|change", KERNEL=="nvme[0-9]n[0-9]", ATTR{queue/read_ahead_kb}="2048"
ACTION=="add|change", KERNEL=="xvd[a-z]", ATTR{queue/read_ahead_kb}="2048"
EOF
udevadm control --reload-rules || true

if ! getent group verticadba >/dev/null 2>&1; then
  groupadd --system verticadba
fi

log "creating dbadmin and enabling local SSH"
if ! id dbadmin >/dev/null 2>&1; then
  groupadd -f dbadmin
  useradd -m -g dbadmin -s /bin/bash dbadmin
fi
install -d -m 700 -o dbadmin -g dbadmin /home/dbadmin/.ssh
if [ ! -f /home/dbadmin/.ssh/id_rsa ]; then
  sudo -u dbadmin ssh-keygen -q -t rsa -b 4096 -N '' -f /home/dbadmin/.ssh/id_rsa
fi
cat /home/dbadmin/.ssh/id_rsa.pub >>/home/dbadmin/.ssh/authorized_keys
chown -R dbadmin:dbadmin /home/dbadmin/.ssh
chmod 600 /home/dbadmin/.ssh/authorized_keys

log "downloading Vertica package and demo project"
aws s3 cp "s3://$S3_BUCKET/$VERTICA_DEB_KEY" /tmp/vertica.deb
aws s3 cp "s3://$S3_BUCKET/$PROJECT_TARBALL_KEY" /tmp/vertica-otel-demo.tar.gz
chmod 644 /tmp/vertica.deb /tmp/vertica-otel-demo.tar.gz

log "downloading Vertica license"
aws s3 cp "s3://$S3_BUCKET/$VERTICA_LICENSE_KEY" /tmp/vertica_license.xml
chmod 644 /tmp/vertica_license.xml

log "installing Vertica"
if ! dpkg -s vertica >/dev/null 2>&1; then
  dpkg -i /tmp/vertica.deb || apt-get -f install -y
fi
# The short options are the ones shown in the Vertica 26.3 installation guide.
/opt/vertica/sbin/install_vertica \
  -s localhost \
  --deb /tmp/vertica.deb \
  -u dbadmin \
  -g dbadmin \
  -d /home/dbadmin \
  -p "$DB_PASSWORD" \
  -Y -L /tmp/vertica_license.xml

log "creating the demo database"
install -d -o dbadmin -g dbadmin /data/vertica /data/vertica/data /data/vertica/catalog
if sudo -u dbadmin /opt/vertica/bin/admintools -t show_active_db 2>/dev/null | grep -qx "$DB_NAME"; then
  log "database $DB_NAME already exists; skipping create_db"
else
  sudo -u dbadmin /opt/vertica/bin/admintools -t create_db \
    --data_path=/data/vertica/data \
    --catalog_path=/data/vertica/catalog \
    --database="$DB_NAME" \
    --password="$DB_PASSWORD" \
    --hosts=localhost
fi

log "seeding demo data"
rm -f /tmp/sales.csv
python3 - <<'PY' >/tmp/sales.csv
import random
from datetime import datetime, timedelta
random.seed(7)
print("id,region,amount,sold_at")
base = datetime(2026, 1, 1)
regions = ["east", "west", "central", "south"]
for i in range(1, 20001):
    print(f"{i},{random.choice(regions)},{random.randint(10, 5000) / 10:.2f},{base + timedelta(minutes=i)}")
PY
chown dbadmin:dbadmin /tmp/sales.csv
sudo -u dbadmin /opt/vertica/bin/vsql -d "$DB_NAME" -w "$DB_PASSWORD" <<SQL
CREATE SCHEMA IF NOT EXISTS demo;
CREATE TABLE IF NOT EXISTS demo.sales (
  id INT,
  region VARCHAR(16),
  amount NUMERIC(10,2),
  sold_at TIMESTAMP
);
TRUNCATE TABLE demo.sales;
COPY demo.sales FROM '/tmp/sales.csv' DELIMITER ',' SKIP 1;
SQL

DB_NODE="$(sudo -u dbadmin /opt/vertica/bin/vsql -d "$DB_NAME" -w "$DB_PASSWORD" -tAc "SELECT node_name FROM v_catalog.nodes LIMIT 1")"
CATALOG_PATH="$(sudo -u dbadmin /opt/vertica/bin/vsql -d "$DB_NAME" -w "$DB_PASSWORD" -tAc "SELECT catalog_path FROM v_catalog.nodes LIMIT 1")"
NODE_LOG_DIR="$(dirname "$CATALOG_PATH")"
DB_LOG_PATH="$(dirname "$NODE_LOG_DIR")/dbLog"
log "database node: $DB_NODE"
log "catalog/log directory: $NODE_LOG_DIR"

log "granting the receiver group read access to Vertica logs"
usermod -aG verticadba dbadmin
chgrp verticadba "$NODE_LOG_DIR" "$NODE_LOG_DIR/vertica.log" "$NODE_LOG_DIR/editor.log" "$DB_LOG_PATH" /opt/vertica/log/agent.log
chmod g+rx "$NODE_LOG_DIR"
chmod g+r "$NODE_LOG_DIR/vertica.log" "$NODE_LOG_DIR/editor.log" "$DB_LOG_PATH" /opt/vertica/log/agent.log
chmod g+s "$NODE_LOG_DIR"

log "installing the receiver"
rm -rf /opt/vertica-otel
mkdir -p /opt/vertica-otel
tar -xzf /tmp/vertica-otel-demo.tar.gz -C /opt/vertica-otel --strip-components=1
python3 -m venv /opt/vertica-otel/.venv
cd /opt/vertica-otel
/opt/vertica-otel/.venv/bin/pip install --no-cache-dir '.[grpc]'
cd - >/dev/null

log "configuring the receiver service"
if ! id vertica-otel >/dev/null 2>&1; then
  useradd --system --home /var/lib/vertica-otel --shell /usr/sbin/nologin vertica-otel
fi
usermod -aG verticadba vertica-otel
install -d -o vertica-otel -g vertica-otel /var/lib/vertica-otel /etc/vertica-otel
sed \
  -e "s#__OBS_IP__#$OBS_PRIVATE_IP#g" \
  -e "s#__DB_NAME__#$DB_NAME#g" \
  -e "s#__CATALOG_DIR__#$NODE_LOG_DIR#g" \
  -e "s#__DB_LOG_PATH__#$DB_LOG_PATH#g" \
  /opt/vertica-otel/deploy/aws/config/vertica-otel-aws.yaml \
  >/etc/vertica-otel/config.yaml
install -m 600 -o vertica-otel -g vertica-otel /dev/null /etc/vertica-otel/db-password
install -m 600 -o vertica-otel -g vertica-otel /dev/null /etc/vertica-otel/metrics-password
printf '%s' "$DB_PASSWORD" >/etc/vertica-otel/db-password
printf '%s' "$DB_PASSWORD" >/etc/vertica-otel/metrics-password
sed 's#/opt/vertica-otel/bin/vertica-otel#/opt/vertica-otel/.venv/bin/vertica-otel#' \
  /opt/vertica-otel/deploy/systemd/vertica-otel.service \
  >/etc/systemd/system/vertica-otel.service
systemctl daemon-reload
systemctl enable --now vertica-otel

log "waiting for receiver readiness"
for _ in $(seq 1 36); do
  if curl -fsS --max-time 5 http://127.0.0.1:8088/readyz >/tmp/readyz.json 2>/dev/null; then
    cat /tmp/readyz.json
    log "receiver is ready"
    exit 0
  fi
  sleep 5
done
systemctl status vertica-otel --no-pager || true
echo "receiver did not become ready" >&2
exit 1
