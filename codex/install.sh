#!/usr/bin/env bash
# Install OpenAI Codex CLI (https://github.com/openai/codex) on Ubuntu 22.04.
# Codex CLI requires Node.js >= 22, while Ubuntu 22.04 ships Node.js 12,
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
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get update
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl gnupg
    curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | "${SUDO[@]}" bash -
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs
else
    echo "Node.js $(node -v) already satisfies >= ${NODE_MAJOR}, skipping."
fi

echo "Installing OpenAI Codex CLI ..."
"${SUDO[@]}" npm install -g @openai/codex

echo "Done. Codex CLI version: $(codex --version)"
echo "Run 'codex' to sign in or set OPENAI_API_KEY."
