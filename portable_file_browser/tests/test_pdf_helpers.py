from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import is_pdf_file


class PdfSignatureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_pdf_signature_is_detected_even_with_binary_prefix(self) -> None:
        target = self.root / "document.pdf"
        target.write_bytes(b"\xef\xbb\xbf%PDF-1.7\nexample")
        self.assertTrue(is_pdf_file(target))

    def test_non_pdf_data_is_rejected_even_with_pdf_extension(self) -> None:
        target = self.root / "document.pdf"
        target.write_bytes(b"PK\x03\x04not a PDF")
        self.assertFalse(is_pdf_file(target))

    def test_missing_file_is_rejected(self) -> None:
        self.assertFalse(is_pdf_file(self.root / "missing.pdf"))


if __name__ == "__main__":
    unittest.main()
