#!/usr/bin/env bash
# Install OpenAI Codex CLI (https://github.com/openai/codex) on Ubuntu 22.04
# and configure it for the DeepSeek API.
# Codex CLI requires Node.js >= 22, while Ubuntu 22.04 ships Node.js 12,
# so Node.js is installed from NodeSource when missing or too old.
#
# Optional environment variables:
#   NODE_MAJOR            (default: 22)
#   DEEPSEEK_MODEL_CHOICE (default: 1; 1=deepseek-flash, 2=deepseek-v4-pro)
#   DEEPSEEK_API_KEY      (default: placeholder sk-YOUR_DEEPSEEK_API_KEY)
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

DEEPSEEK_MODEL_CHOICE="${DEEPSEEK_MODEL_CHOICE:-1}"
DEEPSEEK_API_KEY="${DEEPSEEK_API_KEY:-sk-YOUR_DEEPSEEK_API_KEY}"
CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"

echo "Configuring Codex for DeepSeek API ..."
if ! command -v curl &>/dev/null; then
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get update
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl
fi
mkdir -p "${CODEX_HOME_DIR}"
printf '%s\n' "${DEEPSEEK_MODEL_CHOICE}" \
    | DEEPSEEK_API_KEY="${DEEPSEEK_API_KEY}" \
      bash <(curl -fsSL https://cdn.deepseek.com/api-docs/codex-deepseek-setup-en.sh)

echo "Done. Codex CLI version: $(codex --version)"
if [[ "${DEEPSEEK_API_KEY}" == "sk-YOUR_DEEPSEEK_API_KEY" ]]; then
    echo "Set your DeepSeek API key in ${CODEX_HOME_DIR}/config.toml (experimental_bearer_token), then run 'codex'."
else
    echo "DeepSeek API key configured in ${CODEX_HOME_DIR}/config.toml. Run 'codex' to start."
fi
