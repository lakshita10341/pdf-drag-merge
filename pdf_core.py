"""Core PDF inspection, thumbnailing, and atomic merging utilities.

Uses Poppler command-line tools (pdfunite, pdfinfo, pdftoppm) so there are
no third-party Python package dependencies required.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Iterable, Optional


class PdfMergeError(RuntimeError):
    """Raised when a PDF inspection or merge operation fails."""


@dataclass(frozen=True)
class PdfInfo:
    path: str
    name: str
    pages: Optional[int]
    size_bytes: int
    encrypted: bool = False
    error: Optional[str] = None


@dataclass(frozen=True)
class MergeResult:
    output_path: str
    inputs: tuple[str, ...]
    replaced_target: bool
    backup_path: Optional[str]
    page_count: Optional[int]


def _run_tool(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise PdfMergeError(f"Required command not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise PdfMergeError(f"Timed out running {cmd[0]}") from exc


def natural_sort_key(path: str | os.PathLike[str]) -> list[int | str]:
    """Sort filenames naturally so page2.pdf comes before page10.pdf."""
    name = os.path.basename(os.fspath(path)).lower()
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def format_size(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


def is_pdf(path: str | os.PathLike[str]) -> bool:
    """Return True if path is a regular file with PDF extension or %PDF- header."""
    p = Path(path)
    if not p.is_file():
        return False
    try:
        with p.open("rb") as fh:
            header = fh.read(5)
    except OSError:
        return False
    if header == b"%PDF-":
        return True
    return p.suffix.lower() == ".pdf" and header.startswith(b"%")


def get_pdf_info(path: str | os.PathLike[str]) -> PdfInfo:
    """Inspect a PDF file using pdfinfo."""
    abs_path = os.path.abspath(os.fspath(path))
    name = os.path.basename(abs_path)
    try:
        size_bytes = os.path.getsize(abs_path)
    except OSError as exc:
        return PdfInfo(
            path=abs_path,
            name=name,
            pages=None,
            size_bytes=0,
            error=f"Cannot read file: {exc.strerror or exc}",
        )

    proc = _run_tool(["pdfinfo", abs_path], timeout=20)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Invalid or unreadable PDF").strip()
        encrypted = "incorrect password" in err.lower() or "encrypted" in err.lower()
        return PdfInfo(
            path=abs_path,
            name=name,
            pages=None,
            size_bytes=size_bytes,
            encrypted=encrypted,
            error=err.splitlines()[-1] if err else "Could not inspect PDF",
        )

    pages: Optional[int] = None
    encrypted = False
    for line in proc.stdout.splitlines():
        if line.startswith("Pages:"):
            raw = line.split(":", 1)[1].strip()
            if raw.isdigit():
                pages = int(raw)
        elif line.startswith("Encrypted:"):
            encrypted = line.split(":", 1)[1].strip().lower().startswith("yes")

    return PdfInfo(
        path=abs_path,
        name=name,
        pages=pages,
        size_bytes=size_bytes,
        encrypted=encrypted,
        error=None,
    )


def render_thumbnail(path: str | os.PathLike[str], out_prefix: str | os.PathLike[str], max_px: int = 320) -> Optional[str]:
    """Render page 1 of a PDF to a PNG thumbnail. Returns PNG path or None."""
    abs_path = os.path.abspath(os.fspath(path))
    prefix = os.path.abspath(os.fspath(out_prefix))
    os.makedirs(os.path.dirname(prefix), exist_ok=True)
    proc = _run_tool(
        [
            "pdftoppm",
            "-png",
            "-singlefile",
            "-f",
            "1",
            "-l",
            "1",
            "-scale-to",
            str(max_px),
            abs_path,
            prefix,
        ],
        timeout=30,
    )
    png_path = f"{prefix}.png"
    if proc.returncode == 0 and os.path.isfile(png_path):
        return png_path
    return None


def next_merged_path(target_path: str | os.PathLike[str], suffix: str = "_merged") -> str:
    """Compute a non-colliding output PDF path next to target_path."""
    target = Path(os.path.abspath(os.fspath(target_path)))
    parent = target.parent
    stem = target.stem
    candidate = parent / f"{stem}{suffix}.pdf"
    if not candidate.exists():
        return str(candidate)
    index = 2
    while True:
        candidate = parent / f"{stem}{suffix}_{index}.pdf"
        if not candidate.exists():
            return str(candidate)
        index += 1


def _validate_inputs(paths: list[str]) -> list[str]:
    abs_paths = [os.path.abspath(p) for p in paths]
    if len(abs_paths) < 2:
        raise PdfMergeError("Select or drop at least two PDF files to merge.")
    for path in abs_paths:
        if not os.path.isfile(path):
            raise PdfMergeError(f"File not found: {path}")
        if not is_pdf(path):
            raise PdfMergeError(f"Not a PDF file: {os.path.basename(path)}")
    return abs_paths


def merge_pdfs(
    paths: Iterable[str | os.PathLike[str]],
    output_path: Optional[str | os.PathLike[str]] = None,
    replace_target: bool = False,
    backup_dir: Optional[str | os.PathLike[str]] = None,
) -> MergeResult:
    """Merge PDFs atomically via pdfunite.

    When replace_target is True and output_path is None, the first file in
    `paths` is atomically replaced after saving a backup copy in `backup_dir`.
    """
    abs_paths = _validate_inputs([os.fspath(p) for p in paths])
    target_path = abs_paths[0]

    if output_path is not None:
        dest_path = os.path.abspath(os.fspath(output_path))
        real_dest = os.path.realpath(dest_path)
        replacing = any(os.path.realpath(p) == real_dest for p in abs_paths)
    elif replace_target:
        dest_path = target_path
        replacing = True
    else:
        dest_path = next_merged_path(target_path)
        replacing = False

    dest_dir = os.path.dirname(dest_path) or "."
    os.makedirs(dest_dir, exist_ok=True)

    backup_path: Optional[str] = None
    if replacing and os.path.exists(dest_path):
        bdir = os.fspath(backup_dir) if backup_dir else tempfile.gettempdir()
        os.makedirs(bdir, exist_ok=True)
        fd, backup_path = tempfile.mkstemp(prefix="pdfmerge_backup_", suffix=".pdf", dir=bdir)
        os.close(fd)
        shutil.copy2(dest_path, backup_path)

    fd, temp_out = tempfile.mkstemp(prefix=".pdfmerge_tmp_", suffix=".pdf", dir=dest_dir)
    os.close(fd)

    try:
        proc = _run_tool(["pdfunite", *abs_paths, temp_out], timeout=180)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "pdfunite failed").strip()
            raise PdfMergeError(f"Failed to merge PDFs: {err}")

        if not os.path.isfile(temp_out) or os.path.getsize(temp_out) == 0:
            raise PdfMergeError("Merge produced an empty output file.")

        info = get_pdf_info(temp_out)
        if info.error:
            raise PdfMergeError(f"Merged output is invalid: {info.error}")

        os.replace(temp_out, dest_path)
        return MergeResult(
            output_path=dest_path,
            inputs=tuple(abs_paths),
            replaced_target=replacing,
            backup_path=backup_path,
            page_count=info.pages,
        )
    except Exception:
        if os.path.exists(temp_out):
            try:
                os.unlink(temp_out)
            except OSError:
                pass
        if backup_path and os.path.exists(backup_path):
            try:
                os.unlink(backup_path)
            except OSError:
                pass
        raise


def undo_merge(result: MergeResult) -> str:
    """Undo a completed MergeResult and return a human-readable message."""
    if result.replaced_target:
        if not result.backup_path or not os.path.isfile(result.backup_path):
            raise PdfMergeError("Backup file is no longer available for undo.")
        os.makedirs(os.path.dirname(result.output_path) or ".", exist_ok=True)
        shutil.copy2(result.backup_path, result.output_path)
        try:
            os.unlink(result.backup_path)
        except OSError:
            pass
        return f"Restored {os.path.basename(result.output_path)}"

    if os.path.isfile(result.output_path):
        os.unlink(result.output_path)
        return f"Removed {os.path.basename(result.output_path)}"
    return f"{os.path.basename(result.output_path)} was already removed"
