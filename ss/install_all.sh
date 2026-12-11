#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> [1/2] Installing Shadowsocks service (TCP:3389 + BBR/fq) ..."
bash "${SCRIPT_DIR}/install_ss_service.sh"

echo ""
echo "==> [2/2] Installing Hysteria2 service (UDP:443 + Brutal) ..."
bash "${SCRIPT_DIR}/install_hysteria2.sh"
