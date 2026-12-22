# PDF Stack (Drag-and-Drop PDF Merger)

A native Ubuntu/GNOME drag-and-drop PDF merger powered by system Poppler tools (`pdfunite`, `pdfinfo`, `pdftoppm`) — zero third-party Python dependencies required.

This repo is organized into **two tiers** so you can choose between low-maintenance defaults and full drag-onto-PDF support inside Files (Nautilus):

| Tier | Features | Maintenance |
| --- | --- | --- |
| **Tier 1 (Default)** | **PDF Stack** GUI app, `pdf-drag-merge` CLI, Files right-click **Scripts → Merge PDFs**, and **Desktop** drag-PDF-onto-PDF | Low — survives Ubuntu `nautilus` updates |
| **Tier 2 (Optional)** | Adds **drag-PDF-onto-PDF inside Files (Nautilus 50.2.2)** folders itself | Higher — rebuild after Ubuntu `nautilus` updates / OS upgrades |

---

## Tier 1 — Default Setup (Recommended)

Installs the GTK4/Libadwaita app, CLI, and Nautilus right-click script:

```bash
./install.sh
```

Unlocks **dragging one PDF onto another on the Desktop** (and dragging a PDF from Files onto a Desktop PDF):

```bash
./install-desktop-merge.sh
```

- Uses a distinct UUID (`ding-pdf-merge@local`) because GNOME Shell 46 ignores user overrides that share a session-mode UUID (`ding@rastersoft.com` is in Ubuntu's `ubuntu.json`).
- **Log Out and log back in** after installing so GNOME Shell 46 loads `ding-pdf-merge@local`.
- Verify after login:
  ```bash
  gnome-extensions info ding-pdf-merge@local
  ```
- Revert the Desktop override anytime:
  ```bash
  ./uninstall-desktop-merge.sh
  ```

### Using PDF Stack
1. Launch **PDF Stack** from the Applications menu or run `pdf-drag-merge`.
2. Drop PDFs in (each shows a page-1 thumbnail and page count).
3. Drag one PDF card onto another — or drag a PDF from Files onto an existing card — to merge immediately (`<target>_merged.pdf`).
4. Undo anytime with the toast **Undo** button or `Ctrl+Z`.
5. Use the compact Quick-Drop toggle in the header bar to park a small window beside Files.

### Options (menu button in header bar)
- **Replace target PDF** (default: off): atomically overwrite the target PDF in place (Undo backup kept).
- **Remove dragged card** (default: on): removes the dragged card after merge (original file stays on disk).
- **Auto-merge multi-drop** (default: off): merges 2+ PDFs dropped together onto the canvas immediately.

---

## Tier 2 — Unlock Drag-to-Merge Inside Files (Nautilus 50.2.2)

Nautilus 50 has no drag-and-drop extension API, so dragging one PDF onto another *inside* Files folders requires a patched Nautilus build.

The patch and scripts are prepared in `nautilus-patch/0001-pdf-drag-merge.patch`, `enable-nautilus-drag-merge.sh`, and `disable-nautilus-drag-merge.sh`. Running the enable script leaves `/usr/bin/nautilus` untouched — it installs to `~/.local/opt/nautilus-pdf-merge` with user-level `.desktop` and DBus service overrides.

### Prerequisites (one-time)
```bash
# Enable deb-src in /etc/apt/sources.list.d/ubuntu.sources (or /etc/apt/sources.list), then:
sudo apt update
sudo apt install -y meson ninja-build blueprint-compiler
sudo apt build-dep -y nautilus
```

### Check, Enable, and Revert
```bash
./enable-nautilus-drag-merge.sh --check   # Check prerequisites without building
./enable-nautilus-drag-merge.sh           # Build and enable patched Nautilus in ~/.local
./disable-nautilus-drag-merge.sh          # Remove overrides and return to stock /usr/bin/nautilus
```

### Maintenance Trade-offs
- Ubuntu security/bugfix updates to `nautilus` only update `/usr/bin/nautilus`; re-run `./enable-nautilus-drag-merge.sh` to stay up to date.
- Major Ubuntu upgrades (e.g., Nautilus 46 → 48+) may refactor GTK4 DnD internals and require updating the patch.
- DBus activation (`org.gnome.Nautilus`) is overridden under `~/.local/share/dbus-1/services/` so Files launches the patched binary consistently.

---

## CLI Usage

```bash
pdf-drag-merge a.pdf b.pdf                      # Open PDFs as draggable cards
pdf-drag-merge --merge a.pdf b.pdf              # Save a_merged.pdf
pdf-drag-merge --merge --replace a.pdf b.pdf    # Atomically replace a.pdf
pdf-drag-merge --merge -o out.pdf --sort *.pdf  # Merge in natural filename order
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```
