#!/usr/bin/env bash
# One-time setup of an Ubuntu VM (x86 or ARM64) to run the daily job from cron.
#   sudo bash deploy/setup-vm.sh https://github.com/OWNER/REPO.git
set -euo pipefail

REPO_URL="${1:?usage: sudo bash setup-vm.sh https://github.com/OWNER/REPO.git}"
APP_DIR=/opt/kbsync
ENV_FILE=/etc/kbsync.env

apt-get update -y
apt-get install -y docker.io git cron util-linux
systemctl enable --now docker cron

# A 1 GB VM can run out of memory while building the image; swap makes that safe.
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

[ -d "$APP_DIR/.git" ] || git clone "$REPO_URL" "$APP_DIR"

if [ ! -f "$ENV_FILE" ]; then
  # docker --env-file takes KEY=value lines as they are: no quotes, no spaces around "=".
  cat > "$ENV_FILE" <<'ENV'
API_KEY=
PUBLISH_REPO=OWNER/REPO
PUBLISH_TOKEN=
PUBLISH_BRANCH=job-logs
ENV
fi
chmod 600 "$ENV_FILE"

# Every day at 06:17 UTC. flock stops two runs from overlapping.
cat > /etc/cron.d/kbsync <<CRON
17 6 * * * root flock -n /var/lock/kbsync.lock bash $APP_DIR/deploy/run-job.sh >> /var/log/kbsync.log 2>&1
CRON
chmod 644 /etc/cron.d/kbsync

echo
echo "Done. Now fill in $ENV_FILE (sudo nano $ENV_FILE), then test with:"
echo "  sudo bash $APP_DIR/deploy/run-job.sh"
