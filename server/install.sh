#!/usr/bin/env bash
# Streamlit Alpha Factory: install on a Linux cloud server (Ubuntu/Debian), run 24/7, open it from phone/laptop.
#
#   curl -fsSL https://raw.githubusercontent.com/Gareth229/alpha-factory-app/main/server/install.sh | bash
#
# What it does: installs Python, downloads the app, runs it as a service that restarts itself (and after
# updates/reboots), installs Tailscale, and publishes the app on your private Tailscale HTTPS address.
# The app listens on 127.0.0.1 only; nothing is opened to the public internet.
set -euo pipefail

REPO="${AF_REPO:-Gareth229/alpha-factory-app}"
APP="${AF_DIR:-$HOME/alpha-factory}"
PORT=8501
say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

say "1/6 Installing Python and tools"
sudo apt-get update -y -q
sudo apt-get install -y -q python3 python3-venv python3-pip unzip curl ca-certificates

say "2/6 Downloading the app into $APP"
if [ ! -f "$APP/app.py" ]; then
  tmp="$(mktemp -d)"
  curl -fsSL "https://codeload.github.com/$REPO/zip/refs/heads/main" -o "$tmp/app.zip"
  unzip -q "$tmp/app.zip" -d "$tmp"
  mkdir -p "$APP"
  cp -a "$tmp"/*-main/. "$APP"/
  rm -rf "$tmp"
else
  echo "Already installed; keeping it (the app updates itself)."
fi
cd "$APP"

say "3/6 Installing Python packages (a few minutes the first time)"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt && touch .venv/installed.ok

say "4/6 Running it as a service (starts on boot, restarts after updates)"
sudo tee /etc/systemd/system/alpha-factory.service >/dev/null <<UNIT
[Unit]
Description=Streamlit Alpha Factory
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$APP
Environment=ALPHA_FACTORY_SERVER=1
Environment=STREAMLIT_SERVER_HEADLESS=true
ExecStartPre=/bin/sh -c '[ -f .venv/installed.ok ] || (.venv/bin/pip install -q -r requirements.txt && touch .venv/installed.ok)'
ExecStart=$APP/.venv/bin/streamlit run app.py --server.address 127.0.0.1 --server.port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now alpha-factory

say "5/6 Choose the PIN your phone and laptop will ask for"
if [ -t 0 ] || [ -e /dev/tty ]; then
  ALPHA_FACTORY_SERVER=1 .venv/bin/python -m factory.phone --set-pin < /dev/tty
else
  echo "No terminal: set the PIN later with  cd $APP && ALPHA_FACTORY_SERVER=1 .venv/bin/python -m factory.phone --set-pin"
fi
sudo systemctl restart alpha-factory

say "6/6 Private HTTPS address with Tailscale"
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
sudo tailscale up --ssh=false || true
sudo tailscale set --operator="$USER" || true
if ! tailscale serve --bg "$PORT"; then
  echo "Tailscale asked you to enable HTTPS for your network: open the link above, press Enable, then run:"
  echo "    tailscale serve --bg $PORT"
fi
HOST="$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' || true)"

say "Done"
echo "Open on your phone or laptop (signed in to the same Tailscale account):"
echo "    https://$HOST"
echo "Then sign in to BRAIN inside the app. Useful commands:"
echo "    sudo systemctl status alpha-factory      # is it running?"
echo "    journalctl -u alpha-factory -f           # live log"
