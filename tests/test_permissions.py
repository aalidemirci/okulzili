from __future__ import annotations

import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "okul_zili" / "app.py"
SERVICES = ROOT / "src" / "okul_zili" / "services.py"


def _method(tree: ast.Module, class_name: str, method_name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method_name:
                    return item
    raise AssertionError(f"{class_name}.{method_name} bulunamadı.")


def _calls_permission(function: ast.FunctionDef, action: str) -> bool:
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_require_permission"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == action
        ):
            return True
    return False


class PermissionGuardTests(unittest.TestCase):
    """D7: yetki denetimi düğme durumuna bırakılmaz; metotlar rolü doğrular.

    ``OkulZiliApp`` Tk olmadan örneklenemediği için denetim kaynak ağacı
    üzerinden yapılır: listelenen her metot ilgili eylem için
    ``_require_permission`` çağırmalıdır.
    """

    def setUp(self) -> None:
        self.tree = ast.parse(APP.read_text(encoding="utf-8"), filename=str(APP))

    def test_guarded_methods_check_the_expected_action(self) -> None:
        expectations = {
            "_stop_audio": "gunluk_eylem",
            "_manual_play": "gunluk_eylem",
            "_manual_sequence": "gunluk_eylem",
            "_toggle_scheduler": "gunluk_eylem",
            "_defer_next": "gunluk_eylem",
            "_toggle_mute_today": "gunluk_eylem",
            "_clear_critical_alerts": "gunluk_eylem",
            "_open_management_center": "yapilandir",
            "_open_profile_manager": "yapilandir",
            "_open_settings": "yapilandir",
            "_backup_menu": "yapilandir",
            "_regenerate_schedule": "yapilandir",
            "_reset_schedule": "yapilandir",
            "_delete_rule": "yapilandir",
            "_add_exam": "yapilandir",
            "_repair_autostart": "yapilandir",
            "_load_calendar_template": "yapilandir",
            "_request_exit": "kapat",
        }
        for method_name, action in expectations.items():
            with self.subTest(method=method_name):
                function = _method(self.tree, "OkulZiliApp", method_name)
                self.assertTrue(_calls_permission(function, action))

    def test_tray_stop_audio_is_dispatched_to_the_main_thread(self) -> None:
        # Yetki iletisi bir Tk penceresidir; tepsi iş parçacığından doğrudan
        # çağrılamaz. Tüm tepsi geri çağrıları _post_to_ui ile arayüz iş
        # parçacığına aktarılır (9.7: root.after ana döngü dönmezken başka iş
        # parçacığından çağrılamaz).
        init = _method(self.tree, "OkulZiliApp", "__init__")
        for node in ast.walk(init):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "TrayController":
                for keyword in node.keywords:
                    with self.subTest(callback=keyword.arg):
                        self.assertIsInstance(keyword.value, ast.Lambda)
                        body = keyword.value.body
                        self.assertIsInstance(body, ast.Call)
                        self.assertEqual("_post_to_ui", body.func.attr)  # type: ignore[union-attr]
                return
        self.fail("TrayController kurulumu bulunamadı.")

    def test_lock_button_demotes_to_view_only(self) -> None:
        lock = _method(self.tree, "OkulZiliApp", "_lock_session")
        calls = [
            node.args[0].value
            for node in ast.walk(lock)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "set_role"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ]
        self.assertEqual(["goruntuleme"], calls)


