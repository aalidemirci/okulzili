from __future__ import annotations

import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest


from okul_zili.app import OkulZiliApp
from okul_zili.toolkit import ctk
from okul_zili.ui_theme import (
    DISPLAY_FONT_FAMILY,
    MONO_FONT_FAMILY,
    UI_FONT_FAMILY,
    filter_log_records,
    format_countdown,
    format_elapsed,
    load_appearance,
    operational_banner,
    save_appearance,
)


class UiThemeTests(unittest.TestCase):
    def test_appearance_defaults_to_light(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual("light", load_appearance(Path(directory) / "missing.json"))

    def test_appearance_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arayuz.json"
            save_appearance(path, "dark")
            self.assertEqual("dark", load_appearance(path))
            self.assertEqual(
                {"appearance": "dark"}, json.loads(path.read_text(encoding="utf-8"))
            )

    def test_invalid_saved_appearance_falls_back_to_light(self) -> None:
        for payload in ({}, {"appearance": "system"}, {"appearance": 7}):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "arayuz.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                self.assertEqual("light", load_appearance(path))

    def test_invalid_appearance_cannot_be_saved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                save_appearance(Path(directory) / "arayuz.json", "system")

    def test_dashboard_layout_reflows_for_available_width(self) -> None:
        expectations = (
            (420, (False, 1)),
            (559, (False, 1)),
            (560, (False, 2)),
            (899, (False, 2)),
            (900, (True, 3)),
        )
        for width, expected in expectations:
            with self.subTest(width=width):
                self.assertEqual(expected, OkulZiliApp._dashboard_layout_spec(width))

    def test_every_custom_modal_uses_visibility_safe_lifecycle(self) -> None:
        from okul_zili.dialogs import (
            AcademicCalendarDialog,
            CeremonyDialog,
            CopyScheduleDialog,
            EventEditor,
            ExtraEventsDialog,
            InitialSetupDialog,
            LessonTimesDialog,
            LoginDialog,
            PinDialog,
            ProfileManager,
            RuleEditor,
            SafeModalToplevel,
            ScheduleResetDialog,
            SettingsDialog,
            SoundTestDialog,
        )

        dialogs = (
            AcademicCalendarDialog,
            CeremonyDialog,
            CopyScheduleDialog,
            EventEditor,
            ExtraEventsDialog,
            InitialSetupDialog,
            LessonTimesDialog,
            LoginDialog,
            PinDialog,
            ProfileManager,
            RuleEditor,
            ScheduleResetDialog,
            SettingsDialog,
            SoundTestDialog,
        )
        self.assertEqual((tk.Toplevel,), SafeModalToplevel.__bases__)
        self.assertFalse(issubclass(SafeModalToplevel, ctk.CTkToplevel))
        for dialog in dialogs:
            with self.subTest(dialog=dialog.__name__):
                self.assertTrue(issubclass(dialog, SafeModalToplevel))

    def test_platform_font_families_are_non_empty(self) -> None:
        for family in (UI_FONT_FAMILY, DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY):
            self.assertIsInstance(family, str)
            self.assertTrue(family.strip())

    def test_format_elapsed(self) -> None:
        self.assertEqual("", format_elapsed(None))
        self.assertEqual("", format_elapsed(-1))
        self.assertEqual("00:00", format_elapsed(0))
        self.assertEqual("00:09", format_elapsed(9.8))
        self.assertEqual("02:05", format_elapsed(125))

    def test_format_countdown(self) -> None:
        self.assertEqual("şimdi", format_countdown(-5))
        self.assertEqual("şimdi", format_countdown(0))
        self.assertEqual("45 sn sonra", format_countdown(45))
        self.assertEqual("1 dk 00 sn sonra", format_countdown(60))
        self.assertEqual("12 dk 05 sn sonra", format_countdown(725))
        self.assertEqual("1 sa sonra", format_countdown(3600))
        self.assertEqual("2 sa 15 dk sonra", format_countdown(2 * 3600 + 15 * 60 + 20))

    def test_operational_banner_states_and_priority(self) -> None:
        self.assertIsNone(operational_banner(paused=False, muted=False))

        paused = operational_banner(paused=True, muted=False)
        assert paused is not None
        self.assertEqual("critical", paused.tone)
        self.assertTrue(paused.show_resume)
        self.assertFalse(paused.show_unmute)
        self.assertFalse(paused.show_stop)
        self.assertIn("DURAKLATILDI", paused.badge_text)

        muted = operational_banner(paused=False, muted=True)
        assert muted is not None
        self.assertEqual("warning", muted.tone)
        self.assertFalse(muted.show_resume)
        self.assertTrue(muted.show_unmute)
        self.assertFalse(muted.show_stop)

        both = operational_banner(
            paused=True,
            muted=True,
            playing_label="İstiklal Marşı",
            playing_elapsed_seconds=12,
        )
        assert both is not None
        self.assertEqual("critical", both.tone)
        self.assertTrue(both.show_resume)
        self.assertTrue(both.show_unmute)
        self.assertFalse(both.show_stop)

        playing = operational_banner(
            paused=False,
            muted=False,
            playing_label="İstiklal Marşı",
            playing_elapsed_seconds=65,
            recess_music_active=True,
        )
        assert playing is not None
        self.assertEqual("playing", playing.tone)
        self.assertTrue(playing.show_stop)
        self.assertIn("İstiklal Marşı", playing.message)
        self.assertIn("01:05", playing.message)

        recess = operational_banner(
            paused=False,
            muted=False,
            recess_music_active=True,
        )
        assert recess is not None
        self.assertEqual("playing", recess.tone)
        self.assertTrue(recess.show_stop)
        self.assertIn("Teneffüs", recess.message)

    def test_filter_log_records_by_category_and_query(self) -> None:
        # Kayıtlar günlükte gerçekten yazılan alanlarla kurulur: hizmet
        # katmanı her eylemi olay="eylem" ile, kaynağı "kaynak" alanıyla yazar.
        records = [
            ("bilgi", "zil_caldi", "", "08:30:00  [bilgi]  1. Ders zili çaldı"),
            ("uyarı", "zaman_sapma", "", "09:00:00  [uyarı]  Sistem saati sapması"),
            ("kritik", "ses_hatasi", "", "09:15:00  [kritik]  Ses dosyası okunamadı"),
            ("bilgi", "eylem", "192.168.1.20", "09:20:00  [bilgi]  Panelden ziller duraklatıldı"),
            ("bilgi", "eylem", "yerel", "09:25:00  [bilgi]  Ziller sürdürüldü"),
            ("bilgi", "panel_giris", "127.0.0.1", "09:30:00  [bilgi]  Panel girişi"),
        ]
        self.assertEqual(6, len(filter_log_records(records)))
        self.assertEqual(
            [records[2][3]],
            filter_log_records(records, category="kritik"),
        )
        self.assertEqual(
            [records[1][3], records[2][3]],
            filter_log_records(records, category="uyari"),
        )
        self.assertEqual(
            [records[3][3], records[5][3]],
            filter_log_records(records, category="panel"),
        )
        self.assertEqual(
            [records[3][3]],
            filter_log_records(records, category="panel", query="DURAKLAT"),
        )
        self.assertEqual(
            [records[0][3]],
            filter_log_records(records, category="tumu", query="  ders zili "),
        )

    def test_panel_filter_excludes_local_actions(self) -> None:
        # Bu bilgisayardaki pencere ve tepsiden yapılan eylem (kaynak="yerel")
        # panel eylemi sayılmaz; kaynağı olmayan eski kayıtlar da sayılmaz.
        records = [
            ("bilgi", "eylem", "yerel", "yerel duraklatma"),
            ("bilgi", "eylem", "", "kaynaksız eylem"),
            ("bilgi", "eylem", "127.0.0.1", "bu bilgisayarın tarayıcısından panel eylemi"),
        ]
        self.assertEqual(
            ["bu bilgisayarın tarayıcısından panel eylemi"],
            filter_log_records(records, category="panel"),
        )
        from okul_zili.audit_trail import LOCAL_ORIGIN
        from okul_zili.ui_theme import LOCAL_ACTION_ORIGIN

        self.assertEqual(LOCAL_ORIGIN, LOCAL_ACTION_ORIGIN)

    def test_banner_texts_cover_all_planned_broadcasts(self) -> None:
        # Duraklatma ve sessize alma yalnız ders zillerini değil planlı anons
        # ve törenleri de durdurur; metin bunu söylemelidir.
        for paused, muted in ((True, False), (False, True), (True, True)):
            with self.subTest(paused=paused, muted=muted):
                banner = operational_banner(paused=paused, muted=muted)
                assert banner is not None
                self.assertIn("anons", banner.message)
                self.assertIn("tören", banner.message)
                self.assertNotIn("ders zilleri", banner.message)

if __name__ == "__main__":
    unittest.main()
