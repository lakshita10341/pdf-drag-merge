#!/usr/bin/env bash
set -euo pipefail

NEW_UUID="ding-pdf-merge@local"
OLD_UUID="ding@rastersoft.com"
USER_EXT="$HOME/.local/share/gnome-shell/extensions/$NEW_UUID"
LEGACY_EXT="$HOME/.local/share/gnome-shell/extensions/$OLD_UUID"

rm -rf "$USER_EXT" "$LEGACY_EXT"
echo "Removed user extension override(s)."

python3 - <<'PY'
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

enabled = [x for x in get_list("enabled-extensions") if x != NEW_UUID]
if OLD_UUID not in enabled:
    enabled.append(OLD_UUID)
set_list("enabled-extensions", enabled)

disabled = [x for x in get_list("disabled-extensions") if x != OLD_UUID]
set_list("disabled-extensions", disabled)
print("Restored GNOME Shell extension settings.")
PY

gnome-extensions enable "$OLD_UUID" >/dev/null 2>&1 || true
echo "Done. Log out and back in to return to the stock system Desktop Icons extension."
