from __future__ import annotations

import ast
from pathlib import Path
import queue
import sys
import threading
import time
import types
import unittest
from unittest import mock

from okul_zili.tray import TrayController


class TrayTests(unittest.TestCase):
    def test_icon_reflects_normal_paused_and_critical_states(self) -> None:
        tray = TrayController(*(lambda: None for _ in range(7)))
        normal = tray._render_icon().getpixel((52, 52))
        tray.paused = True
        paused = tray._render_icon().getpixel((52, 52))
        tray.critical = True
        critical = tray._render_icon().getpixel((52, 52))
        self.assertEqual(3, len({normal, paused, critical}))

    def test_dynamic_pause_label_is_turkish(self) -> None:
        tray = TrayController(*(lambda: None for _ in range(7)))
        self.assertEqual("Zilleri duraklat", tray._toggle_text(object()))
        tray.paused = True
        self.assertEqual("Zilleri sürdür", tray._toggle_text(object()))
        self.assertEqual("Bugün zil çalma", tray._mute_text(object()))
        tray.muted = True
        self.assertEqual("Bugünkü sessize almayı kaldır", tray._mute_text(object()))

    def test_unchanged_status_does_not_rebuild_tray_resources(self) -> None:
        class FakeIcon:
            title = ""
            icon = None

            def __init__(self) -> None:
                self.update_count = 0

            def update_menu(self) -> None:
                self.update_count += 1

        tray = TrayController(*(lambda: None for _ in range(7)))
        tray.available = True
        fake_icon = FakeIcon()
        tray._icon = fake_icon
        with mock.patch.object(tray, "_render_icon", wraps=tray._render_icon) as render:
            tray.update_status("Hazır", critical=False, paused=False, muted=False)
            tray.update_status("Hazır", critical=False, paused=False, muted=False)
        self.assertEqual(1, render.call_count)
        self.assertEqual(1, fake_icon.update_count)


# --- Hazır olma, GLib pompası ve çarpı düğmesi (BULGU 1) -------------------

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = ROOT / "src" / "okul_zili" / "app.py"


class _FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items: object) -> None:
        self.items = items


class _FakeMenuItem:
    def __init__(self, *args: object, **kwargs: object) -> None:
        self.args = args


class _FakeBaseIcon:
    """pystray._base.Icon'un hazır olma/durdurma semantiğinin küçük kopyası.

    Gerçek pystray paketi içe aktarılmaz: paket içe aktarılırken platform
    arka ucunu seçer (başsız CI'da başarısız olabilir). Kurulum iş parçacığı
    gerçekteki gibi daemon DEĞİLDİR; yalnız testin asılı kalmaması için
    sınırlı bekler.
    """

    SETUP_THREAD_TIMEOUT = 1.0

    def __init__(self, name: str, icon: object = None, title: str = "", menu: object = None) -> None:
        self.name = name
        self.icon = icon
        self.title = title
        self.menu = menu
        self._running = False
        self._visible = False
        self._queue: queue.Queue[bool] = queue.Queue()
        self.stop_calls = 0
        self.stopped = threading.Event()

    @property
    def visible(self) -> bool:
        return self._visible

    @visible.setter
    def visible(self, value: bool) -> None:
        self._visible = value

    def run_detached(self) -> None:
        self._start_setup(None)
        self._run_detached()

    def _start_setup(self, setup: object) -> None:
        def handler() -> None:
            try:
                self._queue.get(timeout=3)
            except queue.Empty:
                return
            self.visible = True

        self._setup_thread = threading.Thread(target=handler, name="sahte-pystray-kurulum")
        self._setup_thread.start()

    def _mark_ready(self) -> None:
        self._running = True
        try:
            self.update_menu()
        finally:
            self._queue.put(True)

    def update_menu(self) -> None:
        pass

    def stop(self) -> None:
        if self._running:
            self._stop()
            if self._setup_thread.ident != threading.current_thread().ident:
                self._setup_thread.join(timeout=self.SETUP_THREAD_TIMEOUT)
            self._running = False

    def _stop(self) -> None:
        self.stop_calls += 1
        self.stopped.set()

    def _run_detached(self) -> None:
        raise NotImplementedError


class _NeverReadyIcon(_FakeBaseIcon):
    def _run_detached(self) -> None:
        pass


class _LateReadyIcon(_FakeBaseIcon):
    """Win32/xorg gibi: hazır olma arka plan iş parçacığında, geç gelir."""

    gate = threading.Event()
    instances: list[_LateReadyIcon] = []

    def _run_detached(self) -> None:
        type(self).instances.append(self)

        def run() -> None:
            if not type(self).gate.wait(5):
                return
            self._mark_ready()
            self.stopped.wait(5)  # olay döngüsü: _stop gelene dek döner

        self.loop_thread = threading.Thread(target=run, name="sahte-pystray-dongu")
        self.loop_thread.start()


