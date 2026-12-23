from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, time
from pathlib import Path
import tempfile
import unittest

from okul_zili.academic_defaults import academic_calendar_template
from okul_zili.calendar_engine import CalendarEngine
from okul_zili.defaults import default_config
from okul_zili.domain import DateRule, EventSpec, EventType, ExceptionKind
from okul_zili.preflight import PreflightService
from tests.helpers import MockAudioBackend, write_wave


class PreflightTests(unittest.TestCase):
    def test_missing_sounds_are_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            results = PreflightService(config, CalendarEngine(config), MockAudioBackend(), root, root).run()
            sound_results = [item for item in results if item.key.startswith("sound:")]
            self.assertTrue(sound_results)
            self.assertTrue(all(item.level == "kritik" for item in sound_results))

    def test_available_device_and_files_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / relative)
            results = PreflightService(config, CalendarEngine(config), MockAudioBackend(), root, root).run()
            indexed = {item.key: item for item in results}
            self.assertEqual("iyi", indexed["device"].level)
            self.assertTrue(all(item.level == "iyi" for key, item in indexed.items() if key.startswith("sound:")))

    def test_unknown_timezone_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = replace(default_config(), timezone="Yanlis/Bolge")
            results = PreflightService(config, CalendarEngine(config), MockAudioBackend(), root, root).run()
            clock = next(item for item in results if item.key == "clock")
            self.assertEqual("kritik", clock.level)

    def test_missing_tomorrow_ceremony_file_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            today = date(2026, 10, 28)
            tomorrow = today + timedelta(days=1)
            ceremony = EventSpec(time(9, 0), EventType.CEREMONY, "Bayram töreni", "toren-sesi")
            rule = DateRule("Tören", ExceptionKind.DATE_SCHEDULE, tomorrow, tomorrow, (ceremony,))
            config = replace(
                default_config(),
                sounds={"toren-sesi": "sesler/eksik.wav"},
                date_rules=[rule],
            )
            results = PreflightService(config, CalendarEngine(config), MockAudioBackend(), root, root).run(today)
            check = next(item for item in results if item.key == "tomorrow_ceremony")
            self.assertEqual("kritik", check.level)
            self.assertIn("Bayram töreni", check.detail)

    def test_today_schedule_next_bell_and_storage_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            results = PreflightService(
                config, CalendarEngine(config), MockAudioBackend(), root, root
            ).run(
                today=date(2026, 9, 7),
                now=datetime(2026, 9, 7, 8, 0),
            )
            indexed = {item.key: item for item in results}
            self.assertIn("24 olay", indexed["today_schedule"].detail)
            self.assertIn("08:18", indexed["next_bell"].detail)
            self.assertEqual("iyi", indexed["disk"].level)

    def test_unwritable_storage_target_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blocked = root / "dosya"
            blocked.write_text("klasör değil", encoding="utf-8")
            config = default_config()
            results = PreflightService(
                config, CalendarEngine(config), MockAudioBackend(), root, blocked
            ).run(today=date(2026, 9, 7))
            disk = next(item for item in results if item.key == "disk")
            self.assertEqual("kritik", disk.level)

    def test_separate_announcement_device_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = replace(default_config(), announcement_device="anons-karti")
            results = PreflightService(
                config,
                CalendarEngine(config),
                MockAudioBackend(available_devices={"varsayilan"}),
                root,
                root,
            ).run(today=date(2026, 9, 7))
            check = next(item for item in results if item.key == "announcement_device")
            self.assertEqual("kritik", check.level)


