#!/usr/bin/env bash
# Install OpenCode CLI (https://opencode.ai) on Ubuntu 22.04
# and configure it to use the Google Gemini API.
set -euo pipefail

# =============================================================================
# Configuration (edit here before running, or override via environment vars)
# =============================================================================
# Required: Google Gemini API key (get one at https://aistudio.google.com/apikey)
GEMINI_API_KEY="${GEMINI_API_KEY:-}"

# Optional: default Gemini model (format: google/<model-id>)
# Examples: google/gemini-3.8-flash, google/gemini-4-neon, google/gemini-pro-latest
OPENCODE_MODEL="${OPENCODE_MODEL:-google/gemini-3.8-flash}"

# Optional: custom Gemini API base URL (leave empty for the official endpoint)
GEMINI_BASE_URL="${GEMINI_BASE_URL:-}"
# =============================================================================

SUDO=()
if [[ $EUID -ne 0 ]]; then
    SUDO=(sudo -E)
fi

if ! command -v curl &>/dev/null || ! command -v tar &>/dev/null; then
    echo "Installing required packages (ca-certificates, curl, tar) ..."
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get update
    "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl tar
fi

echo "Installing OpenCode CLI ..."
curl -fsSL https://opencode.ai/v2/install | bash

export PATH="$HOME/.opencode/bin:$HOME/.local/bin:$PATH"

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
CONFIG_FILE="${CONFIG_DIR}/opencode.jsonc"
mkdir -p "${CONFIG_DIR}"

if [[ -f "${CONFIG_FILE}" ]]; then
    BACKUP_FILE="${CONFIG_FILE}.bak.$(date +%Y%m%d%H%M%S)"
    cp "${CONFIG_FILE}" "${BACKUP_FILE}"
    echo "Backed up existing config to ${BACKUP_FILE}"
fi

echo "Writing OpenCode config to ${CONFIG_FILE} ..."
if [[ -n "${GEMINI_BASE_URL}" ]]; then
    cat > "${CONFIG_FILE}" <<EOF
{
  "\$schema": "https://opencode.ai/config.json",
  "model": "${OPENCODE_MODEL}",
  "providers": {
    "google": {
      "settings": {
        "baseURL": "${GEMINI_BASE_URL}"
      }
    }
  }
}
EOF
else
    cat > "${CONFIG_FILE}" <<EOF
{
  "\$schema": "https://opencode.ai/config.json",
  "model": "${OPENCODE_MODEL}"
}
EOF
fi

if [[ -n "${GEMINI_API_KEY}" ]]; then
    echo "Configuring GEMINI_API_KEY for OpenCode background service ..."
    opencode service set env GEMINI_API_KEY "${GEMINI_API_KEY}"
else
    echo "WARNING: GEMINI_API_KEY is not set."
    echo "Set GEMINI_API_KEY at the top of this script and re-run, or run:"
    echo "  opencode service set env GEMINI_API_KEY \"YOUR_GEMINI_API_KEY\""
fi

echo "Done. OpenCode version: $(opencode --version)"
echo "Default model: ${OPENCODE_MODEL}"
echo "Reload your shell (e.g. 'source ~/.bashrc') and run 'opencode' to start."
