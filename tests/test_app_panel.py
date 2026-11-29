"""Faz 10 tümleşimi: panel denetleyicisi (Tk'siz) ve app.py bağlantılarının kaynak denetimi.

Gerçek soket yalnız 127.0.0.1 üzerinde, boş kapıda ve her çağrıda zaman
aşımıyla kullanılır; ses çalınmaz (sahte arka uç), eşgüdüm için uyku yoktur.
"""

from __future__ import annotations

import ast
import http.client
import json
import logging
from pathlib import Path
import socket
import tempfile
import threading
import unittest

from okul_zili.panel_control import (
    CODE_DISABLED,
    CODE_NO_PASSWORD,
    CODE_REJECTED,
    CODE_RUNNING,
    CODE_START_FAILED,
    ALARM_CLIENT,
    ALARM_GLOBAL,
    ALARM_SUSTAINED,
    SUSTAINED_ALARM_MESSAGE,
    CLIENT_ALARM_MESSAGE,
    CODE_UNREADABLE,
    GLOBAL_ALARM_MESSAGE,
    PanelController,
)
from okul_zili.preflight import panel_check
from okul_zili.remote_access import FILE_NAME, RemoteAccessError, RemoteAccessRepository
from okul_zili.scheduler import SchedulerNotice
from tests.test_services import ServiceTestCase, local


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "okul_zili" / "app.py"
TIMEOUT = 5.0
PASSWORD = "mavi-kalem-defter-42"


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class FakeSessions:
    def __init__(self) -> None:
        self.invalidated = 0

    def invalidate_all(self) -> int:
        self.invalidated += 1
        return 0


class FakeThrottle:
    def __init__(self) -> None:
        self.alarm = False
        self.client_alarm = False
        self.sustained_alarm = False
        self.resets = 0

    def take_sustained_alarm(self) -> bool:
        taken, self.sustained_alarm = self.sustained_alarm, False
        return taken

    def take_global_alarm(self) -> bool:
        taken, self.alarm = self.alarm, False
        return taken

    def take_client_alarm(self) -> bool:
        taken, self.client_alarm = self.client_alarm, False
        return taken

    def reset(self) -> None:
        self.resets += 1


class FakeServer:
    """PanelServer'ın denetleyicinin kullandığı yüzü; soket açmaz."""

    def __init__(self, port: int, *, start_result: bool = True, error: str | None = None) -> None:
        self.port = port
        self._start_result = start_result
        self.last_error = error
        self.is_running = False
        self.start_calls = 0
        self.stop_calls = 0
        self.sessions = FakeSessions()
        self.throttle = FakeThrottle()

    @property
    def url(self) -> str | None:
        return f"http://127.0.0.1:{self.port}" if self.is_running else None

    def start(self) -> bool:
        self.start_calls += 1
        self.is_running = self._start_result
        return self._start_result

    def stop(self) -> None:
        self.stop_calls += 1
        self.is_running = False


class ControllerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name)
        self.handler = _ListHandler()
        self.logger = logging.Logger(f"panel-denetleyici-{id(self)}")
        self.logger.addHandler(self.handler)
        self.notices: list[SchedulerNotice] = []
        self.servers: list[FakeServer] = []
        self.start_result = True
        self.start_error: str | None = None
        self.factory_error: Exception | None = None

    def factory(self, service: object, repository: object, logger: object, port: int) -> FakeServer:
        if self.factory_error is not None:
            raise self.factory_error
        server = FakeServer(port, start_result=self.start_result, error=self.start_error)
        self.servers.append(server)
        return server

    def controller(self, **kwargs: object) -> PanelController:
        created = PanelController(
            None,
            self.data_dir,
            self.logger,
            notify=self.notices.append,
            server_factory=kwargs.pop("server_factory", self.factory),  # type: ignore[arg-type]
            **kwargs,  # type: ignore[arg-type]
        )
        self.addCleanup(created.stop)
        return created

    def configured(self) -> PanelController:
        """Parolası tanımlı ve açık ayarlı dosyayı önceden yazar (açılış senaryosu)."""
        repository = RemoteAccessRepository.for_data_dir(self.data_dir)
        repository.set_password(PASSWORD)
        repository.set_enabled(True)
        return self.controller()

    def write_settings(self, **overrides: object) -> None:
        payload: dict[str, object] = {
            "schema_version": 1,
            "enabled": True,
            "port": 8765,
            "bind_host": "127.0.0.1",
            "password": {"salt": "", "password_hash": "", "iterations": 310000},
            "password_changed_at": "",
        }
        payload.update(overrides)
        (self.data_dir / FILE_NAME).write_text(json.dumps(payload), encoding="utf-8")

    def records(self, event: str) -> list[dict[str, object]]:
        return [item for item in (json.loads(line) for line in self.handler.lines) if item["olay"] == event]


