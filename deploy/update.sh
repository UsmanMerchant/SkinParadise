#!/usr/bin/env bash
# Update the live site after changing files in ~/skinparadise:
#   bash deploy/update.sh
# Copies the code to /opt/skinparadise, installs Python packages, restarts the site
# and checks it answers. Products, photos and settings in /var/lib/skinparadise are not touched.
# First-time setup uses deploy/install.sh instead.
set -euo pipefail
SRC=$(cd "$(dirname "$0")/.." && pwd)
APP=/opt/skinparadise
[[ -x $APP/.venv/bin/pip ]] || { echo "$APP is not set up yet. Run: sudo bash deploy/install.sh"; exit 1; }
[[ "$SRC" != "$APP" ]] || { echo "Run this from ~/skinparadise, not from $APP."; exit 1; }

echo "== Copying code from $SRC to $APP"
if command -v rsync >/dev/null; then
  # --delete removes files you deleted locally; only app/ and deploy/ are mirrored.
  sudo rsync -a --delete --exclude __pycache__ "$SRC/app/" "$APP/app/"
  sudo rsync -a --delete --exclude __pycache__ "$SRC/deploy/" "$APP/deploy/"
  sudo rsync -a "$SRC/wsgi.py" "$SRC/requirements.txt" "$APP/"
else
  echo "(rsync not found, copying with cp)"
  sudo rm -rf "$APP/app" "$APP/deploy"
  sudo cp -r "$SRC/app" "$SRC/deploy" "$SRC/wsgi.py" "$SRC/requirements.txt" "$APP/"
  sudo find "$APP/app" "$APP/deploy" -name __pycache__ -exec rm -rf {} +
fi
sudo chown -R root:root "$APP/app" "$APP/deploy" "$APP/wsgi.py" "$APP/requirements.txt"
sudo chmod -R a+rX,go-w "$APP/app" "$APP/deploy" "$APP/wsgi.py" "$APP/requirements.txt"

echo "== Python packages"
sudo "$APP/.venv/bin/pip" install -q --no-cache-dir -r "$APP/requirements.txt"

echo "== Service files"
if ! sudo cmp -s "$APP/deploy/skinparadise.service" /etc/systemd/system/skinparadise.service; then
  sudo cp "$APP/deploy/skinparadise.service" /etc/systemd/system/
  sudo systemctl daemon-reload
  echo "skinparadise.service updated"
fi

echo "== Restarting"
sudo systemctl restart skinparadise
for _ in $(seq 1 30); do
  if curl -fsS -o /dev/null http://127.0.0.1:8000/ 2>/dev/null 2>/dev/null; then
    echo "Updated. The site is running."
    exit 0
  fi
  sleep 1
done
echo "The site did not come back. See: sudo journalctl -u skinparadise -n 50"
exit 1
