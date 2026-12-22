#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="$HOME/.local/opt/nautilus-pdf-merge"
WRAPPER_PATH="$HOME/.local/bin/nautilus"
DBUS_SERVICE_PATH="$HOME/.local/share/dbus-1/services/org.gnome.Nautilus.service"
APPS_DIR="$HOME/.local/share/applications"
DESKTOP_DST="$APPS_DIR/org.gnome.Nautilus.desktop"

removed_any=false
for target in "$WRAPPER_PATH" "$DBUS_SERVICE_PATH" "$DESKTOP_DST" "$PREFIX"; do
  if [ -e "$target" ] || [ -L "$target" ]; then
    rm -rf "$target"
    echo "Removed: $target"
    removed_any=true
  fi
done

if command -v update-desktop-database >/dev/null 2>&1 && [ -d "$APPS_DIR" ]; then
  update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

nautilus -q || true

if [ "$removed_any" = true ]; then
  echo "Reverted to stock /usr/bin/nautilus."
else
  echo "No user-local patched Nautilus overrides were found (already using stock Nautilus)."
fi

echo "Tier-1 setup (pdf-drag-merge, PDF Stack, Nautilus right-click script, Desktop ding-pdf-merge@local) was left intact."
echo
echo "Optional build cleanup (if you no longer need the source/build directories):"
echo "  rm -rf \"$PROJECT_DIR/nautilus-src\" \"$PROJECT_DIR/nautilus-build\""
