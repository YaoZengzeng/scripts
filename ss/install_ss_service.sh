#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SUDO=()
if [[ $EUID -ne 0 ]]; then
    SUDO=(sudo)
fi

# Enable TCP BBR and tune socket buffers for high-BDP cross-border links
"${SUDO[@]}" modprobe tcp_bbr
echo "tcp_bbr" | "${SUDO[@]}" tee /etc/modules-load.d/bbr.conf >/dev/null
"${SUDO[@]}" tee /etc/sysctl.d/99-bbr-proxy.conf >/dev/null <<'EOF'
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.rmem_default = 2097152
net.core.wmem_default = 2097152
net.core.rmem_max = 33554432
net.core.wmem_max = 33554432
net.ipv4.tcp_rmem = 4096 87380 33554432
net.ipv4.tcp_wmem = 4096 65536 33554432
net.ipv4.udp_rmem_min = 16384
net.ipv4.udp_wmem_min = 16384
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_mtu_probing = 1
EOF
"${SUDO[@]}" sysctl -p /etc/sysctl.d/99-bbr-proxy.conf

DEFAULT_IF="$(ip -o -4 route show to default | awk '{print $5; exit}')"
if [[ -n "${DEFAULT_IF}" ]] && command -v tc >/dev/null 2>&1; then
    "${SUDO[@]}" tc qdisc replace dev "${DEFAULT_IF}" root fq
fi

"${SUDO[@]}" chmod +x "${SCRIPT_DIR}/ssserver.sh"
"${SUDO[@]}" install -m 0755 \
    "${SCRIPT_DIR}/sslocal" \
    "${SCRIPT_DIR}/ssserver" \
    "${SCRIPT_DIR}/ssmanager" \
    "${SCRIPT_DIR}/ssservice" \
    "${SCRIPT_DIR}/ssurl" \
    /usr/local/bin/

"${SUDO[@]}" cp "${SCRIPT_DIR}/ss.service" /etc/systemd/system/ss.service

"${SUDO[@]}" systemctl daemon-reload
"${SUDO[@]}" systemctl enable ss.service
"${SUDO[@]}" systemctl restart ss.service
"${SUDO[@]}" systemctl status --no-pager ss.service