class _ReadyIcon(_FakeBaseIcon):
    """Win32 gibi: kısa sürede arka plan iş parçacığında hazır olur."""

    def _run_detached(self) -> None:
        def run() -> None:
            self._mark_ready()
            self.stopped.wait(5)

        threading.Thread(target=run, name="sahte-pystray-dongu").start()


class _SyncReadyIcon(_FakeBaseIcon):
    """GTK/AppIndicator gibi: _mark_ready run_detached içinde eşzamanlı."""

    def _run_detached(self) -> None:
        self._mark_ready()


def _fake_pystray(icon_class: type, module: str = "pystray._win32") -> types.ModuleType:
    icon_class.__module__ = module
    fake = types.ModuleType("pystray")
    fake.Icon = icon_class  # type: ignore[attr-defined]
    fake.Menu = _FakeMenu  # type: ignore[attr-defined]
    fake.MenuItem = _FakeMenuItem  # type: ignore[attr-defined]
    return fake


class _FakeContext:
    def __init__(self) -> None:
        self.iterations = 0
        self.fail = False

    def iteration(self, may_block: bool) -> bool:
        if self.fail:
            raise RuntimeError("GLib hatası")
        self.assert_non_blocking = may_block
        self.iterations += 1
        return False


def _fake_gi(context: _FakeContext) -> dict[str, types.ModuleType]:
    glib = types.SimpleNamespace(
        MainContext=types.SimpleNamespace(default=lambda: context)
    )
    gi = types.ModuleType("gi")
    repository = types.ModuleType("gi.repository")
    repository.GLib = glib  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    return {"gi": gi, "gi.repository": repository}


def _new_tray() -> TrayController:
    return TrayController(*(lambda: None for _ in range(7)))


def _stray_non_daemon_threads(before: set[threading.Thread]) -> list[threading.Thread]:
    return [
        thread
        for thread in threading.enumerate()
        if thread.is_alive() and not thread.daemon and thread not in before
    ]


class TrayReadinessTests(unittest.TestCase):
    def test_backend_that_never_becomes_ready_is_unavailable_without_threads(self) -> None:
        before = set(threading.enumerate())
        tray = _new_tray()
        with mock.patch.dict(sys.modules, {"pystray": _fake_pystray(_NeverReadyIcon)}):
            started = tray.start(ready_timeout=0.1)
        self.assertFalse(started)
        self.assertFalse(tray.available)
        self.assertIsNone(tray._icon)
        # pystray'in zaman aşımsız, daemon olmayan kurulum iş parçacığı süreci
        # asılı tutmamalı.
        self.assertEqual([], _stray_non_daemon_threads(before))
        tray.stop()

    def test_icon_that_becomes_ready_after_timeout_stops_itself(self) -> None:
        _LateReadyIcon.gate = threading.Event()
        _LateReadyIcon.instances = []
        tray = _new_tray()
        with mock.patch.dict(sys.modules, {"pystray": _fake_pystray(_LateReadyIcon)}):
            started = tray.start(ready_timeout=0.1)
        self.assertFalse(started)
        self.assertFalse(tray.available)
        icon = _LateReadyIcon.instances[-1]
        _LateReadyIcon.gate.set()
        icon.loop_thread.join(timeout=3)
        self.assertFalse(icon.loop_thread.is_alive(), "geç hazır olan simge kendini kapatmadı")
        self.assertEqual(1, icon.stop_calls)
        self.assertFalse(icon._running)
        self.assertFalse(icon.visible, "terk edilmiş simge görünür yapılmamalı")

    def test_ready_icon_becomes_visible_and_stop_releases_loop(self) -> None:
        before = set(threading.enumerate())
        tray = _new_tray()
        with mock.patch.dict(sys.modules, {"pystray": _fake_pystray(_ReadyIcon)}):
            started = tray.start(ready_timeout=2)
            self.assertTrue(started)
            self.assertTrue(tray.available)
            icon = tray._icon
            self.assertTrue(icon.visible)
            tray.stop()
        self.assertEqual(1, icon.stop_calls)
        self.assertFalse(tray.available)
        deadline = time.monotonic() + 3
        while _stray_non_daemon_threads(before) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual([], _stray_non_daemon_threads(before))


