#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
NAUTILUS_SCRIPTS_DIR="$HOME/.local/share/nautilus/scripts"

chmod +x "$PROJECT_DIR/pdf-drag-merge" "$PROJECT_DIR/app.py"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR" "$NAUTILUS_SCRIPTS_DIR"

ln -sf "$PROJECT_DIR/pdf-drag-merge" "$BIN_DIR/pdf-drag-merge"
cp "$PROJECT_DIR/data/pdf-drag-merge.svg" "$ICON_DIR/pdf-drag-merge.svg"

cat > "$APP_DIR/pdf-drag-merge.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PDF Stack
GenericName=PDF Merger
Comment=Drag one PDF over another to merge them
Exec=/usr/bin/python3 $PROJECT_DIR/pdf-drag-merge %F
Icon=pdf-drag-merge
Terminal=false
Categories=Office;Utility;
MimeType=application/pdf;
StartupNotify=true
StartupWMClass=io.github.pdfdragmerge.App
EOF

cat > "$NAUTILUS_SCRIPTS_DIR/Merge PDFs" <<EOF
#!/usr/bin/env bash
set -euo pipefail
mapfile -t selected < <(printf '%s\n' "\${NAUTILUS_SCRIPT_SELECTED_FILE_PATHS:-}" | sed '/^\$/d')
if [ "\${#selected[@]}" -lt 2 ]; then
  exec /usr/bin/python3 "$PROJECT_DIR/pdf-drag-merge" \${selected[@]+"\${selected[@]}"}
fi
exec /usr/bin/python3 "$PROJECT_DIR/pdf-drag-merge" --merge --sort --notify "\${selected[@]}"
EOF
chmod +x "$NAUTILUS_SCRIPTS_DIR/Merge PDFs"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Installed PDF Stack:"
echo "  CLI:             $BIN_DIR/pdf-drag-merge"
echo "  Desktop entry:   $APP_DIR/pdf-drag-merge.desktop"
echo "  Icon:            $ICON_DIR/pdf-drag-merge.svg"
echo "  Nautilus script: $NAUTILUS_SCRIPTS_DIR/Merge PDFs"
