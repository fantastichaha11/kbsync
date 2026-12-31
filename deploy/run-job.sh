#!/usr/bin/env bash
# The daily job on the VM: refresh the code, rebuild the image (cached), run once.
# Exit code = the job's exit code (0 ok, 1 if any article failed, 2 if API_KEY is missing).
set -uo pipefail

APP_DIR="${APP_DIR:-/opt/kbsync}"
ENV_FILE="${ENV_FILE:-/etc/kbsync.env}"

cd "$APP_DIR" || exit 1
echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) kbsync daily job ($(uname -m)) ==="

git pull --ff-only || echo "warning: git pull failed, using the code already on disk"

docker build -q -t kbsync --build-arg GIT_SHA="$(git rev-parse --short HEAD)" . \
  || { echo "image build failed"; exit 1; }

docker run --rm --env-file "$ENV_FILE" kbsync
status=$?
echo "=== job exit code: $status ==="
exit "$status"