class TrayGlibPumpTests(unittest.TestCase):
    def _start(self, module: str, context: _FakeContext, scheduled: list) -> TrayController:
        tray = _new_tray()
        modules = {"pystray": _fake_pystray(_SyncReadyIcon, module), **_fake_gi(context)}
        with mock.patch.dict(sys.modules, modules):
            self.assertTrue(
                tray.start(ready_timeout=0.5, schedule=lambda ms, callback: scheduled.append((ms, callback)))
            )
        return tray

    def test_gtk_family_backends_pump_glib_on_the_tk_scheduler(self) -> None:
        for module in ("pystray._appindicator", "pystray._gtk"):
            with self.subTest(module=module):
                context = _FakeContext()
                scheduled: list = []
                tray = self._start(module, context, scheduled)
                self.assertTrue(tray.available)
                self.assertTrue(tray._icon.visible)
                self.assertGreaterEqual(context.iterations, 1, "start() kuyruğu bir kez işlemeli")
                self.assertEqual(1, len(scheduled))
                interval, tick = scheduled.pop()
                self.assertTrue(20 <= interval <= 200)
                before = context.iterations
                tick()
                self.assertGreater(context.iterations, before)
                self.assertFalse(context.assert_non_blocking, "pompa Tk'yi bloklamamalı")
                self.assertEqual(1, len(scheduled), "pompa kendini yeniden kurmalı")
                _interval, tick = scheduled.pop()
                tray.stop()
                after_stop = context.iterations
                tick()
                self.assertEqual(after_stop, context.iterations, "stop() pompayı durdurmalı")
                self.assertEqual([], scheduled)

    def test_pump_errors_are_swallowed_and_logged_once(self) -> None:
        context = _FakeContext()
        scheduled: list = []
        tray = self._start("pystray._appindicator", context, scheduled)
        context.fail = True
        with self.assertLogs("okul_zili", level="ERROR") as logs:
            for _ in range(3):
                _interval, tick = scheduled.pop()
                tick()
        self.assertEqual(1, len(logs.records))
        self.assertEqual(1, len(scheduled), "hata pompayı durdurmamalı")
        tray.stop()

    def test_gtk_family_without_gi_is_unavailable(self) -> None:
        tray = _new_tray()
        modules = {"pystray": _fake_pystray(_SyncReadyIcon, "pystray._appindicator"), "gi": None}
        scheduled: list = []
        with mock.patch.dict(sys.modules, modules):
            started = tray.start(ready_timeout=0.5, schedule=lambda ms, callback: scheduled.append(callback))
        self.assertFalse(started)
        self.assertFalse(tray.available)
        self.assertEqual([], scheduled)

    def test_non_gtk_backends_do_not_schedule_a_pump(self) -> None:
        tray = _new_tray()
        scheduled: list = []
        with mock.patch.dict(sys.modules, {"pystray": _fake_pystray(_ReadyIcon, "pystray._win32"), "gi": None}):
            self.assertTrue(tray.start(ready_timeout=2, schedule=lambda ms, callback: scheduled.append(callback)))
        self.assertEqual([], scheduled)
        tray.pump()  # GLib yokken etkisiz
        tray.stop()


class CloseButtonActionTests(unittest.TestCase):
    def test_only_windows_with_ready_tray_hides_to_tray(self) -> None:
        from okul_zili.tray import CLOSE_ASK, CLOSE_HIDE, close_button_action

        cases = [
            ("win32", True, CLOSE_HIDE),
            ("win32", False, CLOSE_ASK),
            ("linux", True, CLOSE_ASK),
            ("linux", False, CLOSE_ASK),
            ("darwin", True, CLOSE_ASK),
        ]
        for platform, ready, expected in cases:
            with self.subTest(platform=platform, ready=ready):
                self.assertEqual(expected, close_button_action(platform, ready))
        self.assertEqual("gizle", CLOSE_HIDE)
        self.assertEqual("sor", CLOSE_ASK)


def _app_tree() -> ast.Module:
    return ast.parse(APP_SOURCE.read_text(encoding="utf-8"), filename=str(APP_SOURCE))


def _function(tree: ast.Module, name: str, class_name: str | None = None) -> ast.FunctionDef:
    scope: list[ast.stmt] = tree.body
    if class_name is not None:
        scope = next(
            node.body for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name
        )
    return next(node for node in scope if isinstance(node, ast.FunctionDef) and node.name == name)


class TrayAppWiringTests(unittest.TestCase):
    def test_tray_self_test_branch_always_stops_the_icon(self) -> None:
        main = _function(_app_tree(), "main")
        branch = next(
            node
            for node in ast.walk(main)
            if isinstance(node, ast.If) and "--tepsi-kontrol" in ast.unparse(node.test)
        )
        tries = [node for node in ast.walk(branch) if isinstance(node, ast.Try)]
        self.assertTrue(tries, "--tepsi-kontrol dalında try/finally yok")
        finally_source = "\n".join(ast.unparse(statement) for node in tries for statement in node.finalbody)
        self.assertIn("tray.stop()", finally_source)
        source = ast.unparse(branch)
        self.assertIn("if not tray.start():", source)
        self.assertIn("tray.pump()", source)

    def test_close_button_uses_platform_decision(self) -> None:
        hide = ast.unparse(_function(_app_tree(), "_hide_to_taskbar", "OkulZiliApp"))
        self.assertIn("close_button_action(sys.platform, self.tray.available)", hide)
        self.assertIn("self.root.withdraw()", hide)
        self.assertIn("_require_permission('kapat')", hide)

    def test_app_starts_tray_with_tk_scheduler_for_glib_pump(self) -> None:
        init = ast.unparse(_function(_app_tree(), "__init__", "OkulZiliApp"))
        self.assertIn("self.tray.start(schedule=self.root.after)", init)


if __name__ == "__main__":
    unittest.main()
