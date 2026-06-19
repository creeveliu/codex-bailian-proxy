#!/bin/bash
set -e

INSTALL_DIR="$HOME/.codex-bailian-proxy"

echo "📦 Installing codex-bailian-proxy..."

if [[ -d "$INSTALL_DIR" ]]; then
    echo "  Updating existing installation..."
    cd "$INSTALL_DIR"
    git pull --quiet
else
    echo "  Cloning repository..."
    git clone https://github.com/creeveliu/codex-bailian-proxy.git "$INSTALL_DIR" --quiet
    cd "$INSTALL_DIR"
fi

pip3 install -e . --quiet 2>/dev/null

echo ""
echo "✅ Installed!"
echo ""
echo "Usage:"
echo "  export OPENAI_API_KEY='your-bailian-key'"
echo "  codex-bailian start       # Start proxy + auto-configure Codex"
echo "  codex-bailian stop        # Stop proxy + restore original config"
echo "  codex-bailian status      # Check status"
echo "  codex-bailian uninstall   # Remove everything"
echo ""
