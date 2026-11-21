#!/usr/bin/env bash
# Daily backup of memory, config, logs, run traces and stored reports.
# Install on the VM:  crontab -e  ->  30 3 * * * /home/ubuntu/ai-secretary/scripts/backup.sh
# Tasks themselves live in the Google Sheet; tasks.db here is the local copy.
# The archive contains .env (every secret the assistant has), so it is readable by you only.
set -euo pipefail
umask 077
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${BACKUP_DIR:-$HOME/backups/ai-secretary}"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$DEST"
chmod 700 "$DEST"
stamp="$(date +%Y%m%d-%H%M)"
tar -C "$REPO" -czf "$DEST/secretary-$stamp.tar.gz" data .env
find "$DEST" -name 'secretary-*.tar.gz' -mtime "+$KEEP_DAYS" -delete
echo "backup: $DEST/secretary-$stamp.tar.gz"
