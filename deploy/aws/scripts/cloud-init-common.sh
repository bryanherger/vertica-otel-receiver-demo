#!/bin/bash
# Minimal first-boot setup shared by both demo instances.
set -euxo pipefail

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y docker.io jq unzip xfsprogs curl ca-certificates

# Ubuntu 24.04 no longer ships the AWS CLI package.  Install AWS CLI v2 so the
# bootstrap scripts can read SSM parameters and download artifacts from S3.
if ! command -v aws >/dev/null 2>&1 || ! aws --version 2>&1 | grep -q 'aws-cli/2'; then
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  rm -rf /tmp/aws
  unzip -q /tmp/awscliv2.zip -d /tmp
  /tmp/aws/install --update
fi

systemctl enable --now docker

# Ubuntu 24.04 images may not include the SSM agent.  It is optional for the
# demo (SSH is the primary path), but useful for Session Manager.
if command -v snap >/dev/null 2>&1; then
  snap install amazon-ssm-agent --classic || true
  systemctl enable --now snap.amazon-ssm-agent.amazon-ssm-agent.service || true
fi

# Helpful prompt for the bootstrap scripts.
cat >/etc/motd <<'EOF'
Vertica OpenTelemetry AWS demo instance.
Run the bootstrap script from deploy/aws/scripts after uploading artifacts.
EOF
