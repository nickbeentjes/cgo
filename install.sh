#!/usr/bin/env bash
# Copy the cgo script into a directory on your PATH.
set -euo pipefail

INSTALL_DIR="${CGO_INSTALL_DIR:-$HOME/.local/bin}"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "  Installing cgo → $INSTALL_DIR/cgo"
mkdir -p "$INSTALL_DIR"
cp "$SOURCE_DIR/cgo" "$INSTALL_DIR/cgo"
chmod +x "$INSTALL_DIR/cgo"

case ":$PATH:" in
  *":$INSTALL_DIR:"*) ;;
  *)
    echo ""
    echo "  Note: $INSTALL_DIR is not on your PATH."
    echo "  Add this to your ~/.zshrc or ~/.bashrc:"
    echo ""
    echo "    export PATH=\"$INSTALL_DIR:\$PATH\""
    echo ""
    ;;
esac

echo "  Done. Run: cgo"
