#!/bin/bash
# Package the committed repository for upload to the demo S3 bucket.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
OUT="${OUT:-/tmp/vertica-otel-demo.tar.gz}"

cd "$ROOT"
git archive --format=tar.gz --prefix=vertica-otel-demo/ -o "$OUT" HEAD
echo "created $OUT"
if [ -n "${S3_BUCKET:-}" ]; then
  aws s3 cp "$OUT" "s3://${S3_BUCKET}/artifacts/vertica-otel-demo.tar.gz"
  echo "uploaded to s3://${S3_BUCKET}/artifacts/vertica-otel-demo.tar.gz"
else
  echo "S3_BUCKET is not set; upload it manually:"
  echo "  aws s3 cp $OUT s3://<bucket>/artifacts/vertica-otel-demo.tar.gz"
fi
