#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PATCH_FILE="$PROJECT_DIR/nautilus-patch/0001-pdf-drag-merge.patch"
SRC_DIR="$PROJECT_DIR/nautilus-src"
BUILD_DIR="$PROJECT_DIR/nautilus-build"
PREFIX="$HOME/.local/opt/nautilus-pdf-merge"
LOCAL_BIN="$HOME/.local/bin"
WRAPPER_PATH="$LOCAL_BIN/nautilus"
DBUS_SERVICE_DIR="$HOME/.local/share/dbus-1/services"
DBUS_SERVICE_PATH="$DBUS_SERVICE_DIR/org.gnome.Nautilus.service"
APPS_DIR="$HOME/.local/share/applications"
DESKTOP_DST="$APPS_DIR/org.gnome.Nautilus.desktop"
DESKTOP_SRC="/usr/share/applications/org.gnome.Nautilus.desktop"
HELPER_PATH="$LOCAL_BIN/pdf-drag-merge"
NAUTILUS_TAG="50.2.2"
NAUTILUS_REPO="https://gitlab.gnome.org/GNOME/nautilus.git"

CHECK_ONLY=false
SOURCE_MODE="auto"

usage() {
  cat <<EOF
Usage: $(basename "$0") [--check] [--from-ubuntu-source | --from-gnome-tag]

Builds a user-local patched Nautilus $NAUTILUS_TAG (prefix: $PREFIX) with native
PDF-on-PDF drag-to-merge support. Does NOT modify /usr/bin/nautilus.

Options:
  --check                Check prerequisites and patch compatibility only.
  --from-ubuntu-source   Fetch source via 'apt-get source nautilus' (default when deb-src is enabled).
  --from-gnome-tag       Shallow-clone tag '$NAUTILUS_TAG' from GNOME GitLab.
  -h, --help             Show this help message.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --check)
      CHECK_ONLY=true
      shift
      ;;
    --from-ubuntu-source)
      SOURCE_MODE="ubuntu"
      shift
      ;;
    --from-gnome-tag)
      SOURCE_MODE="gnome"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