class StartupTests(ControllerTestCase):
    def test_default_install_keeps_the_panel_off_without_any_notice(self) -> None:
        controller = self.controller()
        state = controller.start_if_enabled()
        self.assertEqual(CODE_DISABLED, state.code)
        self.assertEqual("iyi", state.level)
        self.assertFalse(state.running)
        self.assertFalse(controller.is_running)
        self.assertIsNone(state.url)
        self.assertEqual([], self.servers)
        self.assertEqual([], self.notices)
        # Kapalı panel ayar dosyası da üretmez.
        self.assertFalse((self.data_dir / FILE_NAME).exists())
        self.assertEqual("iyi", panel_check(state).level)

    def test_enabled_with_password_starts_the_server(self) -> None:
        controller = self.configured()
        state = controller.start_if_enabled()
        self.assertEqual(CODE_RUNNING, state.code)
        self.assertTrue(state.running)
        self.assertTrue(controller.is_running)
        self.assertEqual("http://127.0.0.1:8765", state.url)
        self.assertEqual(8765, state.port)
        self.assertEqual(1, len(self.servers))
        self.assertEqual(1, self.servers[0].start_calls)
        self.assertEqual([], self.notices)
        check = panel_check(state)
        self.assertEqual("iyi", check.level)
        self.assertIn("AÇIK", check.detail)
        self.assertIn("yalnız bu bilgisayardan", check.detail)

    def test_enabled_without_password_stays_off_with_a_note(self) -> None:
        self.write_settings()
        controller = self.controller()
        state = controller.start_if_enabled()
        self.assertFalse(state.running)
        self.assertEqual(CODE_REJECTED, state.code)
        self.assertEqual("uyarı", state.level)
        self.assertIn("parola", state.detail)
        self.assertEqual([], self.servers)
        self.assertEqual(["uyarı"], [notice.level for notice in self.notices])
        self.assertIn("Yerel panel kapalı", self.notices[0].message)

    def test_foreign_bind_address_stays_off_and_keeps_the_password(self) -> None:
        repository = RemoteAccessRepository.for_data_dir(self.data_dir)
        repository.set_password(PASSWORD)
        repository.set_enabled(True)
        raw = json.loads((self.data_dir / FILE_NAME).read_text(encoding="utf-8"))
        raw["bind_host"] = "0.0.0.0"
        (self.data_dir / FILE_NAME).write_text(json.dumps(raw), encoding="utf-8")
        controller = self.controller()
        state = controller.start_if_enabled()
        self.assertFalse(state.running)
        self.assertEqual(CODE_REJECTED, state.code)
        self.assertTrue(state.has_password)
        self.assertEqual([], self.servers)

    def test_unreadable_settings_keep_the_panel_off_with_a_critical_note(self) -> None:
        for label, content in (
            ("bozuk_json", b"{ bozuk"),
            ("ikili", bytes(range(256))),
            ("bos", b""),
            ("bilinmeyen_surum", json.dumps({"schema_version": 2, "enabled": True}).encode("utf-8")),
        ):
            with self.subTest(dosya=label):
                self.notices.clear()
                self.servers.clear()
                for leftover in self.data_dir.glob(FILE_NAME + "*"):
                    leftover.unlink()
                (self.data_dir / FILE_NAME).write_bytes(content)
                controller = self.controller()
                state = controller.start_if_enabled()
                self.assertFalse(state.running)
                self.assertEqual(CODE_UNREADABLE, state.code)
                self.assertEqual("kritik", state.level)
                self.assertFalse(state.enabled)
                self.assertEqual([], self.servers)
                self.assertEqual(["kritik"], [notice.level for notice in self.notices])
                self.assertEqual("kritik", panel_check(state).level)
                # Bozuk dosya kenara alınır; içerik bildirime yansımaz.
                self.assertTrue(list(self.data_dir.glob(FILE_NAME + ".bozuk-*")))
                self.assertNotIn("{ bozuk", self.notices[0].message)

    def test_start_failure_is_a_warning_and_never_raises(self) -> None:
        self.start_result = False
        self.start_error = "Kapı 8765 kullanımda."
        controller = self.configured()
        state = controller.start_if_enabled()
        self.assertFalse(state.running)
        self.assertEqual(CODE_START_FAILED, state.code)
        self.assertEqual("uyarı", state.level)
        self.assertIn("Kapı 8765 kullanımda.", state.detail)
        self.assertIn("Ziller etkilenmez", state.detail)
        self.assertEqual(["uyarı"], [notice.level for notice in self.notices])
        # Başarısız sunucu nesnesi bırakılır; ayar açık kalır ki yönetici kapıyı değiştirebilsin.
        self.assertEqual(1, self.servers[0].stop_calls)
        self.assertTrue(state.enabled)

    def test_factory_exception_is_contained(self) -> None:
        self.factory_error = RuntimeError("gizli ayrıntı C:/yol")
        controller = self.configured()
        state = controller.start_if_enabled()
        self.assertEqual(CODE_START_FAILED, state.code)
        self.assertIn("RuntimeError", state.detail)
        self.assertNotIn("gizli ayrıntı", state.detail)
        self.assertNotIn("gizli ayrıntı", "\n".join(self.handler.lines))
        # Sorun giderilince yeniden başlatılabilir.
        self.factory_error = None
        self.assertTrue(controller.start_if_enabled().running)

    def test_double_start_and_double_stop_are_idempotent(self) -> None:
        controller = self.configured()
        self.assertTrue(controller.start_if_enabled().running)
        self.assertTrue(controller.start_if_enabled().running)
        self.assertEqual(1, len(self.servers))
        self.assertEqual(1, self.servers[0].start_calls)
        controller.stop()
        controller.stop()
        self.assertEqual(1, self.servers[0].stop_calls)
        self.assertFalse(controller.is_running)
        # Durdurma ayarı değiştirmez: sonraki açılışta yine başlar.
        self.assertTrue(controller.repository.panel_enabled)
        self.assertTrue(controller.start_if_enabled().running)
        self.assertEqual(2, len(self.servers))

    def test_concurrent_startup_creates_a_single_server(self) -> None:
        controller = self.configured()
        barrier = threading.Barrier(8)
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                barrier.wait(timeout=TIMEOUT)
                controller.start_if_enabled()
                controller.state()
            except BaseException as exc:  # pragma: no cover - hata yolunu raporlar
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=TIMEOUT)
            self.assertFalse(thread.is_alive())
        self.assertEqual([], errors)
        self.assertEqual(1, len(self.servers))


