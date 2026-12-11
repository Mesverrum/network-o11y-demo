#!/usr/bin/env bash
# Fetch the Fleet collector token from SSM Parameter Store into a root-only env file.
# The token is never in the repo, never on the command line, and never logged.
set -euo pipefail

PARAM="${FM_TOKEN_PARAM:-/network-o11y-demo/ktrans-sidecar/fm-token}"
REGION="${AWS_REGION:-us-east-1}"
OUT=/etc/ktrans-sidecar/fm.env

install -d -m 0700 /etc/ktrans-sidecar
tmp="$(mktemp /etc/ktrans-sidecar/.fm.XXXXXX)"
trap 'rm -f "$tmp"' EXIT

token="$(aws --region "$REGION" ssm get-parameter --name "$PARAM" --with-decryption \
  --query Parameter.Value --output text)"
if [[ -z "$token" || "$token" == "None" ]]; then
  echo "fetch-fm-token: parameter $PARAM is empty" >&2
  exit 1
fi
printf 'FM_TOKEN=%s\n' "$token" > "$tmp"
chmod 0600 "$tmp"
mv -f "$tmp" "$OUT"
echo "fetch-fm-token: wrote $OUT (value not shown)"