class PanelCheckTests(unittest.TestCase):
    """Faz 10: yerel panelin sistem kontrolü satırı."""

    def test_panel_line_mirrors_controller_state(self) -> None:
        from okul_zili.panel_control import PanelState
        from okul_zili.preflight import panel_check

        cases = (
            ("calisiyor", "iyi", True, "Yerel panel AÇIK: http://127.0.0.1:8765 — yalnız bu bilgisayardan erişilir."),
            ("kapali", "iyi", False, "Yerel panel kapalı; uygulama hiçbir gelen bağlantıyı kabul etmiyor."),
            ("baslatilamadi", "uyarı", False, "Yerel panel başlatılamadı: Kapı 8765 kullanımda."),
            ("ayar_okunamadi", "kritik", False, "Yerel panel kapalı. Panel ayar dosyası okunamadı."),
        )
        for code, level, running, detail in cases:
            with self.subTest(durum=code):
                state = PanelState(code, level, running, enabled=running, has_password=running, port=8765, url=None, detail=detail)
                check = panel_check(state)
                self.assertEqual(("panel", level, "Yerel panel", detail), (check.key, check.level, check.title, check.detail))

    def test_unknown_state_is_a_warning_not_a_crash(self) -> None:
        from okul_zili.preflight import panel_check

        for broken in (None, object(), type("D", (), {"level": "tamam", "detail": "x"})(), type("D", (), {"level": "iyi", "detail": ""})()):
            with self.subTest(durum=repr(broken)):
                check = panel_check(broken)
                self.assertEqual("uyarı", check.level)
                self.assertEqual("panel", check.key)

    def test_preflight_module_does_not_import_the_server(self) -> None:
        source = (Path(__file__).resolve().parents[1] / "src" / "okul_zili" / "preflight.py").read_text(encoding="utf-8")
        self.assertNotIn("remote_panel", source)
        # Ön kontrol güvenlik duvarını kendisi sorgulamaz/değiştirmez.
        for forbidden in ("subprocess", "import firewall", "from .firewall", "from . import firewall"):
            self.assertNotIn(forbidden, source)


