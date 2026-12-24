"""Pencerelerin kaydetme davranışı; ekran gerektirmeden sahte nesneyle sınanır."""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace
import unittest
from unittest import mock

from okul_zili import dialogs
from okul_zili.domain import EventSpec, EventType
from okul_zili.icons import ICONS, draw_icon


def _text(value: str) -> SimpleNamespace:
    return SimpleNamespace(get=lambda: value)


class LessonTimesSaveTests(unittest.TestCase):
    def _save(self, start: str = "08:20", *, accepted: object = None, **limits: object):
        saved: list[tuple[object, ...]] = []

        def on_save(*events: object) -> object:
            saved.append(events)
            return accepted

        fake = SimpleNamespace(
            student=EventSpec(time(8, 18), EventType.PREPARATION, "1. ders öğrenci zili", "ogrenci"),
            teacher=EventSpec(time(8, 20), EventType.LESSON_START, "1. ders öğretmen zili", "ogretmen"),
            lesson_end=EventSpec(time(9, 0), EventType.LESSON_END, "1. ders bitişi", "teneffus"),
            student_var=_text("08:18"),
            teacher_var=_text(start),
            end_var=_text("09:00"),
            on_save=on_save,
            destroy=mock.Mock(),
            not_before=limits.get("not_before"),
            not_after=limits.get("not_after"),
        )
        with mock.patch.object(dialogs.messagebox, "showerror") as showerror:
            dialogs.LessonTimesDialog._save(fake)
        return saved, fake.destroy.called, showerror.called

    def test_dotted_clock_is_read_as_minutes(self) -> None:
        saved, closed, _ = self._save("08.25")
        self.assertEqual(time(8, 25), saved[0][1].at)
        self.assertTrue(closed)

    def test_window_stays_open_when_saving_fails(self) -> None:
        saved, closed, _ = self._save(accepted=False)
        self.assertEqual(1, len(saved))
        self.assertFalse(closed)

    def test_invalid_clock_is_refused(self) -> None:
        saved, closed, warned = self._save("25:00")
        self.assertEqual(([], False, True), (saved, closed, warned))

    def test_lesson_cannot_move_into_its_neighbour(self) -> None:
        saved, _closed, warned = self._save(not_after=time(8, 50))
        self.assertEqual(([], True), (saved, warned))


class ResetScopeTests(unittest.TestCase):
    def _days(self, scope: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
        kind = dialogs.ScheduleResetDialog
        fake = SimpleNamespace(
            scope_var=_text(scope), SCOPE_WEEKDAYS=kind.SCOPE_WEEKDAYS, SCOPE_WEEK=kind.SCOPE_WEEK, weekday=2
        )
        return kind._scope_days(fake)

    def test_weekday_reset_keeps_the_weekend_course_program(self) -> None:
        weekdays = (0, 1, 2, 3, 4)
        self.assertEqual((weekdays, weekdays), self._days(dialogs.ScheduleResetDialog.SCOPE_WEEKDAYS))
        self.assertEqual((tuple(range(7)),) * 2, self._days(dialogs.ScheduleResetDialog.SCOPE_WEEK))
        self.assertEqual(((2,), (2,)), self._days("Yalnız Çarşamba"))


class IconTests(unittest.TestCase):
    def test_every_icon_draws_something_inside_its_canvas(self) -> None:
        for name in ICONS:
            with self.subTest(name):
                image = draw_icon(name, 24, "#0F766E")
                self.assertEqual((24, 24), image.size)
                self.assertIsNotNone(image.getchannel("A").getbbox())


if __name__ == "__main__":
    unittest.main()
