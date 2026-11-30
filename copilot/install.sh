#!/usr/bin/env bash
# Install GitHub Copilot CLI (https://github.com/github/copilot-cli) on Ubuntu 22.04.
# Copilot CLI requires Node.js >= 22, while Ubuntu 22.04 ships Node.js 12,
# so Node.js is installed from NodeSource when missing or too old.
set -euo pipefail

NODE_MAJOR="${NODE_MAJOR:-22}"

SUDO=()
if [[ $EUID -ne 0 ]]; then
    SUDO=(sudo -E)
fi

current_node_major() {
    if command -v node &>/dev/null; then
        node -v | sed -E 's/^v([0-9]+).*/\1/'
    else
        echo 0
    fi
}

if (( $(current_node_major) < NODE_MAJOR )); then
    echo "Installing Node.js ${NODE_MAJOR}.x from NodeSource ..."
    "${SUDO[@]}" apt-get update
    "${SUDO[@]}" apt-get install -y ca-certificates curl gnupg
    curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | "${SUDO[@]}" bash -
    "${SUDO[@]}" apt-get install -y nodejs
else
    echo "Node.js $(node -v) already satisfies >= ${NODE_MAJOR}, skipping."
fi

echo "Installing GitHub Copilot CLI ..."
"${SUDO[@]}" npm install -g @github/copilot

echo "Done. Copilot CLI version: $(copilot --version)"
echo "Run 'copilot' and use '/login' to authenticate."
