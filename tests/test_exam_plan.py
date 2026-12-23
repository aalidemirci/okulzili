from __future__ import annotations

from dataclasses import replace
from datetime import date, time
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from okul_zili.calendar_engine import CalendarEngine
from okul_zili.config import ConfigRepository
from okul_zili import domain
from okul_zili.defaults import DEFAULT_SOUNDS, default_config
from okul_zili.domain import DateRule, EventSpec, EventType, ExamPlan, ExamSlot, ExceptionKind
from okul_zili.exams import exam_events
from okul_zili.sound_assets import BUNDLED_SOUND_ASSETS, bundled_sound_path
from okul_zili.sound_catalog import SOUND_BY_ID

MONDAY = date(2026, 11, 2)
SATURDAY = date(2026, 11, 7)


def _exam_rule(plan: ExamPlan, start: date = MONDAY, end: date = date(2026, 11, 6)) -> DateRule:
    return DateRule("Ortak sınavlar", ExceptionKind.EXAM, start, end, exam_events(plan), exam_plan=plan)


def _times(day_events, start: time, end: time) -> list[tuple[str, str]]:
    return [
        (event.scheduled_at.strftime("%H:%M"), event.sound_id)
        for event in day_events
        if start <= event.scheduled_at.time() <= end
    ]


class ExamEventTests(unittest.TestCase):
    def test_each_slot_produces_preparation_start_and_end(self) -> None:
        plan = ExamPlan((ExamSlot(time(11, 0), 40), ExamSlot(time(9, 0), 40)))
        events = exam_events(plan)
        self.assertEqual(
            [
                ("08:55", "sinav_hazirlik"), ("09:00", "sinav_basladi"), ("09:40", "sinav_bitti"),
                ("10:55", "sinav_hazirlik"), ("11:00", "sinav_basladi"), ("11:40", "sinav_bitti"),
            ],
            [(item.at.strftime("%H:%M"), item.sound_id) for item in events],
        )
        self.assertTrue(all(item.event_type is EventType.ANNOUNCEMENT for item in events))
        self.assertEqual("1. sınav başladı", events[1].label)

    def test_zero_lead_skips_preparation_announcement(self) -> None:
        events = exam_events(ExamPlan((ExamSlot(time(9, 0), 40),), lead_minutes=0))
        self.assertEqual(["sinav_basladi", "sinav_bitti"], [item.sound_id for item in events])
        self.assertEqual("Sınav başladı", events[0].label)

    def test_validation_rejects_overlap_and_bad_values(self) -> None:
        overlapping = ExamPlan((ExamSlot(time(9, 0), 40), ExamSlot(time(9, 42), 40)))
        self.assertTrue(any("önceki sınavın" in item for item in overlapping.validate()))
        self.assertTrue(ExamPlan((ExamSlot(time(9, 0), 2),)).validate())
        self.assertTrue(ExamPlan((ExamSlot(time(9, 0), 40),), weekdays=()).validate())
        self.assertTrue(ExamPlan((ExamSlot(time(23, 50), 40),)).validate())
        self.assertTrue(ExamPlan((ExamSlot(time(0, 2), 40),), lead_minutes=5).validate())
        self.assertEqual([], ExamPlan((ExamSlot(time(9, 0), 40), ExamSlot(time(9, 46), 40))).validate())

    def test_rule_round_trip_keeps_plan(self) -> None:
        plan = ExamPlan((ExamSlot(time(9, 0), 35),), weekdays=(0, 2), lead_minutes=10, keep_lesson_bells=False)
        restored = DateRule.from_dict(json.loads(json.dumps(_exam_rule(plan).to_dict())))
        self.assertEqual(plan, restored.exam_plan)
        self.assertTrue(restored.is_planned_exam)

    def test_rules_without_plan_keep_old_file_shape(self) -> None:
        rule = DateRule("Tatil", ExceptionKind.HOLIDAY, MONDAY, MONDAY)
        self.assertNotIn("exam_plan", rule.to_dict())
        self.assertIsNone(DateRule.from_dict(rule.to_dict()).exam_plan)


class ExamOverlayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = default_config()

    def _resolve(self, plan: ExamPlan, day: date = MONDAY):
        self.config.date_rules = [_exam_rule(plan)]
        self.assertEqual([], self.config.validate())
        return CalendarEngine(self.config).resolve(day)

    def test_bells_inside_window_are_silenced_and_outside_ring(self) -> None:
        # Varsayılan program 08:20'de başlar, 40 dk ders + 10 dk teneffüs.
        resolution = self._resolve(ExamPlan((ExamSlot(time(9, 0), 40),)))
        self.assertEqual(
            [("08:55", "sinav_hazirlik"), ("09:00", "sinav_basladi"), ("09:40", "sinav_bitti")],
            _times(resolution.events, time(8, 55), time(9, 40)),
        )
        # Pencere dışındaki ders zilleri yerinde: 08:20 öğretmen, 09:50 teneffüs.
        self.assertIn(("08:20", "ogretmen"), _times(resolution.events, time(8, 0), time(8, 54)))
        self.assertIn(("09:50", "teneffus"), _times(resolution.events, time(9, 41), time(10, 0)))
        self.assertIn("Ortak sınavlar", resolution.applied_rules)
        self.assertIn("Ortak sınavlar", resolution.source)

    def test_exam_only_day_silences_all_weekly_bells(self) -> None:
        resolution = self._resolve(ExamPlan((ExamSlot(time(9, 0), 40),), keep_lesson_bells=False))
        self.assertEqual({"sinav_hazirlik", "sinav_basladi", "sinav_bitti"}, {event.sound_id for event in resolution.events})

    def test_unselected_weekday_in_range_is_untouched(self) -> None:
        plan = ExamPlan((ExamSlot(time(9, 0), 40),), weekdays=(1, 2, 3, 4))
        monday = self._resolve(plan)
        self.assertFalse(any(event.sound_id.startswith("sinav_") for event in monday.events))
        self.assertEqual(len(CalendarEngine(default_config()).resolve(MONDAY).events), len(monday.events))
        self.assertEqual([], [event for event in self._resolve(ExamPlan((ExamSlot(time(9, 0), 40),)), SATURDAY).events])

    def test_ceremony_still_overlays_exam_day(self) -> None:
        ceremony = DateRule(
            "Tören", ExceptionKind.CEREMONY, MONDAY, MONDAY,
            (EventSpec(time(12, 0), EventType.CEREMONY, "İstiklâl Marşı", "istiklal_sozlu"),),
        )
        plan = ExamPlan((ExamSlot(time(9, 0), 40),))
        self.config.date_rules = [_exam_rule(plan), ceremony]
        resolution = CalendarEngine(self.config).resolve(MONDAY)
        sounds = {event.sound_id for event in resolution.events}
        self.assertIn("istiklal_sozlu", sounds)
        self.assertIn("sinav_basladi", sounds)

    def test_planned_exam_does_not_suppress_other_base_rules(self) -> None:
        holiday = DateRule("Tatil", ExceptionKind.HOLIDAY, MONDAY, MONDAY)
        self.config.date_rules = [_exam_rule(ExamPlan((ExamSlot(time(9, 0), 40),))), holiday]
        resolution = CalendarEngine(self.config).resolve(MONDAY)
        # Tatil temel katmanı boşaltır; sınav yine bindirilir (tören gibi).
        self.assertEqual({"sinav_hazirlik", "sinav_basladi", "sinav_bitti"}, {event.sound_id for event in resolution.events})
        self.assertEqual((), resolution.suppressed_rules)


def _named_exam(
    name: str,
    plan: ExamPlan,
    start: date = MONDAY,
    end: date = date(2026, 11, 6),
    *,
    enabled: bool = True,
) -> DateRule:
    return DateRule(name, ExceptionKind.EXAM, start, end, exam_events(plan), enabled=enabled, exam_plan=plan)


EXAM_SOUNDS = {"sinav_hazirlik", "sinav_basladi", "sinav_bitti"}


