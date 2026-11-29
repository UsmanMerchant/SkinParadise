#!/usr/bin/env bash
# Restore a backup: sudo bash deploy/restore.sh FILE   (.tar.gz from the server or .zip from the admin page)
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }
file=$(realpath "${1:?Give the backup file}")
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
case "$file" in
  *.zip) python3 -I -m zipfile -e "$file" "$tmp" ;;
  *.tar.gz) tar -xzf "$file" -C "$tmp" --no-same-owner ;;
  *) echo "Expected a .zip or .tar.gz file."; exit 1 ;;
esac
[[ -f "$tmp/shop.db" ]] || { echo "This file has no shop.db inside."; exit 1; }
data=/var/lib/skinparadise
systemctl stop skinparadise
[[ -f "$data/shop.db" ]] && python3 /opt/skinparadise/deploy/backup.py   # safety copy first
rm -f "$data/shop.db" "$data/shop.db-wal" "$data/shop.db-shm"
cp "$tmp/shop.db" "$data/shop.db"
mkdir -p "$data/uploads"
[[ -d "$tmp/uploads" ]] && cp -r "$tmp/uploads/." "$data/uploads/"
chown -R skinparadise:skinparadise "$data"
systemctl start skinparadise
echo "Restored. If you used a .zip from the admin page, now run: sudo skinparadise set-password"
