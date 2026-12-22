#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYS_EXT="/usr/share/gnome-shell/extensions/ding@rastersoft.com"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions"
NEW_UUID="ding-pdf-merge@local"
OLD_UUID="ding@rastersoft.com"
USER_EXT="$EXT_DIR/$NEW_UUID"
LEGACY_EXT="$EXT_DIR/$OLD_UUID"
MERGER_BIN="$PROJECT_DIR/pdf-drag-merge"

if [ ! -d "$SYS_EXT" ]; then
  echo "Error: stock Desktop Icons NG extension not found at $SYS_EXT" >&2
  exit 1
fi

if [ ! -x "$MERGER_BIN" ]; then
  echo "Error: merger script not found or not executable at $MERGER_BIN" >&2
  echo "Run ./install.sh first." >&2
  exit 1
fi

mkdir -p "$EXT_DIR"
rm -rf "$USER_EXT" "$LEGACY_EXT"
cp -a "$SYS_EXT" "$USER_EXT"
chmod -R u+w "$USER_EXT"

/usr/bin/python3 - "$SYS_EXT/metadata.json" "$USER_EXT/metadata.json" <<'PY'
import json, sys
from pathlib import Path
sys_meta = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
sys_meta["name"] = "Desktop Icons NG (PDF Merge)"
sys_meta["description"] = "Desktop Icons NG (DING) with PDF drag-onto-PDF merging."
sys_meta["uuid"] = "ding-pdf-merge@local"
Path(sys.argv[2]).write_text(json.dumps(sys_meta, indent=4) + "\n", encoding="utf-8")
PY

/usr/bin/python3 - "$USER_EXT/app/fileItem.js" "$MERGER_BIN" <<'PY'
from pathlib import Path
import sys

file_item = Path(sys.argv[1])
merger_bin = sys.argv[2]
src = file_item.read_text(encoding="utf-8")

hook_anchor = (
    "                        if (this._hasToRouteDragToGrid()) {\n"
    "                            this._grid.receiveDrop(context, this._x1 + x, this._y1 + y, selection, info, true, forceCopy);\n"
    "                            return;\n"
    "                        }\n"
)
hook_patch = hook_anchor + (
    "                        if (this._tryMergeDroppedPdfs(fileList)) {\n"
    "                            Gtk.drag_finish(context, true, false, time);\n"
    "                            return;\n"
    "                        }\n"
)

if src.count(hook_anchor) != 1:
    raise SystemExit(f"Expected 1 drag-drop anchor in {file_item}, found {src.count(hook_anchor)}")
src = src.replace(hook_anchor, hook_patch, 1)

method_anchor = "    _hasToRouteDragToGrid() {"
if src.count(method_anchor) != 1:
    raise SystemExit(f"Expected 1 method anchor in {file_item}, found {src.count(method_anchor)}")

js_merger_bin = merger_bin.replace("\\", "\\\\").replace("'", "\\'")
helpers = f"""    _isPdfGioFile(gfile, knownContentType = null) {{
        const path = gfile.get_path();
        if (!path) {{
            return false;
        }}
        try {{
            if (gfile.query_file_type(Gio.FileQueryInfoFlags.NONE, null) !== Gio.FileType.REGULAR) {{
                return false;
            }}
            if (knownContentType === 'application/pdf' || path.toLowerCase().endsWith('.pdf')) {{
                return true;
            }}
            const info = gfile.query_info('standard::content-type', Gio.FileQueryInfoFlags.NONE, null);
            return info.get_content_type() === 'application/pdf';
        }} catch (e) {{
            return false;
        }}
    }}

    _tryMergeDroppedPdfs(fileList) {{
        if (this._isDirectory || this._isValidDesktopFile || this._fileExtra === Enums.FileType.USER_DIRECTORY_TRASH) {{
            return false;
        }}
        if (!this._isPdfGioFile(this._file, this._attributeContentType)) {{
            return false;
        }}
        const targetPath = this._file.get_path();
        if (!targetPath) {{
            return false;
        }}
        const targetUri = this._file.get_uri();
        const sourcePaths = [];
        const seen = new Set([targetPath]);

        for (const uri of fileList) {{
            if (uri === targetUri) {{
                continue;
            }}
            const gfile = Gio.File.new_for_uri(uri);
            if (!this._isPdfGioFile(gfile)) {{
                return false;
            }}
            const srcPath = gfile.get_path();
            if (!srcPath || seen.has(srcPath)) {{
                continue;
            }}
            seen.add(srcPath);
            sourcePaths.push(srcPath);
        }}

        if (sourcePaths.length === 0) {{
            return false;
        }}

        const argv = [
            '/usr/bin/python3',
            '{js_merger_bin}',
            '--merge',
            '--notify',
            targetPath,
            ...sourcePaths,
        ];
        console.log(`PDF drag-merge: merging ${{targetPath}} + ${{sourcePaths.join(', ')}}`);
        try {{
            const proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
            proc.wait_check_async(null, (p, res) => {{
                try {{
                    p.wait_check_finish(res);
                }} catch (err) {{
                    console.error(`PDF drag-merge failed: ${{err.message}}`);
                }}
            }});
            return true;
        }} catch (err) {{
            console.error(`Failed to launch PDF drag-merge: ${{err.message}}`);
            return false;
        }}
    }}

"""
src = src.replace(method_anchor, helpers + method_anchor, 1)
file_item.write_text(src, encoding="utf-8")
PY

if command -v gjs >/dev/null 2>&1; then
  gjs -c "
    const [ok, bytes] = imports.gi.GLib.file_get_contents(ARGV[0]);
    if (!ok) throw new Error('Failed to read ' + ARGV[0]);
    new Function(new TextDecoder('utf-8').decode(bytes));
  " "$USER_EXT/app/fileItem.js"
fi

/usr/bin/python3 - <<'PY'
import ast, subprocess

NEW_UUID = "ding-pdf-merge@local"
OLD_UUID = "ding@rastersoft.com"

def get_list(key):
    raw = subprocess.check_output(["gsettings", "get", "org.gnome.shell", key], text=True).strip()
    if raw.startswith("@as "):
        raw = raw[4:]
    return list(ast.literal_eval(raw))

def set_list(key, items):
    subprocess.check_call(["gsettings", "set", "org.gnome.shell", key, repr(items)])

enabled = [x for x in get_list("enabled-extensions") if x != OLD_UUID]
if NEW_UUID not in enabled:
    enabled.append(NEW_UUID)
set_list("enabled-extensions", enabled)

disabled = get_list("disabled-extensions")
if OLD_UUID not in disabled:
    disabled.append(OLD_UUID)
set_list("disabled-extensions", disabled)
PY

echo "Installed Desktop drag-to-merge extension at: $USER_EXT"
echo "Log Out and Log Back In (no reboot needed) so GNOME Shell loads $NEW_UUID."
echo "After login, verify with:"
echo "  gnome-extensions info $NEW_UUID"
echo "Revert anytime with:"
echo "  $PROJECT_DIR/uninstall-desktop-merge.sh"
