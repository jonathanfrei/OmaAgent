#!/usr/bin/env bash
# Install OmaAgent as a user service and publish it on the tailnet over
# HTTPS with Tailscale Serve (tailnet-only). Overrides: LOCAL_PORT, HTTPS_PORT.
set -euo pipefail
cd "$(dirname "$0")"

LOCAL_PORT="${LOCAL_PORT:-8795}"
HTTPS_PORT="${HTTPS_PORT:-8449}"

python3 tools/make_icons.py

mkdir -p ~/.config/systemd/user
cp omaagent.service ~/.config/systemd/user/omaagent.service
systemctl --user daemon-reload
systemctl --user enable --now omaagent.service

for _ in $(seq 1 20); do
  curl -fs http://127.0.0.1:"$LOCAL_PORT"/healthz >/dev/null 2>&1 && break
  sleep 0.5
done
curl -fs http://127.0.0.1:"$LOCAL_PORT"/healthz

tailscale serve --bg --https="$HTTPS_PORT" "http://127.0.0.1:$LOCAL_PORT"
echo
echo "OmaAgent is up. On the iPhone (Tailscale connected):"
tailscale serve status | grep -A1 ":$HTTPS_PORT " | head -2 || true
echo "Open the https URL above in Safari, then Share > Add to Home Screen."
