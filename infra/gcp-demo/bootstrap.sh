#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
root=/srv/fermplot
device=/dev/disk/by-id/google-fermplot-data
metadata() {
    curl -fsS -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$1"
}

id fermdeploy >/dev/null
test -b "$device"
mkdir -p "$root" /etc/systemd/system/docker.service.d
if [[ ${1:-} == --initialize-empty-disk ]]; then
    # An unreadable or damaged disk must never be treated as a fresh volume on boot.
    signatures=$(wipefs -n --noheadings --output TYPE "$device")
    [[ -z "$signatures" && -z "$(ls -A "$root")" ]]
    mkfs.ext4 -L fermplot-data "$device"
fi
[[ $(blkid -s LABEL -o value "$device") == fermplot-data ]]
uuid=$(blkid -s UUID -o value "$device")
if ! grep -q " /srv/fermplot " /etc/fstab; then
    echo "UUID=$uuid $root ext4 defaults,nofail 0 2" >>/etc/fstab
fi
systemctl daemon-reload
mountpoint -q "$root" || mount "$root"
[[ $(findmnt -n -o UUID --target "$root") == "$uuid" ]]
install -d -m 700 -o 70 -g 70 "$root/pgdata"
install -d -o 999 -g 999 "$root"/{backend-data,storage,storage/uploads}
install -d -o fermdeploy -g fermdeploy "$root"/{deploy,corpus}
if [[ ! -e /swapfile ]]; then
    (umask 077; fallocate -l 4G /swapfile)
    mkswap /swapfile
    echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi
# Full corpus scans can evict idle API and worker pages even with ample reclaimable cache.
echo 'vm.swappiness = 1' >/etc/sysctl.d/90-fermplot.conf
sysctl -p /etc/sysctl.d/90-fermplot.conf
swapon -a
apt-get update -q
apt-get install -yq nginx docker.io docker-compose-v2 nftables unzip jq rsync
usermod -aG docker fermdeploy
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
curl -fsSLo aws.zip https://awscli.amazonaws.com/awscli-exe-linux-x86_64-2.34.54.zip
echo 'de278754dec97e0f6e9b4e8167d4bd1a27004c3e56e9c2da10002597f76ca35a  aws.zip' | sha256sum -c -
unzip -q aws.zip
./aws/install --update

# Any container with metadata access could request the host's backup audience.
cat >/etc/fermplot.nft <<'NFT'
table inet fermplot
flush table inet fermplot
table inet fermplot {
    chain forward {
        type filter hook forward priority -10; policy accept;
        ip daddr 169.254.169.254 udp dport 53 accept
        ip daddr 169.254.169.254 tcp dport 53 accept
        ip daddr 169.254.169.254 drop
    }
}
NFT
cat >/etc/systemd/system/docker.service.d/fermplot.conf <<'UNIT'
[Unit]
RequiresMountsFor=/srv/fermplot
[Service]
ExecStartPre=/usr/bin/mountpoint -q /srv/fermplot
ExecStartPre=/usr/sbin/nft -f /etc/fermplot.nft
UNIT
nft -f /etc/fermplot.nft

cat >/usr/local/sbin/fermplot-identity <<'SCRIPT'
#!/usr/bin/env bash
set -euo pipefail
umask 077
base=http://metadata.google.internal/computeMetadata/v1/instance
get() { curl -fsS -H 'Metadata-Flavor: Google' "$base/$1"; }
token() { get "service-accounts/default/identity?audience=fermplot-gce-$1"; }
case $1 in
    mail)
        mountpoint -q /srv/fermplot
        for dir in /srv/fermplot/{,next/}backend-data; do
            [[ -d $dir ]] || continue
            file=$(mktemp "$dir/.identity.XXXXXX")
            token mail >"$file"
            chown 999:999 "$file"
            mv -fT "$file" "$dir/mail.jwt"
        done
        ;;
    backup)
        shift
        AWS_ROLE_ARN=$(get attributes/backup-role)
        FERMPLOT_BACKUP_PREFIX=$(get attributes/backup-prefix)
        [[ -n "$AWS_ROLE_ARN" && -n "$FERMPLOT_BACKUP_PREFIX" ]]
        file=$(mktemp /run/fermplot-backup.XXXXXX)
        trap 'rm -f "$file"' EXIT
        token backup >"$file"
        export FERMPLOT_BACKUP_PREFIX AWS_ROLE_ARN AWS_WEB_IDENTITY_TOKEN_FILE="$file" AWS_REGION=us-east-1
        export FERMPLOT_BACKUP_AWS=/usr/local/bin/aws
        /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh "$@"
        ;;
    *) exit 2 ;;