class MultipleExamOverlayTests(unittest.TestCase):
    """Aynı güne düşen birden çok planlı sınav birbirinin anonslarını silmez (bulgu 3)."""

    def setUp(self) -> None:
        self.config = default_config()
        self.morning = _named_exam("A sınavı", ExamPlan((ExamSlot(time(9, 0), 40),)))
        self.noon = _named_exam(
            "B sınavı", ExamPlan((ExamSlot(time(11, 0), 40),), keep_lesson_bells=False)
        )

    def _resolve(self, rules: list[DateRule]):
        self.config.date_rules = rules
        return CalendarEngine(self.config).resolve(MONDAY)

    @staticmethod
    def _shape(resolution) -> list[tuple[str, str, str, str]]:
        return [
            (event.scheduled_at.strftime("%H:%M"), event.sound_id, event.event_id, event.source)
            for event in resolution.events
        ]

    def test_second_exam_without_lesson_bells_keeps_first_exam_announcements(self) -> None:
        resolution = self._resolve([self.morning, self.noon])
        self.assertEqual(
            [
                ("08:55", "sinav_hazirlik", "A sınavı"),
                ("09:00", "sinav_basladi", "A sınavı"),
                ("09:40", "sinav_bitti", "A sınavı"),
                ("10:55", "sinav_hazirlik", "B sınavı"),
                ("11:00", "sinav_basladi", "B sınavı"),
                ("11:40", "sinav_bitti", "B sınavı"),
            ],
            [
                (event.scheduled_at.strftime("%H:%M"), event.sound_id, event.source)
                for event in resolution.events
            ],
        )
        # keep_lesson_bells kapalı plan günün tüm temel zillerini susturur.
        self.assertEqual(EXAM_SOUNDS, {event.sound_id for event in resolution.events})
        self.assertEqual(("A sınavı", "B sınavı"), resolution.applied_rules)

    def test_result_does_not_depend_on_rule_order(self) -> None:
        forward = self._resolve([self.morning, self.noon])
        backward = self._resolve([self.noon, self.morning])
        self.assertEqual(self._shape(forward), self._shape(backward))
        self.assertEqual(set(forward.applied_rules), set(backward.applied_rules))
        self.assertEqual({"A sınavı", "B sınavı"}, set(backward.applied_rules))

    def test_names_reversed_still_keep_both_announcement_sets(self) -> None:
        # Sıralama ada bağlı olduğundan adlar ters seçildiğinde de sonuç aynı olmalı.
        early = replace(self.morning, name="Z sınavı")
        late = replace(self.noon, name="A sınavı")
        for rules in ([early, late], [late, early]):
            with self.subTest(sira=[rule.name for rule in rules]):
                resolution = self._resolve(rules)
                self.assertEqual(6, len(resolution.events))
                self.assertEqual(EXAM_SOUNDS, {event.sound_id for event in resolution.events})

    def test_both_keeping_lesson_bells_silence_only_their_own_windows(self) -> None:
        noon_keep = _named_exam("B sınavı", ExamPlan((ExamSlot(time(11, 0), 40),)))
        resolution = self._resolve([noon_keep, self.morning])
        self.assertEqual(
            [("08:55", "sinav_hazirlik"), ("09:00", "sinav_basladi"), ("09:40", "sinav_bitti")],
            _times(resolution.events, time(8, 55), time(9, 40)),
        )
        self.assertEqual(
            [("10:55", "sinav_hazirlik"), ("11:00", "sinav_basladi"), ("11:40", "sinav_bitti")],
            _times(resolution.events, time(10, 55), time(11, 40)),
        )
        self.assertIn(("08:20", "ogretmen"), _times(resolution.events, time(8, 0), time(8, 54)))

    def test_exam_windows_do_not_filter_other_exam_announcements(self) -> None:
        # Kaydetmede engellenen çakışma eski bir ayar dosyasından gelse bile
        # sınav olayları birbirini süzmez; yalnız temel ziller susar.
        overlapping = _named_exam("B sınavı", ExamPlan((ExamSlot(time(9, 30), 40),)))
        resolution = self._resolve([overlapping, self.morning])
        announcements = [
            (event.scheduled_at.strftime("%H:%M"), event.source)
            for event in resolution.events
            if event.sound_id in EXAM_SOUNDS
        ]
        self.assertEqual(
            [
                ("08:55", "A sınavı"), ("09:00", "A sınavı"), ("09:25", "B sınavı"),
                ("09:30", "B sınavı"), ("09:40", "A sınavı"), ("10:10", "B sınavı"),
            ],
            announcements,
        )

    def test_identical_announcements_are_deduplicated_first_seen_wins(self) -> None:
        twin = replace(self.morning, name="A sınavı (kopya)")
        resolution = self._resolve([self.morning, twin])
        ids = [event.event_id for event in resolution.events]
        self.assertEqual(len(ids), len(set(ids)))
        exam_events_only = [event for event in resolution.events if event.sound_id in EXAM_SOUNDS]
        self.assertEqual(3, len(exam_events_only))
        self.assertEqual({"A sınavı"}, {event.source for event in exam_events_only})


