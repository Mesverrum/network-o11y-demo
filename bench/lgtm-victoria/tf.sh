#!/bin/bash
# Apply or destroy the isolated stack-bench VPC. Does not touch the network lab.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
export AWS_PROFILE="${AWS_PROFILE:-mvr}"
export AWS_REGION="${AWS_REGION:-us-east-1}"
TF="$ROOT/local/scripts/aws-lab-terraform.sh"
DIR="$ROOT/terraform/stack-bench"
ACTION="${1:-apply}"
bash "$TF" "$DIR" init -input=false
if [ "$ACTION" = "validate" ]; then
  bash "$TF" "$DIR" validate
  exit 0
fi
if [ "$ACTION" = "destroy" ]; then
  bash "$TF" "$DIR" apply -auto-approve -input=false -var=lab_enabled=false
else
  bash "$TF" "$DIR" apply -auto-approve -input=false -var=lab_enabled=true
fi
bash "$TF" "$DIR" output -json
