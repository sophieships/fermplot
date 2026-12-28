#!/usr/bin/env bash
# One-time host prep for the alpha box (docs/ops/deploy-production.md#slot-rebuilds-and-first-deploy)
# on a fresh Ubuntu 22.04 arm64 instance. Run as the ubuntu user; safe to re-run.
#
#   ssh fermplot-alpha 'bash -s' < infra/alpha/bootstrap-host.sh <data-volume-id>
set -euo pipefail

volume_id="${1:?usage: bootstrap-host.sh vol-xxxxxxxx}"
device="/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${volume_id/-/}"
mount_point=/srv/fermplot

# With nofail, a boot without the volume leaves an empty /srv/fermplot on the root disk
# where Postgres would initialise a new cluster. Installed before the device wait so a
# host whose volume never attached is guarded too.
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=%s\n' "$mount_point" \
  | sudo tee /etc/systemd/system/docker.service.d/require-data-volume.conf >/dev/null
sudo systemctl daemon-reload

for _ in $(seq 30); do [ -e "$device" ] && break; sleep 2; done
[ -e "$device" ] || { echo "data volume $volume_id is not attached" >&2; exit 1; }

# Format only a volume with no filesystem signature.
if [ -z "$(sudo blkid -o value -s TYPE "$device" || true)" ]; then
  sudo mkfs.ext4 -L fermplot-data "$device"
fi
uuid="$(sudo blkid -o value -s UUID "$device")"
sudo mkdir -p "$mount_point"
# nofail: without it a detached data volume stops the box booting far enough for ssh.
grep -q "$uuid" /etc/fstab || echo "UUID=$uuid $mount_point ext4 defaults,nofail 0 2" | sudo tee -a /etc/fstab >/dev/null
mountpoint -q "$mount_point" || sudo mount "$mount_point"

sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq ca-certificates curl jq nginx awscli rsync
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu

# 4 GiB of swap: the instance has 4 GiB of memory, and the corpus load and two
# concurrent response attempts peak together.
if [ ! -e /swapfile ]; then
  sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
sudo swapon -a

# Ownership: docs/ops/deploy-production.md#slot-rebuilds-and-first-deploy.
sudo mkdir -p "$mount_point"/{pgdata,storage/uploads,backend-data,deploy,corpus}
sudo chown 999:999 "$mount_point/storage" "$mount_point/storage/uploads" "$mount_point/backend-data"
sudo chown 70:70 "$mount_point/pgdata"
sudo chmod 700 "$mount_point/pgdata"
sudo chown ubuntu:ubuntu "$mount_point/corpus" "$mount_point/deploy"

docker --version
docker compose version
df -h "$mount_point"
ls -ln "$mount_point"
