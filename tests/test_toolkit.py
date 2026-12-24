from __future__ import annotations

import ast
import mmap
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from okul_zili.toolkit import install_font


SOURCE = Path(__file__).resolve().parents[1] / "src" / "okul_zili"


class FontInstallTests(unittest.TestCase):
    """İkinci kez açılan program, çalışanın eşlediği yazı tipini kesmemelidir."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "kaynak" / "yazi.ttf"
        self.source.parent.mkdir()
        self.source.write_bytes(b"yeni" * 5000)
        self.fonts = self.root / "fonts"
        self.fonts.mkdir()
        self.target = self.fonts / "yazi.ttf"

    def test_identical_font_is_left_alone(self) -> None:
        shutil.copyfile(self.source, self.target)
        os.utime(self.target, (1, 1))
        install_font(str(self.source), str(self.fonts))
        self.assertEqual(1, int(self.target.stat().st_mtime))

    def test_missing_font_is_installed_without_leftovers(self) -> None:
        install_font(str(self.source), str(self.fonts))
        self.assertEqual(self.source.read_bytes(), self.target.read_bytes())
        self.assertEqual([self.target], list(self.fonts.iterdir()))

    @unittest.skipIf(os.name == "nt", "Eşlenmiş dosyanın değiştirilmesi yalnız Linux yolunda olur.")
    def test_running_process_keeps_reading_the_old_font(self) -> None:
        self.target.write_bytes(b"eski" * 5000)
        with self.target.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            install_font(str(self.source), str(self.fonts))
            self.assertEqual(b"eski" * 5000, mapped[:])
        self.assertEqual(self.source.read_bytes(), self.target.read_bytes())

    def test_missing_directory_raises_as_shutil_copy_does(self) -> None:
        # customtkinter hatayı yakalayıp yazı tipsiz çizime geçer.
        with self.assertRaises(OSError):
            install_font(str(self.source), str(self.root / "yok"))

    def test_only_the_wrapper_imports_customtkinter(self) -> None:
        for path in SOURCE.glob("*.py"):
            if path.name == "toolkit.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [item.name for item in node.names] if isinstance(node, ast.Import) else []
                names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                self.assertFalse([name for name in names if name.split(".")[0] == "customtkinter"], path.name)


if __name__ == "__main__":
    unittest.main()
