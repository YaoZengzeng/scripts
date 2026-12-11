#!/usr/bin/env bash
set -euo pipefail

HY2_PORT="${HY2_PORT:-443}"
HY2_PASSWORD="${HY2_PASSWORD:-TOKfyEthhjx26VTGODP5}"
HY2_SNI="${HY2_SNI:-www.bing.com}"

SUDO=()
if [[ $EUID -ne 0 ]]; then
    SUDO=(sudo)
fi

# Enable TCP BBR and tune UDP/TCP socket buffers for cross-border QUIC/Hysteria2 links
"${SUDO[@]}" modprobe tcp_bbr || true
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

# Install Hysteria2 if not already present
if ! command -v hysteria >/dev/null 2>&1; then
    "${SUDO[@]}" bash -c "bash <(curl -fsSL https://get.hy2.sh/)"
fi

# Generate self-signed ECDSA certificate for TLS masquerading
"${SUDO[@]}" mkdir -p /etc/hysteria
if [[ ! -f /etc/hysteria/server.crt || ! -f /etc/hysteria/server.key ]]; then
    "${SUDO[@]}" bash -c "openssl req -x509 -nodes -newkey ec:<(openssl ecparam -name prime256v1) -keyout /etc/hysteria/server.key -out /etc/hysteria/server.crt -subj \"/CN=${HY2_SNI}\" -days 36500"
fi

# Write Hysteria2 server config (fixed UDP:443, Brutal enabled when client sets up/down)
"${SUDO[@]}" tee /etc/hysteria/config.yaml >/dev/null <<EOF
listen: :${HY2_PORT}

tls:
  cert: /etc/hysteria/server.crt
  key: /etc/hysteria/server.key

auth:
  type: password
  password: ${HY2_PASSWORD}

masquerade:
  type: proxy
  proxy:
    url: https://${HY2_SNI}/
    rewriteHost: true

ignoreClientBandwidth: false
EOF

if id -u hysteria >/dev/null 2>&1; then
    "${SUDO[@]}" chown -R hysteria:hysteria /etc/hysteria
fi
"${SUDO[@]}" chmod 600 /etc/hysteria/config.yaml /etc/hysteria/server.key

"${SUDO[@]}" systemctl daemon-reload
"${SUDO[@]}" systemctl enable hysteria-server.service
"${SUDO[@]}" systemctl restart hysteria-server.service
"${SUDO[@]}" systemctl status --no-pager hysteria-server.service
"${SUDO[@]}" ss -ulnp | grep ":${HY2_PORT}" || true

echo ""
echo "Hysteria2 is ready on UDP:${HY2_PORT} (SNI: ${HY2_SNI})."
echo "Remember to allow UDP:${HY2_PORT} in your cloud firewall / security group."
