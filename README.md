# PDF Stack (Drag-and-Drop PDF Merger)

A native Ubuntu/GNOME (GTK4 + Libadwaita) tool for merging PDFs by dragging one PDF directly over another. Zero third-party Python packages required — uses system `pdfunite`, `pdfinfo`, and `pdftoppm`.

## How to Use

1. **Launch `PDF Stack`** from the Applications menu or run `pdf-drag-merge` in a terminal.
2. **Drag PDFs in** from Files (Nautilus) or click **Choose PDFs…**. Each PDF appears as a visual card with a real page-1 thumbnail and page count.
3. **Drag one PDF over another to merge:**
   - Drag card A directly onto card B inside **PDF Stack** — they merge immediately (`B` pages first, then `A`).
   - Or drag a PDF directly **from Nautilus/Desktop onto an existing PDF card** to merge it in one drop.
4. **Undo anytime** with the toast **Undo** button or `Ctrl+Z`.
5. **Compact Quick-Drop mode**: toggle the button in the top-right header bar to shrink the window next to Nautilus.
6. **Nautilus right-click shortcut**: select 2+ PDFs in Files → right-click → **Scripts → Merge PDFs** to merge immediately with a desktop notification.

## Options (menu button in header bar)

- **Replace target PDF** (default: off): safely overwrite the target PDF in place using atomic temp-file writes and automatic Undo backup.
- **Remove dragged card** (default: on): removes the dragged card from the board after merging (never deletes the original file on disk).
- **Auto-merge multi-drop** (default: off): automatically merges 2+ PDFs dropped together onto the canvas.

## CLI Usage

```bash
pdf-drag-merge a.pdf b.pdf                      # Open PDFs as draggable cards
pdf-drag-merge --merge a.pdf b.pdf              # Save a_merged.pdf
pdf-drag-merge --merge --replace a.pdf b.pdf    # Atomically replace a.pdf
pdf-drag-merge --merge -o out.pdf --sort *.pdf  # Merge in natural filename order
```

## Desktop Icon Drag-to-Merge (DING Override)

A user-local fork of Ubuntu's Desktop Icons NG extension is installed at
`~/.local/share/gnome-shell/extensions/ding-pdf-merge@local/` (using a distinct
UUID because GNOME Shell 46 ignores user extensions sharing a session-mode UUID).
The stock `ding@rastersoft.com` is disabled in favor of it. After logging out and back in:

- Drag one PDF icon directly onto another PDF icon on the **Desktop** to merge them (`<target>_merged.pdf` + desktop notification).
- Drag a PDF from **Files (Nautilus)** directly onto a PDF icon on the **Desktop** to merge them.
- Non-PDF drops, self-drops, folder drops, and Trash drops behave normally.

To check that it is active:

```bash
gnome-extensions info ding-pdf-merge@local
```

To revert to the stock system extension anytime:

```bash
./uninstall-desktop-merge.sh
```

## GNOME / Wayland Note

Nautilus 46 on Wayland does not allow external apps or `nautilus-python` extensions to intercept dragging one file icon directly onto another file icon *inside* Nautilus itself. **PDF Stack** gives you true drag-PDF-onto-PDF merging inside a lightweight native GNOME window, plus direct drops from Nautilus onto cards and a right-click Nautilus script.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
