#!/usr/bin/env bash
# usage: ./setup.sh [LAN_IP]   writes .env and creates any missing certs
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || printf 'LAN_IP=%s\nINTERNAL_TOKEN=%s\nINVITE_CODE=\n' "${1:-192.168.1.253}" "$(openssl rand -hex 24)" > .env
bash certs/gen_certs.sh
echo "Ready. Now run: docker compose up -d --build"
