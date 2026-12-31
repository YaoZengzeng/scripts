#!/usr/bin/env bash
set -euo pipefail

HY2_PORT="${HY2_PORT:-443}"
HY2_HOP_START="${HY2_HOP_START:-20000}"
HY2_HOP_END="${HY2_HOP_END:-50000}"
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

# Configure persistent UDP port-hopping redirect (${HY2_HOP_START}-${HY2_HOP_END} -> ${HY2_PORT})
"${SUDO[@]}" tee /usr/local/sbin/hysteria-port-hop.sh >/dev/null <<EOF
#!/usr/bin/env bash
set -euo pipefail

ACTION="\${1:-start}"
HOP_RANGE="${HY2_HOP_START}:${HY2_HOP_END}"
TARGET_PORT="${HY2_PORT}"
IFACE="\$(ip -o -4 route show to default | awk '{print \$5; exit}')"

apply_rule() {
    local bin="\$1"
    command -v "\$bin" >/dev/null 2>&1 || return 0
    local iface_args=()
    [[ -n "\$IFACE" ]] && iface_args=(-i "\$IFACE")

    if [[ "\$ACTION" == "stop" ]]; then
        while "\$bin" -t nat -C PREROUTING "\${iface_args[@]}" -p udp --dport "\$HOP_RANGE" -j REDIRECT --to-ports "\$TARGET_PORT" 2>/dev/null; do
            "\$bin" -t nat -D PREROUTING "\${iface_args[@]}" -p udp --dport "\$HOP_RANGE" -j REDIRECT --to-ports "\$TARGET_PORT" || break
        done
    else
        if ! "\$bin" -t nat -C PREROUTING "\${iface_args[@]}" -p udp --dport "\$HOP_RANGE" -j REDIRECT --to-ports "\$TARGET_PORT" 2>/dev/null; then
            "\$bin" -t nat -A PREROUTING "\${iface_args[@]}" -p udp --dport "\$HOP_RANGE" -j REDIRECT --to-ports "\$TARGET_PORT"
        fi
    fi
}

apply_rule iptables
apply_rule ip6tables
EOF
"${SUDO[@]}" chmod 0755 /usr/local/sbin/hysteria-port-hop.sh

"${SUDO[@]}" tee /etc/systemd/system/hysteria-port-hop.service >/dev/null <<'EOF'
[Unit]
Description=Hysteria2 UDP Port Hopping NAT Redirect
After=network-online.target
Wants=network-online.target
Before=hysteria-server.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/hysteria-port-hop.sh start
ExecStop=/usr/local/sbin/hysteria-port-hop.sh stop

[Install]
WantedBy=multi-user.target
EOF

"${SUDO[@]}" mkdir -p /etc/systemd/system/hysteria-server.service.d
"${SUDO[@]}" tee /etc/systemd/system/hysteria-server.service.d/port-hop.conf >/dev/null <<'EOF'
[Unit]
Wants=hysteria-port-hop.service
After=hysteria-port-hop.service
EOF

"${SUDO[@]}" systemctl daemon-reload
"${SUDO[@]}" systemctl enable hysteria-port-hop.service hysteria-server.service
"${SUDO[@]}" systemctl restart hysteria-port-hop.service
"${SUDO[@]}" systemctl restart hysteria-server.service
"${SUDO[@]}" systemctl status --no-pager hysteria-server.service
"${SUDO[@]}" ss -ulnp | grep ":${HY2_PORT}" || true
"${SUDO[@]}" iptables -t nat -L PREROUTING -n -v | grep "REDIRECT" || true

echo ""
echo "Hysteria2 is ready on UDP:${HY2_PORT} with port hopping UDP:${HY2_HOP_START}-${HY2_HOP_END} -> ${HY2_PORT} (SNI: ${HY2_SNI})."
echo "Remember to allow UDP:${HY2_PORT} and UDP:${HY2_HOP_START}-${HY2_HOP_END} in your cloud firewall / security group."