class ExamWindowConflictTests(unittest.TestCase):
    """Kurallar arası sınav penceresi çakışması: yalnız kaydetme yolunda denetlenir."""

    MORNING = ExamPlan((ExamSlot(time(9, 0), 40),))

    def test_conflict_table(self) -> None:
        candidate = _named_exam("Yeni sınav", ExamPlan((ExamSlot(time(9, 30), 40),)))
        table = (
            ("çakışan", [_named_exam("Ortak", self.MORNING)], 1),
            ("çakışmayan", [_named_exam("Ortak", ExamPlan((ExamSlot(time(11, 0), 40),)))], 0),
            # Pencere uçları değerse (09:40 bitiş, 09:40 hazırlık) çakışma sayılır;
            # tek plan içindeki ExamPlan.validate ölçütüyle aynıdır.
            ("uç uca", [_named_exam("Ortak", ExamPlan((ExamSlot(time(8, 55), 45),)))], 1),
            (
                "farklı tarih",
                [_named_exam("Ortak", self.MORNING, date(2026, 11, 9), date(2026, 11, 13))],
                0,
            ),
            (
                "farklı hafta günü",
                [_named_exam("Ortak", ExamPlan((ExamSlot(time(9, 0), 40),), weekdays=(5,)))],
                0,
            ),
            (
                "tarih kesişiyor ama ortak hafta günü yok",
                [_named_exam("Ortak", ExamPlan((ExamSlot(time(9, 0), 40),), weekdays=(4,)), date(2026, 11, 2), date(2026, 11, 3))],
                0,
            ),
            ("devre dışı", [_named_exam("Ortak", self.MORNING, enabled=False)], 0),
            ("plansız eski sınav", [DateRule("Eski", ExceptionKind.EXAM, MONDAY, MONDAY)], 0),
            ("tören", [DateRule("Tören", ExceptionKind.CEREMONY, MONDAY, MONDAY)], 0),
        )
        for label, rules, expected in table:
            with self.subTest(durum=label):
                conflicts = domain.exam_window_conflicts(rules, candidate)
                self.assertEqual(expected, len(conflicts), conflicts)
                for message in conflicts:
                    self.assertIn("“Ortak”", message)
                    self.assertIn("çakışıyor", message)

    def test_message_names_rule_windows_and_first_shared_day(self) -> None:
        candidate = _named_exam("Yeni sınav", ExamPlan((ExamSlot(time(9, 30), 40),)), date(2026, 11, 4), date(2026, 11, 6))
        [message] = domain.exam_window_conflicts([_named_exam("Ortak", self.MORNING)], candidate)
        self.assertIn("09:25–10:10", message)
        self.assertIn("08:55–09:40", message)
        self.assertIn("04.11.2026", message)

    def test_rule_itself_is_excluded_by_name(self) -> None:
        existing = _named_exam("Ortak", self.MORNING)
        edited = replace(existing, exam_plan=ExamPlan((ExamSlot(time(9, 10), 40),)))
        self.assertEqual(1, len(domain.exam_window_conflicts([existing], edited)))
        self.assertEqual([], domain.exam_window_conflicts([existing], edited, exclude_name="Ortak"))
        # Aynı nesne listede olsa da kendisiyle çakışmaz.
        self.assertEqual([], domain.exam_window_conflicts([existing], existing))

    def test_disabled_or_unplanned_candidate_has_no_conflict(self) -> None:
        rules = [_named_exam("Ortak", self.MORNING)]
        self.assertEqual([], domain.exam_window_conflicts(rules, _named_exam("Yeni", self.MORNING, enabled=False)))
        self.assertEqual([], domain.exam_window_conflicts(rules, DateRule("Eski", ExceptionKind.EXAM, MONDAY, MONDAY)))