deb_src_enabled() {
  grep -RqsE '^[[:space:]]*deb-src[[:space:]]' /etc/apt/sources.list /etc/apt/sources.list.d/*.list 2>/dev/null && return 0
  grep -RqsE '^[[:space:]]*Types:.*deb-src' /etc/apt/sources.list.d/*.sources 2>/dev/null && return 0
  return 1
}

if [ ! -f "$PATCH_FILE" ]; then
  echo "Error: Patch file not found: $PATCH_FILE" >&2
  exit 1
fi

missing_tools=()
for tool in meson ninja pkg-config git patch gcc blueprint-compiler; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    missing_tools+=("$tool")
  fi
done

# Required core dependencies from Nautilus 50.2.2 meson.build
required_deps=(
  "gio-2.0 >= 2.84.0"
  "gio-unix-2.0 >= 2.84.0"
  "glib-2.0 >= 2.84.0"
  "glycin-2 >= 2"
  "glycin-gtk4-2 >= 2"
  "gmodule-no-export-2.0 >= 2.84.0"
  "gnome-autoar-0 >= 0.4.4"
  "gnome-desktop-4 >= 43"
  "gtk4 >= 4.20.0"
  "libadwaita-1 >= 1.8.alpha"
  "libportal >= 0.7"
  "libportal-gtk4 >= 0.5"
  "tinysparql-3.0 >= 3.8"
  "icu-uc >= 56"
  "icu-i18n >= 56"
  "cloudproviders >= 0.3.1"
  "gexiv2 >= 0.14.0"
  "gdk-pixbuf-2.0 >= 2.30.0"
  "gstreamer-tag-1.0"
  "gstreamer-pbutils-1.0"
)

missing_deps=()
if command -v pkg-config >/dev/null 2>&1; then
  for dep in "${required_deps[@]}"; do
    if ! pkg-config --exists "$dep" 2>/dev/null; then
      missing_deps+=("$dep")
    fi
  done
else
  missing_deps=("${required_deps[@]}")
fi

helper_ok=true
if [ ! -f "$HELPER_PATH" ] && ! command -v pdf-drag-merge >/dev/null 2>&1; then
  helper_ok=false
fi

has_error=false

if [ "$helper_ok" = false ]; then
  echo "Missing helper: $HELPER_PATH" >&2
  echo "  Run ./install.sh first to install pdf-drag-merge." >&2
  has_error=true
fi

if [ "${#missing_tools[@]}" -gt 0 ]; then
  echo "Missing build tools: ${missing_tools[*]}" >&2
  has_error=true
fi

if [ "${#missing_deps[@]}" -gt 0 ]; then
  echo "Missing pkg-config development dependencies:" >&2
  for dep in "${missing_deps[@]}"; do
    echo "  - $dep" >&2
  done
  has_error=true
fi

if [ "$SOURCE_MODE" = "auto" ]; then
  if deb_src_enabled && command -v apt-get >/dev/null 2>&1; then
    SOURCE_MODE="ubuntu"
  else
    SOURCE_MODE="gnome"
  fi
fi

if [ "$has_error" = true ]; then
  cat >&2 <<EOF

To install all required build tools and Nautilus build dependencies on Ubuntu:
  # 1. Enable deb-src in APT sources (for example, in /etc/apt/sources.list.d/ubuntu.sources
  #    change 'Types: deb' to 'Types: deb deb-src', or uncomment deb-src lines in /etc/apt/sources.list)
  # 2. Update and install dependencies:
  sudo apt update
  sudo apt install -y meson ninja-build pkg-config git patch gcc dpkg-dev blueprint-compiler
  sudo apt build-dep -y nautilus

Then re-run:
  $0 --check
  $0
EOF
  exit 1
fi

if [ "$CHECK_ONLY" = true ]; then
  echo "All required build tools, pkg-config dependencies, and pdf-drag-merge helper are present."
  echo "Selected source mode: $SOURCE_MODE"
  if [ -d "$SRC_DIR" ]; then
    echo "Checking patch compatibility against existing $SRC_DIR ..."
    patch --dry-run -p1 -d "$SRC_DIR" < "$PATCH_FILE"
    echo "Patch dry-run succeeded."
  else
    echo "Note: $SRC_DIR does not exist yet (patch dry-run will run after source download)."
  fi
  exit 0
fi

# Fetch Nautilus source if not already present.
if [ ! -d "$SRC_DIR" ]; then
  if [ "$SOURCE_MODE" = "ubuntu" ]; then
    if ! command -v apt-get >/dev/null 2>&1; then
      echo "Error: apt-get not found; re-run with --from-gnome-tag." >&2
      exit 1
    fi
    if ! deb_src_enabled; then
      echo "Error: deb-src repositories do not appear enabled in APT sources." >&2
      echo "Enable deb-src and run 'sudo apt update', or re-run with --from-gnome-tag." >&2
      exit 1
    fi
    tmp_src="$(mktemp -d)"
    trap 'rm -rf "$tmp_src"' EXIT
    echo "Downloading Ubuntu source package for nautilus..."
    (cd "$tmp_src" && apt-get source nautilus)
    unpacked="$(find "$tmp_src" -mindepth 1 -maxdepth 1 -type d -name 'nautilus-*' | head -n 1)"
    if [ -z "$unpacked" ] || [ ! -d "$unpacked" ]; then
      echo "Error: Failed to locate unpacked nautilus-* source directory." >&2
      exit 1
    fi
    mv "$unpacked" "$SRC_DIR"
    rm -rf "$tmp_src"
    trap - EXIT
  else
    echo "Shallow-cloning Nautilus tag $NAUTILUS_TAG from GNOME GitLab..."
    git clone --depth 1 --branch "$NAUTILUS_TAG" "$NAUTILUS_REPO" "$SRC_DIR"
  fi
fi

# Verify and apply patch (skip if already cleanly applied).
if patch --dry-run -R -p1 -f -s -d "$SRC_DIR" < "$PATCH_FILE" >/dev/null 2>&1; then
  echo "Patch appears already applied in $SRC_DIR; skipping re-application."
else
  echo "Dry-running patch against $SRC_DIR ..."
  patch --dry-run -p1 -d "$SRC_DIR" < "$PATCH_FILE"
  echo "Applying patch..."
  patch -p1 -d "$SRC_DIR" < "$PATCH_FILE"
fi

echo "Configuring Meson build (prefix: $PREFIX)..."
if [ -d "$BUILD_DIR" ]; then
  meson setup --reconfigure "$BUILD_DIR" "$SRC_DIR" \
    --prefix="$PREFIX" \
    --buildtype=release \
    -Ddocs=false \
    -Dtests=none
else
  meson setup "$BUILD_DIR" "$SRC_DIR" \
    --prefix="$PREFIX" \
    --buildtype=release \
    -Ddocs=false \
    -Dtests=none
fi

echo "Building Nautilus..."
ninja -C "$BUILD_DIR"

echo "Installing to isolated prefix $PREFIX..."
ninja -C "$BUILD_DIR" install

mkdir -p "$LOCAL_BIN" "$DBUS_SERVICE_DIR" "$APPS_DIR"

echo "Creating wrapper: $WRAPPER_PATH"
cat > "$WRAPPER_PATH" <<EOF
#!/usr/bin/env bash
set -euo pipefail
PREFIX="$PREFIX"
export XDG_DATA_DIRS="\$PREFIX/share:\${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "\$PREFIX/bin/nautilus" "\$@"
EOF
chmod +x "$WRAPPER_PATH"

echo "Creating user D-Bus service: $DBUS_SERVICE_PATH"
cat > "$DBUS_SERVICE_PATH" <<EOF
[D-BUS Service]
Name=org.gnome.Nautilus
Exec=$WRAPPER_PATH --gapplication-service
EOF

if [ -f "$DESKTOP_SRC" ]; then
  echo "Creating user desktop override: $DESKTOP_DST"
  /usr/bin/python3 - "$DESKTOP_SRC" "$DESKTOP_DST" "$WRAPPER_PATH" <<'PY'
from pathlib import Path
import re, sys
src, dst, wrapper = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
text = src.read_text(encoding="utf-8")
text = re.sub(
    r"^Exec=(?:/usr/bin/)?nautilus(?=\s|$)",
    lambda _m: f"Exec={wrapper}",
    text,
    flags=re.MULTILINE,
)
dst.write_text(text, encoding="utf-8")
PY
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
  fi
else
  echo "Warning: $DESKTOP_SRC not found; skipped desktop file override." >&2
fi

echo "Restarting Nautilus..."
nautilus -q || true

cat <<EOF

Patched Nautilus with native PDF drag-to-merge is installed!

Verification:
  1. Check wrapper resolution:
       which nautilus
     (should print: $WRAPPER_PATH)
  2. Open Files and check the running binary:
       ps -ef | grep nautilus
     (should show: $PREFIX/bin/nautilus)
  3. Drag one PDF onto another PDF in either Grid view or List view in Files.
     It should highlight with a copy action, merge via pdf-drag-merge, notify you,
     and leave both original PDFs intact.

To revert to stock /usr/bin/nautilus anytime:
  $PROJECT_DIR/disable-nautilus-drag-merge.sh
EOF
