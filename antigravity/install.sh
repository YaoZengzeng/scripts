#!/usr/bin/env bash
# Install Google Antigravity CLI (https://antigravity.google/docs/getting-started)
# Default binary location: ~/.local/bin/agy
# Supports forwarding installer options, e.g.: ./install.sh --dir /custom/path
set -euo pipefail

INSTALL_URL="https://antigravity.google/cli/install.sh"

if ! command -v curl &>/dev/null; then
    echo "Error: curl is required to install Antigravity CLI." >&2
    exit 1
fi

echo "Installing Google Antigravity CLI ..."
curl -fsSL "$INSTALL_URL" | bash -s -- "$@"

BIN_DIR="$HOME/.local/bin"
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[i]}" in
        -d|--dir)
            if (( i + 1 < ${#args[@]} )); then
                BIN_DIR="${args[i+1]}"
            fi
            ;;
        -h|--help)
            exit 0
            ;;
    esac
done

AGY_BIN="${BIN_DIR}/agy"
if [[ -x "$AGY_BIN" ]]; then
    echo "Done. Antigravity CLI installed at: $AGY_BIN"
    if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
        echo "Add $BIN_DIR to your PATH (or restart your shell) to run 'agy'."
    fi
fi