class SettingsTests(ControllerTestCase):
    def test_enable_requires_a_password_first(self) -> None:
        controller = self.controller()
        with self.assertRaises(ValueError):
            controller.set_enabled(True)
        self.assertEqual([], self.servers)
        self.assertEqual(CODE_DISABLED, controller.state().code)

    def test_password_then_enable_starts_and_disable_stops(self) -> None:
        controller = self.controller()
        state = controller.set_password(PASSWORD)
        self.assertFalse(state.running)
        self.assertTrue(state.has_password)
        state = controller.set_enabled(True)
        self.assertTrue(state.running)
        server = self.servers[0]
        state = controller.set_enabled(False)
        self.assertFalse(state.running)
        self.assertEqual(CODE_DISABLED, state.code)
        self.assertEqual(1, server.stop_calls)
        self.assertFalse(controller.repository.settings.enabled)
        # Yeniden yüklenen depo da kapalıdır; parola korunur.
        reloaded = RemoteAccessRepository.for_data_dir(self.data_dir)
        self.assertFalse(reloaded.panel_enabled)
        self.assertTrue(reloaded.has_password())
        # Yinelenen kapatma zararsızdır.
        self.assertFalse(controller.set_enabled(False).running)
        self.assertEqual(1, server.stop_calls)
        self.assertEqual([True, False, False], [item["etkin"] for item in self.records("panel_ayari")])

    def test_password_change_closes_open_sessions_and_is_never_logged(self) -> None:
        controller = self.configured()
        controller.start_if_enabled()
        server = self.servers[0]
        controller.set_password("yeni-parola-defne-73")
        self.assertEqual(1, server.sessions.invalidated)
        self.assertTrue(controller.is_running)
        self.assertEqual(1, len(self.servers))
        self.assertTrue(controller.repository.verify_password("yeni-parola-defne-73"))
        self.assertFalse(controller.repository.verify_password(PASSWORD))
        logged = "\n".join(self.handler.lines)
        self.assertNotIn("yeni-parola-defne-73", logged)
        self.assertNotIn(PASSWORD, logged)
        self.assertEqual(1, len(self.records("panel_parolasi_degisti")))

    def test_rejected_password_changes_nothing(self) -> None:
        controller = self.configured()
        controller.start_if_enabled()
        server = self.servers[0]
        for bad, predicate in (
            ("kisa", None),
            ("1234567890123", None),
            ("pin-ile-ayni-parola", lambda candidate: True),
        ):
            with self.subTest(parola=bad):
                with self.assertRaises(ValueError):
                    controller.set_password(bad, predicate)
        self.assertEqual(0, server.sessions.invalidated)
        self.assertTrue(controller.repository.verify_password(PASSWORD))
        self.assertTrue(controller.is_running)
        self.assertEqual([], self.records("panel_parolasi_degisti"))

    def test_port_change_restarts_on_the_new_port(self) -> None:
        controller = self.configured()
        controller.start_if_enabled()
        state = controller.set_port(9090)
        self.assertTrue(state.running)
        self.assertEqual(9090, state.port)
        self.assertEqual([8765, 9090], [server.port for server in self.servers])
        self.assertEqual(1, self.servers[0].stop_calls)
        self.assertEqual("http://127.0.0.1:9090", state.url)
        for bad in (80, 0, 70000, True, "8765"):
            with self.subTest(kapi=bad):
                with self.assertRaises(ValueError):
                    controller.set_port(bad)  # type: ignore[arg-type]
        self.assertEqual(2, len(self.servers))
        self.assertTrue(controller.is_running)

    def test_port_change_while_disabled_does_not_start(self) -> None:
        controller = self.controller()
        state = controller.set_port(9091)
        self.assertFalse(state.running)
        self.assertEqual(9091, state.port)
        self.assertEqual([], self.servers)

    def test_write_failure_leaves_state_unchanged(self) -> None:
        controller = self.configured()
        controller.start_if_enabled()
        blocked = self.data_dir / "dosya"
        blocked.write_text("klasör değil", encoding="utf-8")
        controller.repository.path = blocked / FILE_NAME
        with self.assertRaises(RemoteAccessError):
            controller.set_enabled(False)
        self.assertTrue(controller.is_running)
        self.assertTrue(controller.repository.settings.enabled)

    def test_dead_server_is_reported_and_can_be_restarted(self) -> None:
        controller = self.configured()
        controller.start_if_enabled()
        self.servers[0].is_running = False  # sunucu iş parçacığı öldü
        state = controller.state()
        self.assertFalse(state.running)
        self.assertEqual(CODE_START_FAILED, state.code)
        self.assertTrue(controller.start_if_enabled().running)
        self.assertEqual(2, len(self.servers))

    def test_global_alarm_is_reported_once(self) -> None:
        controller = self.configured()
        self.assertFalse(controller.take_alarm())
        controller.start_if_enabled()
        self.assertFalse(controller.take_alarm())
        self.servers[0].throttle.alarm = True
        self.assertTrue(controller.take_alarm())
        self.assertFalse(controller.take_alarm())
        self.assertIn("5 dakika", GLOBAL_ALARM_MESSAGE)
        self.assertIn("Zil motoru etkilenmedi", GLOBAL_ALARM_MESSAGE)

    def test_alarm_kind_distinguishes_single_address_from_global_lock(self) -> None:
        controller = self.configured()
        self.assertIsNone(controller.take_alarm_kind())
        controller.start_if_enabled()
        throttle = self.servers[0].throttle
        self.assertIsNone(controller.take_alarm_kind())
        throttle.client_alarm = True
        self.assertEqual(ALARM_CLIENT, controller.take_alarm_kind())
        self.assertIsNone(controller.take_alarm_kind())
        throttle.alarm = True
        self.assertEqual(ALARM_GLOBAL, controller.take_alarm_kind())
        # İkisi birden beklemedeyse genel kilit bildirilir, öbürü de tüketilir.
        throttle.alarm = throttle.client_alarm = True
        self.assertEqual(ALARM_GLOBAL, controller.take_alarm_kind())
        self.assertIsNone(controller.take_alarm_kind())
        # 24 saatlik deneme sınırı öbür ikisinden önce bildirilir, hepsi tüketilir.
        throttle.sustained_alarm = throttle.alarm = throttle.client_alarm = True
        self.assertEqual(ALARM_SUSTAINED, controller.take_alarm_kind())
        self.assertIsNone(controller.take_alarm_kind())
        self.assertIn("son 24 saatte", SUSTAINED_ALARM_MESSAGE)
        self.assertIn("Giriş kilidini sıfırla", SUSTAINED_ALARM_MESSAGE)
        self.assertIn("Zil motoru etkilenmedi", SUSTAINED_ALARM_MESSAGE)
        self.assertIn("art arda hatalı parola", CLIENT_ALARM_MESSAGE)
        self.assertIn("Giriş kilidini sıfırla", CLIENT_ALARM_MESSAGE)
        self.assertIn("Zil motoru etkilenmedi", CLIENT_ALARM_MESSAGE)

    def test_login_throttle_reset_needs_a_running_panel_and_is_logged(self) -> None:
        controller = self.configured()
        self.assertFalse(controller.reset_login_throttle())
        controller.start_if_enabled()
        self.assertTrue(controller.reset_login_throttle())
        self.assertEqual(1, self.servers[0].throttle.resets)
        self.assertEqual(1, len(self.records("panel_giris_kilidi_sifirlandi")))
        self.servers[0].is_running = False
        self.assertFalse(controller.reset_login_throttle())
        self.assertEqual(1, self.servers[0].throttle.resets)

    def test_school_name_derived_password_is_refused(self) -> None:
        controller = self.controller(password_context=lambda: ("Yıldıztepe Anadolu Lisesi",))
        for bad in ("yildiztepe2026", "Yıldıztepe-1923", "anadolulisesi1", "YILDIZTEPE!123"):
            with self.subTest(parola=bad):
                with self.assertRaises(ValueError):
                    controller.set_password(bad)
        self.assertFalse(controller.repository.has_password())
        controller.set_password(PASSWORD)
        self.assertTrue(controller.repository.verify_password(PASSWORD))

    def test_broken_password_context_does_not_block_the_password(self) -> None:
        def broken() -> tuple[str, ...]:
            raise RuntimeError("ayar okunamadı")

        controller = self.controller(password_context=broken)
        controller.set_password(PASSWORD)
        self.assertTrue(controller.repository.has_password())

    def test_suggested_password_passes_the_policy(self) -> None:
        controller = self.controller()
        suggestion = controller.suggest_password()
        self.assertNotEqual(suggestion, controller.suggest_password())
        self.assertFalse(controller.set_password(suggestion).running)
        self.assertTrue(controller.repository.verify_password(suggestion))

    def test_enabled_state_without_password_file_is_reported(self) -> None:
        # Bellekteki ayar açık ama parola yoksa (savunma amaçlı dal) panel kapalıdır.
        controller = self.controller()
        self.assertEqual(CODE_DISABLED, controller.state().code)
        self.assertNotEqual(CODE_NO_PASSWORD, controller.state().code)