esac
SCRIPT
chmod 755 /usr/local/sbin/fermplot-identity
metadata check >/usr/local/sbin/fermplot-check
chmod 755 /usr/local/sbin/fermplot-check

job() {
    local name=$1 command=$2 schedule=$3
    cat >"/etc/systemd/system/fermplot-$name.service" <<UNIT
[Unit]
RequiresMountsFor=/srv/fermplot
After=network-online.target docker.service
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/fermplot-$command
UNIT
    cat >"/etc/systemd/system/fermplot-$name.timer" <<UNIT
[Timer]
OnCalendar=$schedule
Persistent=true
[Install]
WantedBy=timers.target
UNIT
}
job mail 'identity mail' '*-*-* *:00/2:00 UTC'
job check check '*-*-* *:05/15:00 UTC'
job backup 'identity backup' '*-*-* 09:41:00 UTC'
systemctl daemon-reload
systemctl enable --now docker
phase=$(metadata phase)
if [[ $phase != rehearsal ]]; then
    systemctl enable --now fermplot-mail.timer
    systemctl start fermplot-mail.service
fi

if ! dpkg-query -W google-cloud-ops-agent >/dev/null 2>&1; then
    curl -fsSLo ops.sh https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh
    echo 'd8c492ff1a37036694ae3cd57ac31d241209a0b31c42ec6c6c713b4a97bcfd35  ops.sh' | sha256sum -c -
    bash ops.sh --also-install
fi
cat >/etc/google-cloud-ops-agent/config.yaml <<'YAML'
metrics:
  receivers:
    hostmetrics:
      type: hostmetrics
      collection_interval: 300s
  processors:
    metrics_filter:
      type: exclude_metrics
      metrics_pattern:
        - agent.googleapis.com/processes/*
        - agent.googleapis.com/interface/*
        - agent.googleapis.com/disk/*
logging:
  receivers:
    fermplot_docker:
      type: files
      include_paths: [/var/lib/docker/containers/*/*-json.log]
      record_log_file_path: true
    fermplot_check:
      type: files
      include_paths: [/var/log/fermplot-check.log]
  processors:
    json:
      type: parse_json
  service:
    pipelines:
      default_pipeline:
        receivers: []
      demo:
        receivers: [fermplot_docker, fermplot_check]
        processors: [json]
YAML
systemctl restart google-cloud-ops-agent
install -d -m 700 /etc/ssl/cloudflare
if [[ $phase == rehearsal && ! -e /etc/ssl/cloudflare/fermplot.key ]]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj /CN=alpha.fermplot.com \
        -addext subjectAltName=DNS:alpha.fermplot.com \
        -keyout /etc/ssl/cloudflare/fermplot.key -out /etc/ssl/cloudflare/fermplot.pem
    cp /etc/ssl/cloudflare/fermplot.pem /etc/ssl/cloudflare/origin-ca.pem
fi
install -d /var/www/fermplot
metadata maintenance >/var/www/fermplot/maintenance.html
metadata vhost >/etc/nginx/sites-available/alpha.fermplot.com
ln -sfn /etc/nginx/sites-available/alpha.fermplot.com /etc/nginx/sites-enabled/alpha.fermplot.com
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx
