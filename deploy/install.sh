#!/usr/bin/env bash
# Install or update Skinparadise on Ubuntu 22.04 or 24.04. Safe to run again.
#   sudo bash deploy/install.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }
command -v apt-get >/dev/null || { echo "This script needs Ubuntu."; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd)
APP=/opt/skinparadise
DATA=/var/lib/skinparadise
DOMAIN=skinparadise.in

echo "== Swap (helps a 1 GB server during installs and updates)"
if [[ -z "$(swapon --show --noheadings)" ]]; then
  [[ -f /swapfile ]] || fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-skinparadise.conf
  sysctl -q --system
fi

echo "== Packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq python3-venv curl gnupg debian-keyring debian-archive-keyring apt-transport-https
if [[ ! -f /etc/apt/sources.list.d/caddy-stable.list ]]; then
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
    -o /etc/apt/sources.list.d/caddy-stable.list
  chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q
fi
apt-get install -yq caddy

echo "== Website files"
id skinparadise >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /usr/sbin/nologin skinparadise
install -d -m 755 "$APP"
install -d -m 750 -o skinparadise -g skinparadise "$DATA"
if [[ "$SRC" != "$APP" ]]; then
  rm -rf "$APP/app" "$APP/deploy"
  cp -r "$SRC/app" "$SRC/deploy" "$SRC/wsgi.py" "$SRC/requirements.txt" "$APP/"
  find "$APP/app" "$APP/deploy" -name __pycache__ -exec rm -rf {} +
  chmod -R a+rX,go-w "$APP/app" "$APP/deploy" "$APP/wsgi.py" "$APP/requirements.txt"
fi
[[ -x "$APP/.venv/bin/python" ]] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --no-cache-dir -r "$APP/requirements.txt"
chmod -R a+rX "$APP/.venv"

if [[ ! -f /etc/skinparadise.env ]]; then
  (umask 077; cat > /etc/skinparadise.env <<ENV
SP_PRODUCTION=1
SP_DATA_DIR=$DATA
SP_SITE_URL=https://$DOMAIN
SP_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
ENV
  )
fi

cat > /usr/local/bin/skinparadise <<'CMD'
#!/usr/bin/env bash
# Run a site command, e.g. sudo skinparadise set-password
set -euo pipefail
set -a; . /etc/skinparadise.env; set +a
cd /opt/skinparadise
exec runuser -u skinparadise -- .venv/bin/flask --app wsgi "$@"
CMD
chmod 755 /usr/local/bin/skinparadise

echo "== Services"
cp "$APP"/deploy/skinparadise.service "$APP"/deploy/skinparadise-backup.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q skinparadise skinparadise-backup.timer
systemctl restart skinparadise
systemctl start skinparadise-backup.timer

if [[ -f /etc/caddy/Caddyfile ]] && ! grep -q "$DOMAIN" /etc/caddy/Caddyfile; then
  cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.before-skinparadise"
fi
if ! grep -q "$DOMAIN" /etc/caddy/Caddyfile 2>/dev/null; then
  cp "$APP/deploy/Caddyfile" /etc/caddy/Caddyfile
fi
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
systemctl enable -q caddy
systemctl reload-or-restart caddy

echo "== Firewall on this server (ports 80 and 443)"
if command -v iptables >/dev/null; then
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport $port -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport $port -j ACCEPT
  done
  if command -v netfilter-persistent >/dev/null; then netfilter-persistent save >/dev/null
  else echo "Note: netfilter-persistent not found; check that ports 80 and 443 stay open after a reboot."; fi
fi
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then ufw allow 80/tcp; ufw allow 443/tcp; fi

echo "== Check"
for _ in $(seq 1 30); do
  curl -fsS -o /dev/null http://127.0.0.1:8000/ && { ok=1; break; }
  sleep 1
done
[[ ${ok:-} ]] || { echo "The site did not start. See: sudo journalctl -u skinparadise -n 50"; exit 1; }
echo
echo "Installed. Next:"
echo "  1. sudo skinparadise set-password"
echo "  2. Open https://$DOMAIN/admin (after DNS and Oracle ports are set up; see README.md)"
