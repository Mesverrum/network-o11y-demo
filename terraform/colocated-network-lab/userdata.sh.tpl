#!/bin/bash
# Colocated network lab bootstrap — ContainerLab fabric + k3s ktranslate-golden + Fleet sidecar.
set -euxo pipefail
exec > >(tee /var/log/network-o11y-bootstrap.log) 2>&1

REPO_URL='${repo_url}'
REPO_BRANCH='${repo_branch}'

REPO_ROOT=/opt/network-o11y-demo
LAB_ROOT=/opt/network-o11y-demo/local

install -d -m 0755 /opt
# SSM is how we reach this host. Standard AL2023 ships the agent; make sure of it on any image.
if ! systemctl list-unit-files amazon-ssm-agent.service >/dev/null 2>&1 || ! systemctl cat amazon-ssm-agent >/dev/null 2>&1; then
  dnf install -y amazon-ssm-agent || true
fi
systemctl enable --now amazon-ssm-agent || true
# Fresh AL2023 has no git — install before clone; full toolchain after clone.
if ! command -v git >/dev/null 2>&1; then
  dnf install -y git
fi
if [[ ! -d "$${REPO_ROOT}/.git" ]]; then
  git clone --depth 1 -b "$REPO_BRANCH" "$REPO_URL" "$REPO_ROOT"
else
  git -C "$REPO_ROOT" fetch origin "$REPO_BRANCH" --depth 1
  git -C "$REPO_ROOT" checkout "$REPO_BRANCH"
  git -C "$REPO_ROOT" reset --hard "origin/$${REPO_BRANCH}"
fi
git -C "$REPO_ROOT" config core.autocrlf false
git -C "$REPO_ROOT" config core.fileMode false

bash "$${LAB_ROOT}/scripts/colocated-host-deps.sh"

export GC_OTLP_URL='${gc_otlp_url}'
export GC_OTLP_ACCOUNT='${gc_otlp_account}'
export GC_OTLP_KEY='${gc_otlp_key}'
export GC_OTLP_URL_2='${gc_otlp_url_2}'
export GC_OTLP_ACCOUNT_2='${gc_otlp_account_2}'
export GC_OTLP_KEY_2='${gc_otlp_key_2}'
export KTRANS_HOST='${ktrans_host}'
export LAB_TESTER_ID='${lab_tester_id}'
export KTRANSLATE_IMAGE='${ktranslate_image}'
export ALLOY_IMAGE='${alloy_image}'
export ECR_ALLOY_IMAGE='${ecr_alloy_image}'
export FLEET_BASE='${fleet_base}'
export FLEET_INSTANCE_ID='${fleet_instance_id}'
export FM_TOKEN_PARAM='${fm_token_param}'
export SIDECAR_COLLECTOR_ID='${sidecar_collector_id}'
export SIDECAR_COLLECTOR_NAME='${sidecar_collector_name}'
export SIDECAR_ATTRIBUTES='${sidecar_attributes}'
export SIDECAR_MANAGED='${sidecar_managed}'

bash "$${LAB_ROOT}/scripts/colocated-ec2-bootstrap.sh"
