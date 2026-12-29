#!/usr/bin/env bash
# usage: ./setup.sh [LAN_IP]   writes .env and creates any missing certs
set -euo pipefail
cd "$(dirname "$0")"

LAN_IP="${1:-$(hostname -I 2>/dev/null | awk '{print $1}' || ipconfig getifaddr en0 2>/dev/null || true)}"

if [ -z "$LAN_IP" ]; then
  echo "Error: Could not detect LAN IP. Usage: ./setup.sh <LAN_IP>" >&2
  exit 1
fi

if [ ! -f .env ]; then
  printf 'LAN_IP=%s\nINTERNAL_TOKEN=%s\nINVITE_CODE=\n' "$LAN_IP" "$(openssl rand -hex 24)" > .env
else
  sed -i.bak "s/^LAN_IP=.*/LAN_IP=$LAN_IP/" .env && rm -f .env.bak
fi

bash certs/gen_certs.sh
echo "Ready (LAN_IP=$LAN_IP). Now run: docker compose up -d --build"