class ExamDialogSaveConflictTests(unittest.TestCase):
    """ExamDialog._save çakışan planı kaydetmez; pencere açmadan sahte nesneyle sınanır."""

    def _fake(self, plan: ExamPlan, other_rules: list[DateRule]):
        from okul_zili.dialogs import ExamDialog

        saved: list[DateRule] = []
        fake = SimpleNamespace(
            enabled=True,
            _read_plan=lambda: ("Yeni sınav", MONDAY, MONDAY, plan),
            other_rules=tuple(other_rules),
            on_save=saved.append,
            destroyed=False,
        )
        fake.destroy = lambda: setattr(fake, "destroyed", True)
        return ExamDialog, fake, saved

    def test_conflicting_plan_is_refused_with_turkish_error(self) -> None:
        dialog_class, fake, saved = self._fake(
            ExamPlan((ExamSlot(time(9, 30), 40),)), [_named_exam("Ortak", ExamPlan((ExamSlot(time(9, 0), 40),)))]
        )
        from okul_zili import dialogs

        with mock.patch.object(dialogs.messagebox, "showerror") as showerror:
            dialog_class._save(fake)
        self.assertEqual([], saved)
        self.assertFalse(fake.destroyed)
        showerror.assert_called_once()
        title, message = showerror.call_args.args[:2]
        self.assertEqual("Sınav saatleri çakışıyor", title)
        self.assertIn("“Ortak”", message)

    def test_non_conflicting_plan_is_saved(self) -> None:
        dialog_class, fake, saved = self._fake(
            ExamPlan((ExamSlot(time(11, 0), 40),)), [_named_exam("Ortak", ExamPlan((ExamSlot(time(9, 0), 40),)))]
        )
        from okul_zili import dialogs

        with mock.patch.object(dialogs.messagebox, "showerror") as showerror:
            dialog_class._save(fake)
        showerror.assert_not_called()
        self.assertEqual(["Yeni sınav"], [rule.name for rule in saved])
        self.assertTrue(fake.destroyed)


class ExamSoundTests(unittest.TestCase):
    def test_exam_sounds_are_bundled_catalogued_and_defaulted(self) -> None:
        for sound_id in ("sinav_hazirlik", "sinav_basladi", "sinav_bitti"):
            with self.subTest(sound_id=sound_id):
                self.assertIn(sound_id, BUNDLED_SOUND_ASSETS)
                path = bundled_sound_path(sound_id)
                self.assertIsNotNone(path)
                self.assertTrue(path.is_file())  # type: ignore[union-attr]
                self.assertEqual("paket_anons", SOUND_BY_ID[sound_id].source_kind)
                self.assertEqual(f"sesler/{sound_id}.wav", DEFAULT_SOUNDS[sound_id])

    def test_older_config_gets_missing_package_sounds_on_load(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            raw = default_config().to_dict()
            for sound_id in ("sinav_hazirlik", "sinav_basladi", "sinav_bitti"):
                raw["sounds"].pop(sound_id)  # type: ignore[union-attr]
            raw["sounds"]["ogrenci"] = "sesler/ozel-ogrenci.wav"  # type: ignore[index]
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            loaded = ConfigRepository(path).load()
            self.assertEqual("sesler/sinav_bitti.wav", loaded.sounds["sinav_bitti"])
            # Var olan atamaya dokunulmaz.
            self.assertEqual("sesler/ozel-ogrenci.wav", loaded.sounds["ogrenci"])
            self.assertIsNone(ConfigRepository(path).recovery_note)


if __name__ == "__main__":
    unittest.main()
