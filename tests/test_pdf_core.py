"""Unit tests for pdf_core.py using real PDFs generated with Ghostscript."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pdf_core


def make_pdf(path: Path, pages: int = 1, label: str = "Test") -> Path:
    """Create a real multi-page PDF via Ghostscript."""
    ps_parts = [
        "/Helvetica findfont 24 scalefont setfont",
    ]
    for i in range(1, pages + 1):
        safe = label.replace("(", "").replace(")", "")
        ps_parts.append(f"72 720 moveto ({safe} - page {i}) show showpage")
    ps = "\n".join(ps_parts)
    proc = subprocess.run(
        [
            "gs",
            "-q",
            "-dBATCH",
            "-dNOPAUSE",
            "-sDEVICE=pdfwrite",
            f"-sOutputFile={path}",
            "-",
        ],
        input=ps,
        text=True,
        capture_output=True,
        check=True,
    )
    assert proc.returncode == 0
    return path


class TestPdfCore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_is_pdf_and_info(self) -> None:
        pdf = make_pdf(self.root / "sample.pdf", pages=3, label="Sample")
        txt = self.root / "notes.txt"
        txt.write_text("hello")
        fake_pdf = self.root / "fake.pdf"
        fake_pdf.write_text("not really a pdf")

        self.assertTrue(pdf_core.is_pdf(pdf))
        self.assertFalse(pdf_core.is_pdf(txt))
        self.assertFalse(pdf_core.is_pdf(fake_pdf))

        info = pdf_core.get_pdf_info(pdf)
        self.assertEqual(info.pages, 3)
        self.assertIsNone(info.error)
        self.assertGreater(info.size_bytes, 0)

        bad_info = pdf_core.get_pdf_info(fake_pdf)
        self.assertIsNotNone(bad_info.error)

    def test_merge_new_file_and_collision_naming(self) -> None:
        a = make_pdf(self.root / "first.pdf", pages=2, label="First")
        b = make_pdf(self.root / "second.pdf", pages=1, label="Second")

        res1 = pdf_core.merge_pdfs([a, b])
        self.assertFalse(res1.replaced_target)
        self.assertEqual(Path(res1.output_path).name, "first_merged.pdf")
        self.assertEqual(res1.page_count, 3)
        self.assertEqual(pdf_core.get_pdf_info(res1.output_path).pages, 3)

        res2 = pdf_core.merge_pdfs([a, b])
        self.assertEqual(Path(res2.output_path).name, "first_merged_2.pdf")

        # Undo removes created file
        msg = pdf_core.undo_merge(res2)
        self.assertIn("first_merged_2.pdf", msg)
        self.assertFalse(Path(res2.output_path).exists())

    def test_merge_replace_target_and_undo(self) -> None:
        a = make_pdf(self.root / "target.pdf", pages=2, label="Target")
        b = make_pdf(self.root / "extra.pdf", pages=3, label="Extra")
        original_bytes = a.read_bytes()

        backup_dir = self.root / "backups"
        res = pdf_core.merge_pdfs([a, b], replace_target=True, backup_dir=backup_dir)
        self.assertTrue(res.replaced_target)
        self.assertEqual(res.output_path, str(a))
        self.assertEqual(res.page_count, 5)
        self.assertEqual(pdf_core.get_pdf_info(a).pages, 5)
        self.assertIsNotNone(res.backup_path)
        self.assertTrue(Path(res.backup_path).exists())

        pdf_core.undo_merge(res)
        self.assertEqual(pdf_core.get_pdf_info(a).pages, 2)
        self.assertEqual(a.read_bytes(), original_bytes)
        self.assertFalse(Path(res.backup_path).exists())

    def test_special_filenames_spaces_and_leading_dash(self) -> None:
        a = make_pdf(self.root / "-leading dash.pdf", pages=1, label="Dash")
        b = make_pdf(self.root / "with spaces (2).pdf", pages=2, label="Space")
        res = pdf_core.merge_pdfs([a, b])
        self.assertEqual(res.page_count, 3)
        self.assertTrue(os.path.isfile(res.output_path))

    def test_render_thumbnail(self) -> None:
        a = make_pdf(self.root / "thumb.pdf", pages=1, label="Thumb")
        out_png = pdf_core.render_thumbnail(a, self.root / "thumbs" / "t1", max_px=200)
        self.assertIsNotNone(out_png)
        assert out_png is not None
        self.assertTrue(Path(out_png).is_file())
        self.assertGreater(Path(out_png).stat().st_size, 0)

    def test_invalid_input_raises_without_corrupting_target(self) -> None:
        a = make_pdf(self.root / "good.pdf", pages=2, label="Good")
        bad = self.root / "corrupt.pdf"
        bad.write_text("%PDF-1.4\ncorrupted garbage")
        original = a.read_bytes()

        with self.assertRaises(pdf_core.PdfMergeError):
            pdf_core.merge_pdfs([a, bad], replace_target=True)

        self.assertEqual(a.read_bytes(), original)

    def test_single_file_rejected(self) -> None:
        a = make_pdf(self.root / "only.pdf", pages=1, label="Only")
        with self.assertRaises(pdf_core.PdfMergeError):
            pdf_core.merge_pdfs([a])

    def test_natural_sort_key(self) -> None:
        names = ["doc10.pdf", "doc2.pdf", "doc1.pdf"]
        self.assertEqual(sorted(names, key=pdf_core.natural_sort_key), ["doc1.pdf", "doc2.pdf", "doc10.pdf"])


if __name__ == "__main__":
    unittest.main()