def _attribute_chain(node: ast.AST) -> tuple[str, ...]:
    """``self.playback.stop`` → ("self", "playback", "stop"); çözülemezse boş."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return tuple(reversed(parts))
    return ()


def _body_without_docstring(function: ast.FunctionDef) -> list[ast.stmt]:
    body = list(function.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return body


# Hizmet katmanının durum değiştirmeyen, bu yüzden Actor almayan açık yöntemleri.
SERVICE_READ_ONLY_METHODS = frozenset({"status", "observe_notice", "wait_idle"})

# Yan etkili çağrılar: çalma/durdurma ve zamanlayıcı komutları.
PLAYBACK_MUTATORS = frozenset({"play", "stop", "stop_with_info"})
SCHEDULER_MUTATORS = frozenset(
    {"set_paused", "set_muted_today", "defer_next", "mute_until", "defer", "set_muted_until"}
)


class ServiceLayerGuardTests(unittest.TestCase):
    """U12: yetki denetimi pencereye değil hizmet katmanına bağlıdır.

    Yeni bir giriş noktası (panel, tepsi, ileride başka bir istemci)
    ``BellService``'i çağırdığı sürece yetkisiz eylem yapamaz: her açık eylem
    yöntemi gövdesinin ilk iki deyiminde ortak ``_authorize`` yardımcısını
    çağırır ve ret sonucunu aynen döndürür. ``app.py`` ise çalma, durdurma ve
    zamanlayıcı komutlarını doğrudan değil yalnız bu katman üzerinden verir.
    """

    def setUp(self) -> None:
        self.tree = ast.parse(SERVICES.read_text(encoding="utf-8"), filename=str(SERVICES))
        self.app_tree = ast.parse(APP.read_text(encoding="utf-8"), filename=str(APP))
        self.service_class = next(
            node
            for node in ast.walk(self.tree)
            if isinstance(node, ast.ClassDef) and node.name == "BellService"
        )

    def _public_methods(self) -> dict[str, ast.FunctionDef]:
        return {
            item.name: item
            for item in self.service_class.body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not item.name.startswith("_")
        }

    def test_service_exposes_the_expected_actions(self) -> None:
        actions = set(self._public_methods()) - SERVICE_READ_ONLY_METHODS
        self.assertEqual(
            {"ring", "ring_sequence", "stop_audio", "set_muted_today", "set_paused", "defer_next"},
            actions,
        )
        self.assertLessEqual(SERVICE_READ_ONLY_METHODS, set(self._public_methods()))

    def test_every_action_authorises_before_any_side_effect(self) -> None:
        for name, function in self._public_methods().items():
            if name in SERVICE_READ_ONLY_METHODS:
                continue
            with self.subTest(method=name):
                arguments = [argument.arg for argument in function.args.args]
                self.assertEqual(["self", "actor"], arguments[:2])
                body = _body_without_docstring(function)
                self.assertGreaterEqual(len(body), 3)
                # 1) denied = self._authorize(actor, "<izin>", "<eylem>")
                first = body[0]
                self.assertIsInstance(first, ast.Assign)
                assert isinstance(first, ast.Assign)
                self.assertEqual(1, len(first.targets))
                target = first.targets[0]
                self.assertIsInstance(target, ast.Name)
                call = first.value
                self.assertIsInstance(call, ast.Call)
                assert isinstance(call, ast.Call) and isinstance(target, ast.Name)
                self.assertEqual(("self", "_authorize"), _attribute_chain(call.func))
                self.assertEqual([], call.keywords)
                self.assertEqual(3, len(call.args))
                self.assertIsInstance(call.args[0], ast.Name)
                self.assertEqual("actor", call.args[0].id)  # type: ignore[attr-defined]
                self.assertIsInstance(call.args[1], ast.Constant)
                self.assertEqual("gunluk_eylem", call.args[1].value)  # type: ignore[attr-defined]
                self.assertIsInstance(call.args[2], ast.Constant)
                # 2) if denied is not None: return denied
                second = body[1]
                self.assertIsInstance(second, ast.If)
                assert isinstance(second, ast.If)
                self.assertEqual(
                    f"{target.id} is not None", ast.unparse(second.test)
                )
                self.assertEqual([], second.orelse)
                self.assertEqual(1, len(second.body))
                self.assertIsInstance(second.body[0], ast.Return)
                self.assertEqual(target.id, ast.unparse(second.body[0].value))  # type: ignore[union-attr,arg-type]

    def test_authorise_helper_decides_with_the_shared_permission_matrix(self) -> None:
        helper = _method(self.tree, "BellService", "_authorize")
        called = {
            node.func.id
            for node in ast.walk(helper)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("is_action_allowed", called)
        # Yardımcı ret dışında yan etki yapmaz: çalma ya da zamanlayıcı çağrısı yok.
        for node in ast.walk(helper):
            if isinstance(node, ast.Call):
                chain = _attribute_chain(node.func)
                self.assertFalse(
                    chain[:2] in (("self", "_playback"), ("self", "_scheduler")), chain
                )

    def test_read_only_methods_do_not_mutate(self) -> None:
        for name in SERVICE_READ_ONLY_METHODS:
            function = _method(self.tree, "BellService", name)
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                chain = _attribute_chain(node.func)
                with self.subTest(method=name, call=".".join(chain)):
                    if chain[:2] == ("self", "_playback"):
                        self.assertNotIn(chain[-1], PLAYBACK_MUTATORS)
                    if chain[:2] == ("self", "_scheduler"):
                        self.assertNotIn(chain[-1], SCHEDULER_MUTATORS)
                    self.assertNotIn(chain[-1:], (("_start_playback",), ("_run",)))

    def test_service_module_is_free_of_tk_and_dialogs(self) -> None:
        for node in ast.walk(self.tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                with self.subTest(module=name):
                    root = name.split(".")[0]
                    self.assertNotIn(root, {"tkinter", "customtkinter", "app", "dialogs", "tray"})
            if isinstance(node, ast.Name):
                self.assertNotEqual("messagebox", node.id)

    def test_app_does_not_bypass_the_service(self) -> None:
        # Kapanış yolu bir kullanıcı eylemi değildir: süreç sonlanırken çalan
        # ses yetki sorulmadan kesilir.
        allowed = {("_exit_application", ("self", "playback", "stop"))}
        offenders: list[str] = []
        for node in ast.walk(self.app_tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            for inner in ast.walk(node):
                if not isinstance(inner, ast.Call):
                    continue
                chain = _attribute_chain(inner.func)
                if len(chain) < 2:
                    continue
                owner, method = chain[-2], chain[-1]
                direct = (owner == "playback" and method in PLAYBACK_MUTATORS) or (
                    owner in ("scheduler", "state") and method in SCHEDULER_MUTATORS
                )
                if direct and (node.name, chain) not in allowed:
                    offenders.append(f"{node.name}: {'.'.join(chain)}")
        self.assertEqual([], offenders)

    def test_app_actions_go_through_the_service_with_the_local_actor(self) -> None:
        expectations = {
            "_manual_play": "ring",
            "_manual_sequence": "ring_sequence",
            "_stop_audio": "stop_audio",
            "_set_scheduler_paused": "set_paused",
            "_set_muted_today": "set_muted_today",
            "_defer_next": "defer_next",
        }
        for method_name, service_method in expectations.items():
            with self.subTest(method=method_name):
                function = _method(self.app_tree, "OkulZiliApp", method_name)
                self.assertTrue(_calls_permission(function, "gunluk_eylem"))
                calls = [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and _attribute_chain(node.func) == ("self", "service", service_method)
                ]
                self.assertTrue(calls)
                for call in calls:
                    first = ast.unparse(call.args[0]) if call.args else ""
                    self.assertIn(first, ("self._local_actor()", "actor"))
        # Aç/kapa düğmeleri hedef durumlu yöntemlere devreder.
        for toggle, target in (
            ("_toggle_scheduler", "_set_scheduler_paused"),
            ("_toggle_mute_today", "_set_muted_today"),
        ):
            with self.subTest(method=toggle):
                function = _method(self.app_tree, "OkulZiliApp", toggle)
                chains = {
                    _attribute_chain(node.func)
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                }
                self.assertIn(("self", target), chains)

    def test_local_actor_carries_the_window_role_and_local_origin(self) -> None:
        function = _method(self.app_tree, "OkulZiliApp", "_local_actor")
        source = ast.unparse(function)
        self.assertIn("role=self.role", source)
        self.assertIn("origin=LOCAL_ORIGIN", source)


if __name__ == "__main__":
    unittest.main()