class FirewallCheckTests(unittest.TestCase):
    """Faz 11 (K7): panelin güvenlik duvarı satırı."""

    def _state(self, *, network: bool, port: int = 8765):
        from okul_zili.panel_control import PanelState

        scope = "yerel_ag" if network else "bu_bilgisayar"
        return PanelState(
            "calisiyor", "iyi", True, enabled=True, has_password=True, port=port,
            url=f"http://127.0.0.1:{port}", detail="x", scope=scope, effective_scope=scope,
            bind_address="192.168.1.10" if network else "",
        )

    def _status(self, state: str, **fields: object):
        from okul_zili.firewall import RuleState, RuleStatus

        return RuleStatus(RuleState(state), f"Kural durumu: {state}.", **fields)  # type: ignore[arg-type]

    def test_rows_for_every_combination_on_windows(self) -> None:
        from okul_zili.panel_control import firewall_view
        from okul_zili.preflight import firewall_check

        exact = dict(port=8765, local_subnet_only=True, public_profile=False, rule_count=1)
        cases = (
            # (panel ağa açık mı, kural durumu, beklenen düzey ya da None, metinde geçmesi gereken)
            # Kural yokken ağ dinleyicisi açılmaz; satır "açık" demez, ne yapılacağını söyler.
            (True, self._status("yok"), "uyarı", "ama güvenlik duvarı kuralı yok; kural kurulana kadar ağ paneli açılmaz"),
            (True, self._status("bilinmiyor"), "uyarı", "Panel okul ağına açılacak şekilde ayarlı"),
            (True, None, "uyarı", "henüz okunmadı"),
            (True, self._status("var", **exact), "iyi", "Kural durumu: var."),
            (True, self._status("var", **{**exact, "port": 9000}), "uyarı", "başka bir kapı"),
            (True, self._status("var", **{**exact, "public_profile": True}), "uyarı", "Kural durumu"),
            (True, self._status("var", **{**exact, "local_subnet_only": False}), "uyarı", "Kural durumu"),
            (True, self._status("var", **{**exact, "rule_count": 2}), "uyarı", "Kural durumu"),
            (False, self._status("var", **exact), "uyarı", "kuralı duruyor ama panel okul ağına açık değil"),
            (False, self._status("yok"), None, ""),
            (False, self._status("bilinmiyor"), None, ""),
            (False, None, None, ""),
        )
        for network, status, level, needle in cases:
            with self.subTest(ag=network, kural=getattr(getattr(status, "state", None), "value", None), ayrinti=needle):
                view = firewall_view(self._state(network=network), status, supported=True)
                check = firewall_check(view)
                if level is None:
                    self.assertIsNone(check)
                    continue
                self.assertEqual(("panel_firewall", level, "Panel güvenlik duvarı"), (check.key, check.level, check.title))
                self.assertIn(needle, check.detail)

    def test_row_tells_whether_the_network_listener_is_really_open(self) -> None:
        from okul_zili.panel_control import firewall_view
        from okul_zili.preflight import firewall_check

        exact = dict(port=8765, local_subnet_only=True, public_profile=False, rule_count=1)
        listening = replace(self._state(network=True), network_code="dinliyor")
        missing_address = replace(self._state(network=True), network_code="adres_yok")
        unknown = self._status("bilinmiyor")
        self.assertIn("Panel okul ağına açık;", firewall_view(listening, unknown, supported=True).text)
        text = firewall_view(missing_address, unknown, supported=True).text
        self.assertIn("şu anda ağda dinlemiyor", text)
        self.assertNotIn("Panel okul ağına açık;", text)
        # Kural uygun ama ağ paneli başka nedenle (adres) açılamadı: kart bunu söyler.
        fine = firewall_view(missing_address, self._status("var", **exact), supported=True)
        self.assertEqual("uygun", fine.code)
        self.assertIn("başka bir nedenle açılamadı", fine.text)
        # Devre dışı bırakılmış / engelleyen kural "uygun" değildir.
        broken = firewall_view(listening, self._status("var", **exact, usable=False), supported=True)
        self.assertEqual(("kural_farkli", "uyarı"), (broken.code, broken.level))
        self.assertNotIn("başka bir kapı", broken.text)
        # Arka plan sorgusu sürerken satır gösterilmez.
        from okul_zili.panel_control import FirewallView

        self.assertIsNone(firewall_check(FirewallView("denetleniyor", "iyi", "…", True)))

    def test_linux_row_points_to_the_instructions_and_never_warns(self) -> None:
        from okul_zili.panel_control import firewall_view
        from okul_zili.preflight import firewall_check
        from okul_zili.remote_access import LocalInterface

        view = firewall_view(
            self._state(network=True), None, supported=False,
            interfaces=(LocalInterface("192.168.1.10", 24),),
        )
        check = firewall_check(view)
        self.assertEqual("iyi", check.level)
        self.assertIn("Yönergeyi göster", check.detail)
        self.assertIn("sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp", view.instructions)
        self.assertFalse(view.can_install or view.can_remove)
        self.assertIsNone(firewall_check(firewall_view(self._state(network=False), None, supported=False)))

    def test_broken_view_is_a_warning_not_a_crash(self) -> None:
        from okul_zili.preflight import firewall_check

        for broken in (None, object(), type("G", (), {"code": "x", "level": "tamam", "text": "y"})()):
            with self.subTest(gorunum=repr(broken)):
                check = firewall_check(broken)
                self.assertEqual(("panel_firewall", "uyarı"), (check.key, check.level))


class ReligiousHolidayCheckTests(unittest.TestCase):
    def _level(self, **changes: object) -> tuple[str, str]:
        calendar = replace(academic_calendar_template(2026), **changes)
        config = replace(default_config(), academic_calendar=calendar)
        root = Path(".")
        result = PreflightService(config, CalendarEngine(config), MockAudioBackend(), root, root)._academic_calendar_check(date(2026, 10, 1))
        return result.level, result.detail

    def test_missing_dates_warn_because_bells_would_ring(self) -> None:
        level, message = self._level(ramadan_start=None, ramadan_end=None)
        self.assertEqual("uyarı", level)
        self.assertIn("Ramazan Bayramı", message)
        self.assertNotIn("Kurban", message)

    def test_complete_calendar_is_fine(self) -> None:
        self.assertEqual("iyi", self._level()[0])


if __name__ == "__main__":
    unittest.main()
