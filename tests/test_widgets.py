"""Ortak görsel öğeler (gizli pencereyle); ekranı olmayan ortamda atlanır."""

from __future__ import annotations

import tkinter as tk
import unittest
from unittest import mock

from okul_zili import widgets
from okul_zili.toolkit import ctk


COLUMNS = (("ders", "Ders", 200, True), ("bitis", "Bitiş", 54, False))


class DataTableScalingTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = ctk.CTk()
        except tk.TclError as exc:
            self.skipTest(f"Ekran yok: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def _widths(self, table: widgets.DataTable) -> tuple[int, int]:
        return tuple(int(table.tree.column(key, "width")) for key, *_ in COLUMNS)

    def test_columns_follow_display_scale(self) -> None:
        # Ölçeklenmeyen sütun, %150 ekranda büyüyen yazıyı kesiyordu.
        for scale, expected in ((1.0, (200, 54)), (1.25, (250, 68)), (1.5, (300, 81))):
            with self.subTest(scale=scale), mock.patch.object(widgets, "scaling_of", return_value=scale):
                table = widgets.DataTable(self.root, COLUMNS)
                self.assertEqual(self._widths(table), expected)

    def test_columns_rescale_when_window_moves_to_another_display(self) -> None:
        with mock.patch.object(widgets, "scaling_of", return_value=1.0) as scale:
            table = widgets.DataTable(self.root, COLUMNS)
            scale.return_value = 1.5
            table._set_scaling(1.5, 1.5)
            self.assertEqual(self._widths(table), (300, 81))


if __name__ == "__main__":
    unittest.main()