class RealServerTests(ServiceTestCase):
    """Gerçek PanelServer + gerçek BellService; yalnız 127.0.0.1, zaman aşımlı."""

    def setUp(self) -> None:
        super().setUp()
        self.panel_notices: list[SchedulerNotice] = []
        self.controller = PanelController(self.service, self.root, self.logger, notify=self.panel_notices.append)
        self.addCleanup(self.controller.stop)

    def _free_port(self) -> int:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])
        finally:
            probe.close()

    def _get(self, port: int, path: str, host: str | None = None) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
        try:
            connection.putrequest("GET", path, skip_host=True)
            connection.putheader("Host", host or f"127.0.0.1:{port}")
            connection.endheaders()
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_enable_serves_login_page_and_disable_closes_the_port(self) -> None:
        port = self._free_port()
        self.controller.set_port(port)
        self.controller.set_password(PASSWORD)
        state = self.controller.set_enabled(True)
        self.assertTrue(state.running, state.detail)
        self.assertEqual(f"http://127.0.0.1:{port}", state.url)
        status, body = self._get(port, "/giris")
        self.assertEqual(200, status)
        self.assertIn(b'name="parola"', body)
        status, body = self._get(port, "/giris", host=f"saldirgan.example:{port}")
        self.assertEqual(421, status)
        self.assertEqual(b"", body)
        state = self.controller.set_enabled(False)
        self.assertFalse(state.running)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1.0).close()
        self.assertEqual(1, len(self.records("panel_baslatildi")))
        self.assertEqual(1, len(self.records("panel_durduruldu")))

    def test_busy_port_keeps_panel_off_and_bell_engine_working(self) -> None:
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(blocker.close)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = int(blocker.getsockname()[1])
        self.controller.set_port(port)
        self.controller.set_password(PASSWORD)
        state = self.controller.set_enabled(True)
        self.assertFalse(state.running)
        self.assertEqual(CODE_START_FAILED, state.code)
        self.assertEqual("uyarı", state.level)
        self.assertIn(f"Kapı {port} kullanımda.", state.detail)
        self.assertEqual("uyarı", panel_check(state).level)
        # Açılış yolu da aynı durumu bildirir ve istisna fırlatmaz.
        state = self.controller.start_if_enabled()
        self.assertFalse(state.running)
        self.assertEqual(["uyarı"], [notice.level for notice in self.panel_notices])
        # Zil motoru etkilenmez: zamanlayıcı turu döner, durum okunur, elle zil çalar.
        self.scheduler.tick()
        snapshot = self.service.status()
        self.assertFalse(snapshot.paused)
        played_before = len(self.backend.played())
        result = self.ring_and_wait(local(), "ogrenci")
        self.assertEqual("tamam", result.code)
        self.assertEqual(played_before + 1, len(self.backend.played()))
        # Kapı boşalınca panel açılabilir.
        blocker.close()
        state = self.controller.start_if_enabled()
        self.assertTrue(state.running, state.detail)
        status, _body = self._get(port, "/giris")
        self.assertEqual(200, status)


