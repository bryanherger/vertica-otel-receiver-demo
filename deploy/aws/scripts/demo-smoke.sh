#!/bin/bash
# Run from an administrator workstation after both demo bootstrap scripts finish.
#
# Required:
#   VERTICA_HOST, OBS_HOST, SSH_KEY
# Optional:
#   SSH_USER=ubuntu, DB_NAME=demo, AWS_REGION=us-east-1, DB_PASSWORD_PARAM
#
# This script:
#   1. checks receiver readiness
#   2. runs a small Vertica workload
#   3. verifies Vertica metrics reached Prometheus
#   4. verifies Vertica logs reached Loki
#   5. prints the Grafana URL
set -euo pipefail

: "${VERTICA_HOST:?set VERTICA_HOST to the Vertica EIP}"
: "${OBS_HOST:?set OBS_HOST to the observability EIP}"
: "${SSH_KEY:?set SSH_KEY to your EC2 private key path}"
: "${SSH_USER:=ubuntu}"
: "${DB_NAME:=demo}"
: "${AWS_REGION:=us-east-1}"
: "${DB_PASSWORD_PARAM:=/vertica-otel-demo/dbadmin-password}"

SSH=(ssh -o StrictHostKeyChecking=accept-new -i "$SSH_KEY" "$SSH_USER@$VERTICA_HOST")
DB_PASSWORD="$(aws ssm get-parameter --region "$AWS_REGION" --name "$DB_PASSWORD_PARAM" --with-decryption --query Parameter.Value --output text)"

echo "== receiver readiness =="
"${SSH[@]}" "curl -fsS http://127.0.0.1:8088/readyz" | jq .

echo "== running demo queries =="
for _ in $(seq 1 10); do
  "${SSH[@]}" "sudo -u dbadmin /opt/vertica/bin/vsql -d '$DB_NAME' -w '$DB_PASSWORD' -c \"SELECT count(*) AS sales_rows FROM demo.sales; SELECT region, round(sum(amount), 2) AS revenue FROM demo.sales GROUP BY region ORDER BY revenue DESC;\" >/dev/null"
done
echo "queries complete"

echo "== Vertica metric families in Prometheus =="
METRIC_COUNT=0
for _ in $(seq 1 12); do
  METRIC_COUNT="$(curl -fsS --get "http://$OBS_HOST:9090/api/v1/query" \
    --data-urlencode 'query=count({__name__=~"vertica_.*"})' | jq -r '.data.result[0].value[1] // "0"' || echo 0)"
  if [ "${METRIC_COUNT:-0}" -gt 0 ] 2>/dev/null; then
    break
  fi
  sleep 5
done
echo "vertica_* series in Prometheus: $METRIC_COUNT"

echo "== Vertica logs in Loki =="
START="$(date -u -d '2 hours ago' +%s)000000000"
END="$(date -u +%s)000000000"
LOG_COUNT=0
for _ in $(seq 1 12); do
  LOG_COUNT="$(curl -fsS --get "http://$OBS_HOST:3100/loki/api/v1/query_range" \
    --data-urlencode 'query={service_name="vertica"}' \
    --data-urlencode "start=$START" \
    --data-urlencode "end=$END" \
    --data-urlencode 'limit=5' | jq -r '.data.result | length' || echo 0)"
  if [ "${LOG_COUNT:-0}" -gt 0 ] 2>/dev/null; then
    break
  fi
  sleep 5
done
echo "Loki streams matching {service_name=\"vertica\"}: $LOG_COUNT"

echo
echo "Grafana:      http://$OBS_HOST:3000  (admin / generated password from SSM)"
echo "Prometheus:   http://$OBS_HOST:9090"
echo "Loki API:     http://$OBS_HOST:3100"
echo "Receiver:     ssh $SSH_USER@$VERTICA_HOST 'curl -s localhost:8088/readyz'"
