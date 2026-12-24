from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time
from types import SimpleNamespace
import unittest

from okul_zili.academic_defaults import academic_calendar_template
from okul_zili.calendar_engine import CalendarEngine
from okul_zili.day_view import (
    DAY_CLOSED,
    DAY_HOLIDAY,
    DAY_LESSON,
    PERIOD_BREAK,
    PERIOD_LESSON,
    academic_months,
    bell_rows,
    current_period,
    day_periods,
    describe_day,
    lesson_slots,
    notice_outcome,
    period_progress,
    relative_when,
)
from okul_zili.defaults import default_config
from okul_zili.domain import DateRule, EventSpec, EventType, ExceptionKind


MONDAY = date(2026, 9, 14)


def at(hour: int, minute: int) -> datetime:
    return datetime.combine(MONDAY, time(hour, minute))


class DayPeriodTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = default_config()
        self.events = CalendarEngine(self.config).resolve(MONDAY).events
        self.periods = day_periods(self.events)

    def test_lessons_and_breaks_follow_each_other(self) -> None:
        lessons = [item for item in self.periods if item.kind == PERIOD_LESSON]
        self.assertEqual([str(number) for number in range(1, 9)], [item.short for item in lessons])
        self.assertEqual((at(8, 20), at(9, 0)), (lessons[0].start, lessons[0].end))
        breaks = [item.label for item in self.periods if item.kind == PERIOD_BREAK]
        self.assertEqual(1, breaks.count("Uzun ara"))
        self.assertEqual(6, breaks.count("Teneffüs"))

    def test_progress_text_through_the_day(self) -> None:
        def label(moment: datetime) -> tuple[str, str]:
            progress = period_progress(self.periods, moment)
            assert progress is not None
            return progress.label, progress.detail

        self.assertEqual(("Dersler başlamadı", "İlk ders 08:20"), label(at(7, 0)))
        self.assertEqual(("1. ders", "08:20–09:00 · bitmesine 40 dk"), label(at(8, 20)))
        self.assertEqual("Teneffüs", label(at(9, 0))[0])
        self.assertEqual("Dersler bitti", label(at(20, 0))[0])
        self.assertIsNone(period_progress((), at(9, 0)))

    def test_current_period_end_is_exclusive(self) -> None:
        current = current_period(self.periods, at(9, 0))
        assert current is not None
        self.assertEqual(PERIOD_BREAK, current.kind)

    def test_missing_end_does_not_borrow_the_next_lessons_end(self) -> None:
        events = [item for item in self.events if item.label != "1. ders bitişi"]
        lessons = [item.short for item in day_periods(events) if item.kind == PERIOD_LESSON]
        self.assertNotIn("1", lessons)
        self.assertIn("2", lessons)


class LessonSlotTests(unittest.TestCase):
    """Bir zili silinmiş dersin satırı, sonraki dersin zilini göstermemelidir."""

    def _day(self, *drop: str) -> list[EventSpec]:
        rows = (
            (time(8, 18), EventType.PREPARATION, "1. öğrenci"),
            (time(8, 20), EventType.LESSON_START, "1. giriş"),
            (time(9, 0), EventType.LESSON_END, "1. bitiş"),
            (time(9, 8), EventType.PREPARATION, "2. öğrenci"),
            (time(9, 10), EventType.LESSON_START, "2. giriş"),
            (time(9, 50), EventType.LESSON_END, "2. bitiş"),
        )
        return [EventSpec(moment, kind, label, "ogrenci") for moment, kind, label in rows if label not in drop]

    def _labels(self, events: list[EventSpec]) -> list[tuple[str | None, str, str | None]]:
        def name(index: int | None) -> str | None:
            return None if index is None else events[index].label

        return [(name(slot.student), events[slot.start].label, name(slot.end)) for slot in lesson_slots(events)]

    def test_complete_day(self) -> None:
        self.assertEqual(
            [("1. öğrenci", "1. giriş", "1. bitiş"), ("2. öğrenci", "2. giriş", "2. bitiş")],
            self._labels(self._day()),
        )

    def test_missing_student_bell_does_not_shift_rows(self) -> None:
        self.assertEqual(
            [(None, "1. giriş", "1. bitiş"), ("2. öğrenci", "2. giriş", "2. bitiş")],
            self._labels(self._day("1. öğrenci")),
        )

    def test_missing_end_does_not_shift_rows(self) -> None:
        self.assertEqual(
            [("1. öğrenci", "1. giriş", None), ("2. öğrenci", "2. giriş", "2. bitiş")],
            self._labels(self._day("1. bitiş")),
        )

    def test_unsorted_input_keeps_original_positions(self) -> None:
        events = list(reversed(self._day()))
        self.assertEqual("1. giriş", events[lesson_slots(events)[0].start].label)
        self.assertEqual(self._labels(self._day()), self._labels(events))


class BellRowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = CalendarEngine(default_config()).resolve(MONDAY).events[:3]

    def _rows(self, **options: object):
        values: dict[str, object] = {
            "effective_time": lambda event: event.scheduled_at,
            "outcomes": {},
            "next_event_id": self.events[1].event_id,
        }
        values.update(options)
        return bell_rows(self.events, at(8, 19), **values)  # type: ignore[arg-type]

    def test_unknown_past_bell_is_not_claimed_as_played(self) -> None:
        self.assertEqual(["Geçti", "Sıradaki", ""], [row.status for row in self._rows()])

    def test_known_outcome_is_shown(self) -> None:
        rows = self._rows(outcomes={self.events[0].event_id: "Çalmadı"})
        self.assertEqual(("Çalmadı", "problem"), (rows[0].status, rows[0].tone))

    def test_silenced_day_marks_the_remaining_bells(self) -> None:
        self.assertEqual(["Geçti", "Çalmayacak", "Çalmayacak"], [row.status for row in self._rows(silenced=True)])

    def test_notice_outcomes(self) -> None:
        def notice(level: str, **result: bool) -> SimpleNamespace:
            return SimpleNamespace(event=object(), level=level, result=SimpleNamespace(**result) if result else None)

        self.assertIsNone(notice_outcome(SimpleNamespace(event=None)))
        self.assertEqual("Çaldı", notice_outcome(notice("bilgi", success=True)))
        self.assertEqual("Yedek bip", notice_outcome(notice("uyarı", success=True, used_fallback=True)))
        self.assertEqual("Durduruldu", notice_outcome(notice("bilgi", success=True, stopped=True)))
        self.assertEqual("Çalmadı", notice_outcome(notice("uyarı")))


class DescribeDayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = replace(default_config(), academic_calendar=academic_calendar_template(2026))

    def _kind(self, day: date, *rules: DateRule) -> str:
        config = replace(self.config, date_rules=rules)
        return describe_day(config, CalendarEngine(config), day).kind

    def test_day_kinds(self) -> None:
        self.assertEqual(DAY_LESSON, self._kind(date(2026, 10, 5)))
        self.assertEqual(DAY_HOLIDAY, self._kind(date(2026, 10, 29)))
        self.assertEqual(DAY_CLOSED, self._kind(date(2026, 10, 4)))
        self.assertEqual(DAY_CLOSED, self._kind(date(2026, 8, 3)))
        day = date(2026, 10, 5)
        self.assertEqual(DAY_HOLIDAY, self._kind(day, DateRule("Kar tatili", ExceptionKind.HOLIDAY, day, day)))

    def test_eve_afternoon_is_explained(self) -> None:
        info = describe_day(self.config, CalendarEngine(self.config), date(2026, 10, 28))
        self.assertIn("13.00'ten sonra zil yok", info.title)


class DateTextTests(unittest.TestCase):
    def test_relative_when(self) -> None:
        today = date(2026, 10, 5)
        self.assertEqual("Geçti", relative_when(date(2026, 10, 1), date(2026, 10, 4), today))
        self.assertEqual("Bugün", relative_when(today, today, today))
        self.assertEqual("Sürüyor", relative_when(today, date(2026, 10, 6), today))
        self.assertEqual("Yarın", relative_when(date(2026, 10, 6), date(2026, 10, 6), today))
        self.assertEqual("2 gün sonra", relative_when(date(2026, 10, 7), date(2026, 10, 7), today))

    def test_academic_months_cross_the_year(self) -> None:
        months = academic_months(date(2026, 9, 14), date(2027, 6, 25))
        self.assertEqual(((2026, 9), (2027, 6), 10), (months[0], months[-1], len(months)))


if __name__ == "__main__":
    unittest.main()