def _method(tree: ast.Module, class_name: str, method_name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method_name:
                    return item
    raise AssertionError(f"{class_name}.{method_name} bulunamadı.")


def _self_calls(function: ast.AST) -> set[str]:
    """İşlev gövdesindeki ``self.<ad>(...)`` ve ``self.<nesne>.<ad>(...)`` çağrı adları."""
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            target = node.func.value
            if isinstance(target, ast.Name):
                names.add(f"{target.id}.{node.func.attr}")
            elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                names.add(f"{target.value.id}.{target.attr}.{node.func.attr}")
    return names


class AppWiringTests(unittest.TestCase):
    """OkulZiliApp Tk olmadan örneklenemez; bağlantılar kaynak ağacından denetlenir."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = APP.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source, filename=str(APP))

    def test_only_local_admin_can_open_panel_settings(self) -> None:
        function = _method(self.tree, "OkulZiliApp", "_open_panel_settings")
        first = function.body[0]
        # İlk deyim yetki denetimidir: yetkisiz çağrıda pencere hiç kurulmaz.
        self.assertIsInstance(first, ast.If)
        guard = ast.unparse(first.test)  # type: ignore[attr-defined]
        self.assertEqual("not self._require_permission('yapilandir')", guard)
        self.assertIsInstance(first.body[0], ast.Return)  # type: ignore[attr-defined]
        # Panel ayarını değiştiren denetleyici yöntemleri app.py'de başka hiçbir yerden
        # çağrılmaz. Tek istisna (K8): ana penceredeki tek tıkla "Paneli kapat" —
        # yalnız KAPATIR (sabit False) ve o da yönetici yetkisiyle korunur.
        close = _method(self.tree, "OkulZiliApp", "_close_panel_now")
        close_calls = {id(node) for node in ast.walk(close)}
        setters = {
            "set_enabled", "set_port", "set_scope", "set_allowlist", "set_bind_address",
            "record_consent", "configure_network", "firewall_install", "firewall_remove",
        }
        allowed = 0
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                direct = node.func.attr in {"set_password", "clear_password"} or (
                    node.func.attr in setters
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "panel"
                )
                if direct and id(node) in close_calls and node.func.attr == "set_enabled":
                    self.assertEqual(1, len(node.args))
                    self.assertIsInstance(node.args[0], ast.Constant)
                    self.assertIs(False, node.args[0].value)  # type: ignore[attr-defined]
                    allowed += 1
                    continue
                self.assertFalse(direct, f"app.py panel ayarını doğrudan değiştiriyor (satır {node.lineno})")
        self.assertEqual(1, allowed)
        # Ayar değiştiren ana pencere düğmeleri de ilk deyimde yönetici yetkisini doğrular.
        for name in ("_close_panel_now", "_close_panel_sessions", "_export_audit_trail"):
            guard_node = _method(self.tree, "OkulZiliApp", name).body[1]
            self.assertIsInstance(guard_node, ast.If, name)
            self.assertEqual(
                "not self._require_permission('yapilandir')",
                ast.unparse(guard_node.test),  # type: ignore[attr-defined]
                name,
            )
            self.assertIsInstance(guard_node.body[0], ast.Return, name)  # type: ignore[attr-defined]

    def test_panel_starts_at_startup_and_stops_on_every_exit_path(self) -> None:
        init_calls = _self_calls(_method(self.tree, "OkulZiliApp", "__init__"))
        self.assertIn("self._start_panel", init_calls)
        self.assertIn("self.panel.start_if_enabled", _self_calls(_method(self.tree, "OkulZiliApp", "_start_panel")))
        self.assertIn("self.panel.stop", _self_calls(_method(self.tree, "OkulZiliApp", "_stop_panel")))
        self.assertIn("self._stop_panel", _self_calls(_method(self.tree, "OkulZiliApp", "_exit_application")))
        # main(): beklenmeyen hata yolu ve pencereli öz-testlerin kapanışı da paneli durdurur.
        main = next(node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        stops = [
            node
            for node in ast.walk(main)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_stop_panel"
        ]
        self.assertGreaterEqual(len(stops), 3)
        # Başlatma ve durdurma sarmalayıcıları istisna yutar: panel hatası zil motoruna sızmaz.
        for name in ("_start_panel", "_stop_panel"):
            function = _method(self.tree, "OkulZiliApp", name)
            self.assertTrue(any(isinstance(node, ast.Try) for node in function.body), name)

    def test_badge_preflight_and_alarm_are_wired(self) -> None:
        # Rozet metni kapsama göre panel_control.badge_text'ten gelir (K8).
        badge = ast.unparse(_method(self.tree, "OkulZiliApp", "_render_panel_badge"))
        self.assertIn("badge_text(state)", badge)
        self.assertIn("panel_address(state)", badge)
        self.assertIn("format_remote_action(self.audit.last_remote_action())", badge)
        self.assertIn("self.panel_strip.pack", badge)
        dashboard = _self_calls(_method(self.tree, "OkulZiliApp", "_refresh_dashboard"))
        self.assertIn("self._render_panel_badge", dashboard)
        self.assertIn("self._poll_panel_alarm", dashboard)
        preflight = ast.unparse(_method(self.tree, "OkulZiliApp", "_run_preflight_checks"))
        self.assertIn("panel_check(self.panel.state())", preflight)
        alarm = ast.unparse(_method(self.tree, "OkulZiliApp", "_poll_panel_alarm"))
        self.assertIn("'kritik'", alarm)
        # İleti türe göre tek sözlükten seçilir (ağ kilidi / tek cihazın kilidi ayrıdır).
        self.assertIn("ALARM_MESSAGES.get(kind, CLIENT_ALARM_MESSAGE)", alarm)
        self.assertIn("ALARM_SUSTAINED_CLIENT", alarm)
        self.assertIn("ALARM_SUSTAINED", alarm)
        self.assertIn("self.panel.take_alarm_kind()", alarm)
        self.assertIn("panel_giris_uyarisi", alarm)
        dialogs = (ROOT / "src" / "okul_zili" / "dialogs.py").read_text(encoding="utf-8")
        self.assertIn("self.controller.reset_login_throttle()", dialogs)
        self.assertIn("Giriş kilidini sıfırla", dialogs)
        management = ast.unparse(_method(self.tree, "OkulZiliApp", "_open_management_center"))
        self.assertIn("self._open_panel_settings", management)
        self.assertIn("self._export_audit_trail", management)
        self.assertIn("Denetim izini dışa aktar", management)

    def test_phase_11_visibility_audit_and_firewall_are_wired(self) -> None:
        # K8: ilk uzak giriş ve ağ dinleyicisi arızası aynı izleme turunda bildirilir.
        alarm = _self_calls(_method(self.tree, "OkulZiliApp", "_poll_panel_alarm"))
        self.assertIn("self._poll_panel_visibility", alarm)
        visibility = ast.unparse(_method(self.tree, "OkulZiliApp", "_poll_panel_visibility"))
        self.assertIn("self.panel.take_remote_login()", visibility)
        self.assertIn("remote_login_message(event)", visibility)
        self.assertIn("self.tray.notify", visibility)
        self.assertIn("self.panel.take_network_failure()", visibility)
        self.assertIn("'kritik'", visibility)
        # K8: tek tıkla kapatma ve oturumları kapatma düğmeleri şeritte.
        build = ast.unparse(_method(self.tree, "OkulZiliApp", "_build_ui"))
        for needle in ("self._close_panel_now", "self._close_panel_sessions", "self._copy_panel_address", "Paneli kapat", "Oturumları kapat"):
            self.assertIn(needle, build)
        self.assertIn("self.panel.close_all_sessions()", ast.unparse(_method(self.tree, "OkulZiliApp", "_close_panel_sessions")))
        # K9: denetim izi günlükçü kurulduktan SONRA bağlanır; dışa aktarım maskeli yoldan.
        init = _method(self.tree, "OkulZiliApp", "__init__")
        order = [
            ast.unparse(node.func)
            for node in ast.walk(init)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) in ("configure_logging", "AuditTrail", "attach_audit_trail")
        ]
        self.assertEqual({"configure_logging", "AuditTrail", "attach_audit_trail"}, set(order))
        lines = {
            ast.unparse(node.func): node.lineno
            for node in ast.walk(init)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) in ("configure_logging", "attach_audit_trail")
        }
        self.assertLess(lines["configure_logging"], lines["attach_audit_trail"])
        export = ast.unparse(_method(self.tree, "OkulZiliApp", "_export_audit_trail"))
        self.assertIn("self.audit.export(", export)
        self.assertIn("panel_denetim_izi_aktarildi", export)
        # K7: sistem kontrolü satırı ve komut satırı bayrakları.
        preflight = ast.unparse(_method(self.tree, "OkulZiliApp", "_run_preflight_checks"))
        self.assertIn("*self._firewall_checks()", preflight)
        checks = ast.unparse(_method(self.tree, "OkulZiliApp", "_firewall_checks"))
        self.assertIn("self.panel.firewall_relevant()", checks)
        close = ast.unparse(_method(self.tree, "OkulZiliApp", "_close_panel_now"))
        self.assertIn("self.panel.firewall_view(cached_only=True)", close)
        self.assertNotIn("self.panel.firewall_view()", close)
        self.assertIn("translate=audit_export_row", export)
        # Arka plan sorgusu bitince rozet ve sistem kontrolü arayüz iş parçacığında yenilenir.
        source = APP.read_text(encoding="utf-8")
        self.assertIn("self.panel.on_firewall_change = lambda: self._post_to_ui(self._panel_firewall_changed)", source)
        # Arayüz iş parçacığında alt süreç açılmaz: yalnız önbellekteki sonuç.
        self.assertIn("firewall_check(self.panel.firewall_view(cached_only=True))", checks)
        main = next(node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        first = ast.unparse(main.body[0])
        self.assertEqual("firewall_exit = firewall_cli(sys.argv)", first)
        self.assertEqual("firewall_exit is not None", ast.unparse(main.body[1].test))  # type: ignore[attr-defined]

    def test_local_pin_predicate_checks_configured_roles(self) -> None:
        predicate = ast.unparse(_method(self.tree, "OkulZiliApp", "_is_local_pin"))
        self.assertIn("self.auth.verify", predicate)
        self.assertIn("configured_roles", predicate)

    def test_panel_runs_through_the_service_layer_with_the_app_notice_sink(self) -> None:
        init = ast.unparse(_method(self.tree, "OkulZiliApp", "__init__"))
        # ``ast.unparse`` lambda'yı Python sürümüne göre farklı yazar (3.10:
        # ``lambda : …``); bu yüzden çağrı metni değil bağımsız değişkenler sınanır.
        calls = [
            node
            for node in ast.walk(_method(self.tree, "OkulZiliApp", "__init__"))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "PanelController"
        ]
        self.assertEqual(len(calls), 1, init)
        call = calls[0]
        self.assertEqual(
            [ast.unparse(argument) for argument in call.args],
            ["self.service", "self.data_dir", "self.logger"],
        )
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        self.assertEqual(set(keywords), {"notify", "password_context"})
        self.assertEqual(ast.unparse(keywords["notify"]), "self._enqueue_notice")
        context = keywords["password_context"]
        self.assertIsInstance(context, ast.Lambda)
        self.assertEqual(ast.unparse(context.body), "(self.config.school_name,)")

    def test_ui_modules_do_not_touch_the_server_module(self) -> None:
        dialogs = (ROOT / "src" / "okul_zili" / "dialogs.py").read_text(encoding="utf-8")
        self.assertNotIn("remote_panel", dialogs)
        self.assertNotIn("remote_access", dialogs)
        control = (ROOT / "src" / "okul_zili" / "panel_control.py").read_text(encoding="utf-8")
        for forbidden in ("tkinter", "customtkinter", "messagebox", "from .app", "from .dialogs"):
            self.assertNotIn(forbidden, control)


def _logged_event_names() -> tuple[dict[str, set[str]], list[str]]:
    """Paket kaynaklarında günlüğe yazılan sabit olay adları ve sabit olmayan çağrılar."""
    names: dict[str, set[str]] = {}
    dynamic: list[str] = []
    package = ROOT / "src" / "okul_zili"
    for source in sorted(package.rglob("*.py")):
        label = source.relative_to(package).as_posix()
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"), filename=label)):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            called = function.id if isinstance(function, ast.Name) else getattr(function, "attr", "")
            if called == "log_event":
                argument = node.args[1] if len(node.args) > 1 else None
            elif (
                label == "remote_panel.py"
                and called in ("log", "log_security", "write", "_limited")
                and isinstance(function, ast.Attribute)
                and (
                    getattr(function.value, "attr", None) == "_events"
                    or getattr(function.value, "id", None) == "self"
                )
            ):
                index = 1 if called == "_limited" else 0
                argument = node.args[index] if len(node.args) > index else None
            else:
                continue
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                names.setdefault(argument.value, set()).add(label)
            elif not (isinstance(argument, ast.Name) and argument.id == "event"):
                # ``event`` yalnız günlük yardımcılarının iletilen parametresidir.
                dynamic.append(f"{label}:{node.lineno}")
    return names, dynamic


class LogLineTests(unittest.TestCase):
    """Olay günlüğü sayfası: denetim izi ve panel kayıtları Türkçe ve ayrıntılı görünür."""

    STAMP = "2026-11-28T10:00:00+03:00"

    def line(self, **fields: object) -> str:
        from okul_zili.app import format_log_line

        return format_log_line({"zaman": self.STAMP, "seviye": "bilgi", **fields})

    def test_audit_record_shows_who_did_what_with_which_result(self) -> None:
        line = self.line(
            olay="eylem", aktor="panel", rol="nobetci", kaynak="127.0.0.1",
            eylem="zil_cal", ses="ogrenci", sonuc="tamam",
        )
        from okul_zili.sound_catalog import SOUND_BY_ID

        self.assertEqual(
            "28.11.2026 10:00:00  ·  Bilgi  ·  Eylem kaydı: panel (nöbetçi, 127.0.0.1): "
            f"Zil çal — {SOUND_BY_ID['ogrenci'].label} — tamam",
            line,
        )
        refused = self.line(
            olay="eylem", seviye="uyarı", aktor="panel", rol="nobetci", kaynak="127.0.0.1",
            eylem="ses_durdur", ses=None, sonuc="onay_gerekli",
        )
        self.assertTrue(refused.endswith("panel (nöbetçi, 127.0.0.1): Sesi durdur — onay gerekli"), refused)
        self.assertIn("·  Uyarı  ·", refused)
        local_line = self.line(olay="eylem", aktor="Yönetici", rol="yonetici", kaynak="yerel", eylem="ertele", sonuc="olay_yok")
        self.assertTrue(local_line.endswith("Yönetici (yönetici, yerel): Sonraki zili ertele — yaklaşan zil yok"), local_line)

    def test_every_service_action_and_result_code_has_a_turkish_label(self) -> None:
        from okul_zili import services
        from okul_zili.app import LOG_ACTION_LABELS, LOG_RESULT_LABELS

        codes = {value for name, value in vars(services).items() if name.startswith("CODE_")}
        self.assertEqual(set(), codes - set(LOG_RESULT_LABELS))
        tree = ast.parse((ROOT / "src" / "okul_zili" / "services.py").read_text(encoding="utf-8"))
        actions = {
            node.args[1].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "attr", None) == "_run"
            and len(node.args) > 1
            and isinstance(node.args[1], ast.Constant)
        }
        self.assertGreaterEqual(len(actions), 5)
        self.assertEqual(set(), actions - set(LOG_ACTION_LABELS))
        # Bilinmeyen kod ham ama okunur biçimde düşer; istisna çıkmaz.
        odd = self.line(olay="eylem", aktor="panel", eylem="yeni_eylem", sonuc="yeni_sonuc")
        self.assertTrue(odd.endswith("panel: yeni eylem — yeni sonuc"), odd)
        self.assertIn("bilinmiyor", self.line(olay="eylem"))

    def test_panel_login_and_refusal_records_show_result_reason_and_origin(self) -> None:
        self.assertTrue(
            self.line(olay="panel_giris", seviye="uyarı", sonuc="hatali", kaynak="127.0.0.1").endswith(
                "Panel girişi: parola hatalı — 127.0.0.1"
            )
        )
        self.assertTrue(
            self.line(olay="panel_giris", sonuc="tamam", kaynak="127.0.0.1").endswith("Panel girişi: tamam — 127.0.0.1")
        )
        self.assertIn("bekleme süresinde", self.line(olay="panel_giris", sonuc="bekle", kaynak="127.0.0.1"))
        self.assertIn("oturum açılmadı", self.line(olay="panel_giris", sonuc="degisti", kaynak="127.0.0.1"))
        self.assertTrue(self.line(olay="panel_cikis", kaynak="127.0.0.1").endswith("Panel çıkışı: 127.0.0.1"))
        self.assertTrue(
            self.line(olay="panel_istek_reddi", seviye="uyarı", durum=421, neden="host").endswith(
                "Panel isteği reddedildi: geçersiz Host başlığı — HTTP 421"
            )
        )
        self.assertTrue(
            self.line(olay="panel_baglanti_reddi", seviye="uyarı", neden="sinir").endswith(
                "Panel bağlantısı reddedildi: bağlantı sınırı"
            )
        )
        self.assertIn("Deprem", self.line(olay="panel_ses_reddi", ses="tatbikat_deprem", kaynak="127.0.0.1"))
        self.assertIn("tanımsız ses", self.line(olay="panel_ses_reddi", ses=None, kaynak="127.0.0.1"))
        self.assertTrue(
            self.line(olay="panel_gunluk_bastirildi", adet=7, kova="gurultu").endswith(
                "Panel günlük kayıtları seyreltildi: 7 kayıt yazılmadı"
            )
        )
        self.assertTrue(self.line(olay="panel_ayari", etkin=True, kapi=8765).endswith("Yerel panel ayarı: açık — kapı 8765"))
        self.assertTrue(self.line(olay="panel_ayari", etkin=False, kapi=8765).endswith("Yerel panel ayarı: kapalı — kapı 8765"))
        self.assertTrue(self.line(olay="panel_baslatildi", kapi=8765).endswith("Yerel panel başlatıldı: kapı 8765"))
        self.assertTrue(
            self.line(olay="panel_baslatilamadi", seviye="kritik", neden="kapi_kullanimda").endswith(
                "Yerel panel başlatılamadı: kapı kullanımda"
            )
        )
        self.assertTrue(
            self.line(olay="panel_isleyici_hatasi", seviye="kritik", hata="ValueError").endswith(
                "Panel işleyici hatası: ValueError"
            )
        )

    def test_every_panel_reason_code_has_a_turkish_label(self) -> None:
        from okul_zili.app import LOG_REASON_LABELS

        tree = ast.parse((ROOT / "src" / "okul_zili" / "remote_panel.py").read_text(encoding="utf-8"))
        reasons: set[str] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            called = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if called in ("_reject", "_HttpError", "_fail"):
                index = {"_reject": 2, "_HttpError": 1, "_fail": 1}[called]
                if len(node.args) > index and isinstance(node.args[index], ast.Constant):
                    reasons.add(node.args[index].value)
            for keyword in node.keywords:
                if keyword.arg == "neden" and isinstance(keyword.value, ast.Constant):
                    reasons.add(keyword.value.value)
        self.assertGreaterEqual(len(reasons), 20)
        self.assertEqual(set(), reasons - set(LOG_REASON_LABELS))

    def test_other_records_keep_their_previous_format(self) -> None:
        self.assertTrue(self.line(olay="zil_sonucu", olay_adi="3. ders giriş", mesaj="çalındı").endswith("Zil: 3. ders giriş — çalındı"))
        self.assertTrue(self.line(olay="zil_sonucu", durum="kacirildi").endswith("Zil: kacirildi"))
        self.assertTrue(self.line(olay="eylem_hatasi", seviye="kritik", eylem="zil_cal", hata="OSError").endswith("Eylem hatası: Zil çal — OSError"))

    def test_every_logged_event_name_has_a_turkish_label(self) -> None:
        from okul_zili.app import LOG_EVENT_LABELS

        names, dynamic = _logged_event_names()
        self.assertEqual([], dynamic)
        self.assertGreaterEqual(len(names), 50)
        missing = {name: sorted(files) for name, files in names.items() if name not in LOG_EVENT_LABELS}
        self.assertEqual({}, missing)
        # Etiketler Türkçedir: ham kod (alt çizgili, aksansız yedek biçim) değildir.
        for name in names:
            self.assertNotIn("_", LOG_EVENT_LABELS[name])


if __name__ == "__main__":
    unittest.main()
