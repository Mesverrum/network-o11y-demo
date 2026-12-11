#!/bin/bash
set -euo pipefail
exec > /var/log/stack-bench-userdata.log 2>&1

dnf install -y docker python3 awscli amazon-ec2-utils docker-compose-plugin || dnf install -y docker python3 awscli amazon-ec2-utils
systemctl enable --now docker
usermod -aG docker ec2-user || true

install -d -m 0755 /etc/stack-bench /var/lib/stack-bench/a /var/lib/stack-bench/b /var/lib/stack-bench/c /opt/stack-bench
cat > /etc/stack-bench/env <<EOF
AWS_REGION=${region}
BENCH_BUCKET=${bucket}
BENCH_VOL_A=${vol_a}
BENCH_VOL_B=${vol_b}
BENCH_VOL_C=${vol_c}
EOF

# Terraform only turns $$ into a dollar when the next character is {.
# A shell $(...) written as $$(...) reaches the instance as $$(...) and is a syntax error.
mount_vol() {
  local vol_id="${"$"}1"
  local mnt="${"$"}2"
  local dev=""
  local i cand id
  mkdir -p "${"$"}mnt"
  for i in ${"$"}(seq 1 90); do
    for cand in /dev/nvme*n1; do
      [ -b "${"$"}cand" ] || continue
      id="${"$"}(ebsnvme-id "${"$"}cand" 2>/dev/null | awk -F': ' '/Volume ID/{print ${"$"}2; exit}')"
      if [ "${"$"}id" = "${"$"}vol_id" ]; then
        dev="${"$"}cand"
        break
      fi
    done
    [ -n "${"$"}dev" ] && break
    sleep 2
  done
  [ -n "${"$"}dev" ] || { echo "volume ${"$"}vol_id did not appear"; exit 1; }
  blkid "${"$"}dev" >/dev/null 2>&1 || mkfs.ext4 -F -L "${"$"}vol_id" "${"$"}dev"
  grep -q " ${"$"}mnt " /etc/fstab || echo "UUID=${"$"}(blkid -s UUID -o value "${"$"}dev") ${"$"}mnt ext4 noatime,nofail 0 2" >> /etc/fstab
  mountpoint -q "${"$"}mnt" || mount "${"$"}mnt" || mount "${"$"}dev" "${"$"}mnt"
  chmod 0777 "${"$"}mnt"
}

mount_vol "${vol_a}" /var/lib/stack-bench/a
mount_vol "${vol_b}" /var/lib/stack-bench/b
mount_vol "${vol_c}" /var/lib/stack-bench/c
echo "stack-bench host ready"
