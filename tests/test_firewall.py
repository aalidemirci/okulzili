"""Güvenlik duvarı kuralı modülü (Faz 11, madde 11.4).

Bu dosyadaki hiçbir test gerçek ``netsh`` ya da UAC çağrısı yapmaz: modül
yüklenirken ``firewall.subprocess.run`` ve ``firewall._shell_execute_runas``
her çağrıda hata veren korumalarla değiştirilir; testler kendi sahte
çalıştırıcılarını bunların üzerine kurar.
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path
import subprocess
import unittest
from unittest import mock

from okul_zili import firewall
from okul_zili.firewall import RULE_NAME, RuleState

ROOT = Path(__file__).resolve().parents[1]
EXECUTABLE = r"C:\Program Files\Okul Zili\OkulZili.exe"

_guards: list[mock._patch] = []


def _forbidden_run(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"Testte gerçek alt süreç çağrısı denendi: {args!r}")


def _forbidden_runas(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"Testte gerçek yükseltme (UAC) çağrısı denendi: {args!r}")


def setUpModule() -> None:
    _guards.append(mock.patch.object(firewall.subprocess, "run", _forbidden_run))
    _guards.append(mock.patch.object(firewall, "_shell_execute_runas", _forbidden_runas))
    for guard in _guards:
        guard.start()


def tearDownModule() -> None:
    while _guards:
        _guards.pop().stop()


def _show_output_en(port: object = 8765, profiles: str = "Domain,Private", remote: str = "LocalSubnet", name: str = RULE_NAME) -> str:
    return (
        "\r\n"
        f"Rule Name:                            {name}\r\n"
        "----------------------------------------------------------------------\r\n"
        "Enabled:                              Yes\r\n"
        "Direction:                            In\r\n"
        f"Profiles:                             {profiles}\r\n"
        "Grouping:                             \r\n"
        "LocalIP:                              Any\r\n"
        f"RemoteIP:                             {remote}\r\n"
        "Protocol:                             TCP\r\n"
        f"LocalPort:                            {port}\r\n"
        "RemotePort:                           Any\r\n"
        "Edge traversal:                       No\r\n"
        "Action:                               Allow\r\n"
        "Ok.\r\n"
        "\r\n"
    )


def _show_output_tr(port: object = 8765, profiles: str = "Etki Alanı,Özel") -> str:
    return (
        "\r\n"
        f"Kural Adı:                            {RULE_NAME}\r\n"
        "----------------------------------------------------------------------\r\n"
        "Etkin:                                Evet\r\n"
        "Yön:                                  Gelen\r\n"
        f"Profiller:                            {profiles}\r\n"
        "Gruplandırma:                         \r\n"
        "YerelIP:                              Herhangi biri\r\n"
        "UzakIP:                               LocalSubnet\r\n"
        "Protokol:                             TCP\r\n"
        f"YerelBağlantıNoktası:                 {port}\r\n"
        "UzakBağlantıNoktası:                  Herhangi biri\r\n"
        "Kenar geçişi:                         Hayır\r\n"
        "Eylem:                                İzin Ver\r\n"
        "Tamam.\r\n"
        "\r\n"
    )


NO_RULE_EN = "\r\nNo rules match the specified criteria.\r\n\r\n"
NO_RULE_TR = "\r\nBelirtilen ölçütlerle eşleşen kural yok.\r\n\r\n"
SERVICE_ERROR_EN = (
    "\r\nAn error occurred while attempting to contact the Windows Defender Firewall service.\r\n"
    "Make sure that the service is running and try your request again.\r\n\r\n"
)


class FakeRunner:
    """``subprocess.run`` yerine geçer; çağrıları kaydeder, yazılı yanıt verir."""

    def __init__(self, *responses: object) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def __call__(self, command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        self.calls.append((list(command), kwargs))
        response = self.responses.pop(0) if self.responses else (0, "Ok.\r\n")
        if isinstance(response, BaseException):
            raise response
        code, text = response  # type: ignore[misc]
        return subprocess.CompletedProcess(command, code, text.encode("utf-8") if isinstance(text, str) else text, b"")

    @property
    def commands(self) -> list[list[str]]:
        return [command for command, _ in self.calls]


class FirewallTestCase(unittest.TestCase):
    def use_runner(self, *responses: object) -> FakeRunner:
        runner = FakeRunner(*responses)
        patcher = mock.patch.object(firewall.subprocess, "run", runner)
        patcher.start()
        self.addCleanup(patcher.stop)
        return runner

    def as_windows(self, *, elevated: bool = True) -> None:
        for patcher in (
            mock.patch.object(firewall, "is_supported", lambda: True),
            mock.patch.object(firewall, "is_elevated", lambda: elevated),
            # Sahte çıktılar UTF-8'dir; gerçek Windows'taki OEM çözümlemesi devre dışı.
            mock.patch.object(firewall, "_decode", lambda data: data.decode("utf-8") if isinstance(data, bytes) else (data or "")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class GuardTests(unittest.TestCase):
    def test_real_subprocess_and_elevation_are_blocked_in_this_module(self) -> None:
        with self.assertRaises(AssertionError):
            firewall.subprocess.run(["netsh", "advfirewall", "show", "currentprofile"])
        with self.assertRaises(AssertionError):
            firewall._shell_execute_runas(EXECUTABLE, firewall.REMOVE_FLAG)

    def test_module_has_single_subprocess_gate_without_shell(self) -> None:
        # Bütün alt süreçler _run'dan geçer; kabuk ve os.system kullanılmaz.
        source = (ROOT / "src" / "okul_zili" / "firewall.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        run_calls: list[str] = []
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    owner = node.func.value
                    if isinstance(owner, ast.Name) and owner.id == "subprocess" and node.func.attr != "list2cmdline":
                        run_calls.append(f"{function.name}:{node.func.attr}")
                        shell = [keyword.value for keyword in node.keywords if keyword.arg == "shell"]
                        self.assertTrue(all(isinstance(value, ast.Constant) and value.value is False for value in shell))
                    if isinstance(owner, ast.Name) and owner.id == "os":
                        self.assertNotIn(node.func.attr, {"system", "popen", "startfile"})
        self.assertEqual(["_run:run"], run_calls)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertFalse(imported & {"socket", "http", "urllib", "tkinter"})


class CommandTests(FirewallTestCase):
    def test_add_command_is_exact(self) -> None:
        self.assertEqual(
            [
                "netsh",
                "advfirewall",
                "firewall",
                "add",
                "rule",
                "name=Okul Zili Yerel Ag Paneli",
                "dir=in",
                "action=allow",
                "enable=yes",
                "protocol=TCP",
                "localport=8765",
                "profile=private,domain",
                "remoteip=localsubnet",
                f"program={EXECUTABLE}",
            ],
            firewall.add_rule_command(8765, EXECUTABLE),
        )

    def test_add_command_never_names_public_profile_or_any_address(self) -> None:
        for port in (1024, 8765, 65535):
            joined = " ".join(firewall.add_rule_command(port, EXECUTABLE)).casefold()
            self.assertNotIn("public", joined)
            self.assertNotIn("profile=any", joined)
            self.assertNotIn("remoteip=any", joined)
            self.assertNotIn("dir=out", joined)
            self.assertIn(f"localport={port} ", joined)

    def test_add_command_defaults_to_running_program(self) -> None:
        with mock.patch.object(firewall.sys, "executable", EXECUTABLE), mock.patch.object(
            firewall.os.path, "abspath", lambda path: path
        ):
            self.assertEqual(f"program={EXECUTABLE}", firewall.add_rule_command(8765)[-1])

    def test_invalid_ports_are_rejected(self) -> None:
        for port in (0, -1, 80, 1023, 65536, True, "8765", 8765.0, None, "8765 profile=public"):
            with self.subTest(port=port):
                with self.assertRaises(ValueError):
                    firewall.add_rule_command(port, EXECUTABLE)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    firewall.elevated_install_command(port)  # type: ignore[arg-type]

    def test_program_path_with_quote_or_newline_is_rejected(self) -> None:
        for program in ('C:\\a".exe', "C:\\a\nprofile=public.exe"):
            with self.assertRaises(ValueError):
                firewall.add_rule_command(8765, program)

    def test_show_and_delete_commands(self) -> None:
        self.assertEqual(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={RULE_NAME}"],
            firewall.show_rule_command(),
        )
        self.assertEqual(
            ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={RULE_NAME}"],
            firewall.delete_rule_command(),
        )

    def test_rule_name_is_ascii(self) -> None:
        self.assertTrue(RULE_NAME.isascii())


class ParseTests(unittest.TestCase):
    def test_english_output(self) -> None:
        status = firewall.parse_show_rule(0, _show_output_en())
        self.assertIs(RuleState.PRESENT, status.state)
        self.assertEqual(8765, status.port)
        self.assertIs(True, status.local_subnet_only)
        self.assertIs(False, status.public_profile)
        self.assertEqual(1, status.rule_count)
        self.assertTrue(status.matches(8765))
        self.assertFalse(status.matches(8766))
        self.assertIn("8765", status.detail)

    def test_turkish_output(self) -> None:
        status = firewall.parse_show_rule(0, _show_output_tr(9000))
        self.assertIs(RuleState.PRESENT, status.state)
        self.assertEqual(9000, status.port)
        self.assertIs(True, status.local_subnet_only)
        self.assertIs(False, status.public_profile)

    def test_unknown_language_still_detects_rule_and_port(self) -> None:
        text = _show_output_en().replace("Rule Name", "Regelname").replace("Domain,Private", "Domäne,Privat")
        status = firewall.parse_show_rule(0, text)
        self.assertIs(RuleState.PRESENT, status.state)
        self.assertEqual(8765, status.port)
        self.assertIsNone(status.public_profile)  # tanınmayan sözcük: tahmin yok

    def test_unknown_language_is_never_reported_as_usable(self) -> None:
        text = (
            _show_output_en()
            .replace("Enabled:                              Yes", "Aktiviert:                            Ja")
            .replace("Direction:                            In", "Richtung:                             Eingehend")
            .replace("Action:                               Allow", "Aktion:                               Zulassen")
        )
        status = firewall.parse_show_rule(0, text)
        self.assertIs(RuleState.PRESENT, status.state)
        self.assertIsNone(status.usable)  # tanınmayan sözcük: "uygun" denmez, "bozuk" da denmez
        self.assertFalse(status.matches(8765))
        self.assertIn("okunamadı", status.detail)

    def test_disabled_blocking_or_outbound_rule_is_not_usable(self) -> None:
        # Kural adı, kapısı ve profili doğru olsa da devre dışı bırakılmış,
        # "engelle"ye çevrilmiş ya da giden yönlü kural panele erişim sağlamaz.
        cases = (
            (_show_output_en().replace("Enabled:                              Yes", "Enabled:                              No"), "devre dışı"),
            (_show_output_en().replace("Action:                               Allow", "Action:                               Block"), "engelliyor"),
            (_show_output_en().replace("Direction:                            In", "Direction:                            Out"), "giden"),
            (_show_output_tr().replace("Etkin:                                Evet", "Etkin:                                Hayır"), "devre dışı"),
            (_show_output_tr().replace("Eylem:                                İzin Ver", "Eylem:                                Engelle"), "engelliyor"),
            (_show_output_tr().replace("Yön:                                  Gelen", "Yön:                                  Giden"), "giden"),
        )
        for text, word in cases:
            with self.subTest(neden=word):
                status = firewall.parse_show_rule(0, text)
                self.assertIs(RuleState.PRESENT, status.state)
                self.assertEqual(8765, status.port)
                self.assertIs(False, status.usable)
                self.assertFalse(status.matches(8765))
                self.assertIn(word, status.detail)
                self.assertIn("“Kuralı güncelle”", status.detail)
        for text in (_show_output_en(), _show_output_tr()):
            healthy = firewall.parse_show_rule(0, text)
            self.assertIs(True, healthy.usable)
            self.assertTrue(healthy.matches(8765))
            self.assertNotIn("UYARI", healthy.detail)

    def test_public_profile_and_wide_remote_address_are_flagged(self) -> None:
        status = firewall.parse_show_rule(0, _show_output_en(profiles="Domain,Private,Public", remote="Any"))
        self.assertIs(True, status.public_profile)
        self.assertIn("Ortak", status.detail)
        self.assertIsNone(status.local_subnet_only)  # "Any" çevrilidir; kesin karar yok
        status = firewall.parse_show_rule(0, _show_output_tr(profiles="Etki Alanı,Özel,Ortak"))
        self.assertIs(True, status.public_profile)
        status = firewall.parse_show_rule(0, _show_output_en(remote="10.0.0.0/8"))
        self.assertIs(False, status.local_subnet_only)
        self.assertIn("yerel alt ağ", status.detail)

    def test_no_rule_output(self) -> None:
        for text in (NO_RULE_EN, NO_RULE_TR):
            status = firewall.parse_show_rule(1, text)
            self.assertIs(RuleState.ABSENT, status.state)
            self.assertFalse(status.present)
            self.assertFalse(status.matches(8765))
            self.assertEqual(firewall.MESSAGE_RULE_MISSING, status.detail)

    def test_never_reports_present_without_proof(self) -> None:
        cases = [
            (0, ""),
            (0, "Ok.\r\n"),
            (0, NO_RULE_EN),
            # Başka bir kuralın çıktısı (ad eşleşmiyor).
            (0, _show_output_en(name="Baska Kural")),
            # Ad başka kuralın adının parçası.
            (0, _show_output_en(name=RULE_NAME + " 2")),
            # Çizgi satırı yok: ad yalnız bir hata iletisinde geçiyor olabilir.
            (0, f"Rule Name: {RULE_NAME}\r\n"),
            # Çıkış kodu hata iken biçim doğru olsa bile "var" denmez.
            (1, _show_output_en()),
            (1, SERVICE_ERROR_EN),
            (1, ""),
            (None, _show_output_en()),
        ]
        for code, text in cases:
            with self.subTest(code=code, text=text[:40]):
                status = firewall.parse_show_rule(code, text)
                self.assertIsNot(RuleState.PRESENT, status.state)
                self.assertFalse(status.matches(8765))
        self.assertIs(RuleState.UNKNOWN, firewall.parse_show_rule(1, SERVICE_ERROR_EN).state)
        self.assertIs(RuleState.UNKNOWN, firewall.parse_show_rule(0, "").state)
        self.assertIs(RuleState.UNKNOWN, firewall.parse_show_rule(None, "").state)

    def test_port_is_unknown_when_fields_are_unexpected(self) -> None:
        for text in (
            _show_output_en(port="8765-8770"),
            _show_output_en(port="Any"),
            _show_output_en().replace("Protocol:                             TCP", "Protocol:                             UDP"),
            _show_output_en().replace("Grouping:                             \r\n", ""),  # alan sayısı tutmuyor
        ):
            status = firewall.parse_show_rule(0, text)
            self.assertIs(RuleState.PRESENT, status.state)
            self.assertIsNone(status.port)
            self.assertFalse(status.matches(8765))

    def test_duplicate_rules_are_reported(self) -> None:
        text = _show_output_en(8765).replace("Ok.\r\n", "") + _show_output_en(9000)
        status = firewall.parse_show_rule(0, text)
        self.assertIs(RuleState.PRESENT, status.state)
        self.assertEqual(2, status.rule_count)
        self.assertIsNone(status.port)
        self.assertFalse(status.matches(8765))
        self.assertIn("2", status.detail)


class QueryTests(FirewallTestCase):
    def test_query_runs_only_the_read_command(self) -> None:
        self.as_windows(elevated=False)
        runner = self.use_runner((0, _show_output_tr()))
        status = firewall.query_rule()
        self.assertTrue(status.matches(8765))
        self.assertEqual([firewall.show_rule_command()], runner.commands)
        _, options = runner.calls[0]
        self.assertIs(False, options["shell"])
        self.assertEqual(firewall.QUERY_TIMEOUT_SECONDS, options["timeout"])
        self.assertIs(True, options["capture_output"])
        self.assertEqual(firewall._no_window_flags(), options["creationflags"])

    def test_timeout_and_missing_netsh_are_unknown(self) -> None:
        self.as_windows()
        for error in (subprocess.TimeoutExpired(["netsh"], 10), FileNotFoundError("netsh")):
            self.use_runner(error)
            with self.assertLogs("okul_zili", level="WARNING"):
                status = firewall.query_rule()
            self.assertIs(RuleState.UNKNOWN, status.state)
            self.assertEqual(firewall.MESSAGE_RULE_UNKNOWN, status.detail)

    def test_output_is_clipped_in_log(self) -> None:
        self.as_windows()
        self.use_runner((1, "x" * 5000))
        with self.assertLogs("okul_zili", level="INFO") as captured:
            firewall.query_rule()
        self.assertLess(len(captured.output[0]), firewall._LOG_OUTPUT_LIMIT + 200)

    @unittest.skipUnless(hasattr(subprocess, "CREATE_NO_WINDOW"), "Yalnız Windows")
    def test_no_console_window_on_windows(self) -> None:
        self.assertEqual(subprocess.CREATE_NO_WINDOW, firewall._no_window_flags())


class NetworkProfileTests(FirewallTestCase):
    """Seçili adresin Windows ağ profili (Ortak profilde ağ dinleyicisi açılmaz)."""

    SAMPLE = (
        "172.21.176.1 \r\n"
        "169.254.12.7 \r\n"
        "192.168.1.10 1\r\n"
        "10.20.30.40 0\r\n"
        "10.9.8.7 2\r\n"
        "192.168.5.5 1,0\r\n"
        "192.168.6.6 1,7\r\n"
        "127.0.0.1 \r\n"
    )

    def setUp(self) -> None:
        firewall._last_logged_profile = None
        self.addCleanup(setattr, firewall, "_last_logged_profile", None)

    def test_command_is_fixed_read_only_and_never_carries_the_address(self) -> None:
        command = firewall.network_profile_command()
        self.assertEqual(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"], command[:4])
        script = command[4]
        self.assertIn("Get-NetIPAddress", script)
        self.assertIn("Get-NetConnectionProfile", script)
        for verb in ("Set-", "New-", "Remove-", "Enable-", "Disable-", "netsh"):
            self.assertNotIn(verb, script)

    def test_parse_and_category_table(self) -> None:
        profiles = firewall.parse_network_profiles(0, self.SAMPLE)
        self.assertIsNotNone(profiles)
        cases = {
            "192.168.1.10": firewall.NetworkCategory.PRIVATE,
            "10.20.30.40": firewall.NetworkCategory.PUBLIC,
            "10.9.8.7": firewall.NetworkCategory.DOMAIN,
            # Aynı arayüzde birden çok profil: en kısıtlısı (Ortak) kazanır.
            "192.168.5.5": firewall.NetworkCategory.PUBLIC,
            # Tanınmayan sayı: bilinmiyor (asla "Özel" sayılmaz).
            "192.168.6.6": firewall.NetworkCategory.UNKNOWN,
            "172.21.176.1": firewall.NetworkCategory.UNKNOWN,  # profilsiz arayüz
            "192.168.99.99": firewall.NetworkCategory.UNKNOWN,  # adres bu bilgisayarda yok
        }
        for address, expected in cases.items():
            with self.subTest(adres=address):
                self.assertIs(expected, firewall.category_for(address, profiles))
        self.assertIsNone(firewall.parse_network_profiles(1, self.SAMPLE))
        self.assertIsNone(firewall.parse_network_profiles(0, "Hata: komut bulunamadı\r\n"))
        self.assertIs(firewall.NetworkCategory.UNKNOWN, firewall.category_for("192.168.1.10", None))

    def test_query_runs_through_the_single_gate_and_logs_only_changes(self) -> None:
        self.as_windows(elevated=False)
        runner = self.use_runner((0, self.SAMPLE), (0, self.SAMPLE))
        with self.assertLogs("okul_zili", level="INFO") as captured:
            self.assertIs(firewall.NetworkCategory.PUBLIC, firewall.query_network_category("10.20.30.40"))
            self.assertIs(firewall.NetworkCategory.PUBLIC, firewall.query_network_category("10.20.30.40"))
        self.assertEqual(1, len(captured.output))
        self.assertNotIn("10.20.30.40", captured.output[0])
        self.assertEqual([firewall.network_profile_command()] * 2, runner.commands)
        _, options = runner.calls[0]
        self.assertIs(False, options["shell"])
        self.assertEqual(firewall.PROFILE_QUERY_TIMEOUT_SECONDS, options["timeout"])

    def test_failures_are_unknown(self) -> None:
        self.as_windows()
        for response in (subprocess.TimeoutExpired(["powershell.exe"], 30), FileNotFoundError("powershell.exe"), (1, "")):
            with self.subTest(yanit=repr(response)):
                self.use_runner(response)
                with self.assertLogs("okul_zili", level="INFO"):
                    firewall._last_logged_profile = None
                    self.assertIs(firewall.NetworkCategory.UNKNOWN, firewall.query_network_category("192.168.1.10"))

    def test_outside_windows_nothing_runs(self) -> None:
        with mock.patch.object(firewall, "is_supported", lambda: False):
            self.assertIs(firewall.NetworkCategory.UNKNOWN, firewall.query_network_category("192.168.1.10"))


class InstallRemoveTests(FirewallTestCase):
    def test_install_deletes_old_rule_then_adds(self) -> None:
        self.as_windows()
        runner = self.use_runner((1, NO_RULE_EN), (0, "Ok.\r\n"))
        result = firewall.install_rule(9000, EXECUTABLE)
        self.assertTrue(result.ok)
        self.assertIn("9000", result.message)
        self.assertEqual(
            [firewall.delete_rule_command(), firewall.add_rule_command(9000, EXECUTABLE)],
            runner.commands,
        )
        for _, options in runner.calls:
            self.assertIs(False, options["shell"])
            self.assertEqual(firewall.CHANGE_TIMEOUT_SECONDS, options["timeout"])

    def test_install_requires_elevation_and_runs_nothing(self) -> None:
        self.as_windows(elevated=False)
        runner = self.use_runner()
        result = firewall.install_rule(8765, EXECUTABLE)
        self.assertFalse(result.ok)
        self.assertTrue(result.needs_elevation)
        self.assertEqual([], runner.commands)

    def test_install_with_invalid_port_runs_nothing(self) -> None:
        self.as_windows()
        runner = self.use_runner()
        result = firewall.install_rule(80, EXECUTABLE)
        self.assertFalse(result.ok)
        self.assertIn("Kapı", result.message)
        self.assertEqual([], runner.commands)

    def test_install_failure_and_timeout(self) -> None:
        self.as_windows()
        self.use_runner((1, NO_RULE_EN), (1, "The requested operation requires elevation.\r\n"))
        result = firewall.install_rule(8765, EXECUTABLE)
        self.assertFalse(result.ok)
        self.assertIn("yazılamadı", result.message)
        self.use_runner((1, NO_RULE_EN), subprocess.TimeoutExpired(["netsh"], 30))
        with self.assertLogs("okul_zili", level="WARNING"):
            result = firewall.install_rule(8765, EXECUTABLE)
        self.assertFalse(result.ok)
        self.assertIn("zamanında", result.message)

    def test_remove_existing_rule(self) -> None:
        self.as_windows()
        runner = self.use_runner((0, _show_output_en()), (0, "Deleted 1 rule(s).\r\nOk.\r\n"))
        result = firewall.remove_rule()
        self.assertTrue(result.ok)
        self.assertEqual(firewall.MESSAGE_REMOVED, result.message)
        self.assertEqual([firewall.show_rule_command(), firewall.delete_rule_command()], runner.commands)

    def test_remove_when_absent_needs_no_elevation(self) -> None:
        self.as_windows(elevated=False)
        runner = self.use_runner((1, NO_RULE_TR))
        result = firewall.remove_rule()
        self.assertTrue(result.ok)
        self.assertEqual(firewall.MESSAGE_ALREADY_ABSENT, result.message)
        self.assertEqual([firewall.show_rule_command()], runner.commands)

    def test_remove_requires_elevation_when_rule_exists(self) -> None:
        self.as_windows(elevated=False)
        runner = self.use_runner((0, _show_output_en()))
        result = firewall.remove_rule()
        self.assertFalse(result.ok)
        self.assertTrue(result.needs_elevation)
        self.assertNotIn(firewall.delete_rule_command(), runner.commands)

    def test_remove_failure(self) -> None:
        self.as_windows()
        self.use_runner((0, _show_output_en()), (1, "Hata.\r\nİkinci satır.\r\n"), (0, _show_output_en()))
        result = firewall.remove_rule()
        self.assertFalse(result.ok)
        self.assertIn("kaldırılamadı", result.message)


class ElevationTests(FirewallTestCase):
    def test_frozen_command_line(self) -> None:
        with mock.patch.object(firewall.sys, "executable", EXECUTABLE), mock.patch.object(
            firewall.sys, "frozen", True, create=True
        ), mock.patch.object(firewall.os.path, "abspath", lambda path: path):
            install = firewall.elevated_install_command(8765)
            remove = firewall.elevated_remove_command()
        self.assertEqual(EXECUTABLE, install.executable)
        self.assertEqual(("--guvenlik-duvari-kur", "8765"), install.arguments)
        self.assertEqual("--guvenlik-duvari-kur 8765", install.parameters)
        self.assertEqual(("--guvenlik-duvari-kaldir",), remove.arguments)

    def test_source_command_line_uses_module(self) -> None:
        with mock.patch.object(firewall.sys, "frozen", False, create=True):
            command = firewall.elevated_install_command(9000)
        self.assertEqual(("-m", "okul_zili", "--guvenlik-duvari-kur", "9000"), command.arguments)

    def test_needs_elevation(self) -> None:
        self.as_windows(elevated=False)
        self.assertTrue(firewall.needs_elevation())
        with mock.patch.object(firewall, "is_elevated", lambda: True):
            self.assertFalse(firewall.needs_elevation())
        with mock.patch.object(firewall, "is_supported", lambda: False):
            self.assertFalse(firewall.needs_elevation())

    def test_run_elevated_started_declined_and_error(self) -> None:
        self.as_windows(elevated=False)
        command = firewall.ElevatedCommand(EXECUTABLE, ("--guvenlik-duvari-kur", "8765"))
        with mock.patch.object(firewall, "_shell_execute_runas", return_value=42) as fake:
            result = firewall.run_elevated(command)
        fake.assert_called_once_with(EXECUTABLE, "--guvenlik-duvari-kur 8765")
        self.assertTrue(result.ok)
        self.assertEqual(firewall.MESSAGE_ELEVATION_STARTED, result.message)
        with mock.patch.object(firewall, "_shell_execute_runas", return_value=5):
            with self.assertLogs("okul_zili", level="WARNING"):
                result = firewall.run_elevated(command)
        self.assertFalse(result.ok)
        self.assertEqual(firewall.MESSAGE_ELEVATION_DECLINED, result.message)
        with mock.patch.object(firewall, "_shell_execute_runas", side_effect=OSError("yok")):
            result = firewall.run_elevated(command)
        self.assertFalse(result.ok)

    def test_run_elevated_does_nothing_when_unsupported(self) -> None:
        with mock.patch.object(firewall, "is_supported", lambda: False):
            result = firewall.run_elevated(firewall.ElevatedCommand(EXECUTABLE, ()))
        self.assertFalse(result.ok)
        self.assertEqual(firewall.MESSAGE_UNSUPPORTED, result.message)


class CommandLineTests(FirewallTestCase):
    def test_install_exit_codes(self) -> None:
        self.as_windows()
        runner = self.use_runner((1, NO_RULE_EN), (0, "Ok.\r\n"))
        with mock.patch.object(firewall, "program_path", lambda: EXECUTABLE):
            self.assertEqual(firewall.EXIT_OK, firewall.cli_install(["8765"]))
        self.assertEqual(firewall.add_rule_command(8765, EXECUTABLE), runner.commands[-1])

    def test_install_rejects_bad_port_text_without_running(self) -> None:
        self.as_windows()
        runner = self.use_runner()
        for arguments in ([], [""], ["abc"], ["80"], ["65536"], ["8765 profile=public"], ["-1"], ["٨٧٦٥"], ["8765\n"], ["087650"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(firewall.EXIT_INVALID_PORT, firewall.cli_install(arguments))
        self.assertEqual([], runner.commands)

    def test_install_failure_exit_code(self) -> None:
        self.as_windows(elevated=False)
        self.use_runner()
        self.assertEqual(firewall.EXIT_FAILED, firewall.cli_install(["8765"]))

    def test_remove_exit_codes(self) -> None:
        self.as_windows()
        self.use_runner((0, _show_output_en()), (0, "Ok.\r\n"))
        self.assertEqual(firewall.EXIT_OK, firewall.cli_remove())
        self.as_windows(elevated=False)
        self.use_runner((0, _show_output_en()))
        self.assertEqual(firewall.EXIT_FAILED, firewall.cli_remove())


class LinuxTests(FirewallTestCase):
    def test_unsupported_platform_never_runs_commands(self) -> None:
        runner = self.use_runner()
        with mock.patch.object(firewall, "is_supported", lambda: False):
            self.assertIs(RuleState.UNKNOWN, firewall.query_rule().state)
            self.assertFalse(firewall.install_rule(8765, "/usr/bin/python3").ok)
            self.assertFalse(firewall.remove_rule().ok)
            self.assertEqual(firewall.EXIT_UNSUPPORTED, firewall.cli_install(["8765"]))
            self.assertEqual(firewall.EXIT_UNSUPPORTED, firewall.cli_remove())
            self.assertFalse(firewall.needs_elevation())
        self.assertEqual([], runner.commands)

    def test_is_supported_follows_platform(self) -> None:
        with mock.patch.object(firewall.sys, "platform", "linux"):
            self.assertFalse(firewall.is_supported())
            self.assertFalse(firewall.is_elevated())
            self.assertEqual(0, firewall._no_window_flags())
        with mock.patch.object(firewall.sys, "platform", "win32"):
            self.assertTrue(firewall.is_supported())

    def test_instructions_contain_exact_ufw_command(self) -> None:
        text = firewall.linux_instructions(8765, "192.168.1.37/24")
        self.assertIn("sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp", text)
        self.assertIn("sudo ufw delete allow from 192.168.1.0/24 to any port 8765 proto tcp", text)
        self.assertIn("Okul Zili değiştirmez", text)
        self.assertNotIn("Anywhere", text)

    def test_instructions_reject_bad_input(self) -> None:
        for port, subnet in (
            (80, "192.168.1.0/24"),
            (8765, "8.8.8.0/24"),
            (8765, "0.0.0.0/0"),
            (8765, "127.0.0.0/8"),
            (8765, "fd00::/64"),
            (8765, "okul"),
            (8765, "192.168.1.0/24; rm -rf /"),
        ):
            with self.subTest(port=port, subnet=subnet):
                with self.assertRaises(ValueError):
                    firewall.linux_instructions(port, subnet)


class InstallerTests(unittest.TestCase):
    def test_messages_are_turkish_sentences(self) -> None:
        for name in dir(firewall):
            if name.startswith("MESSAGE_"):
                self.assertTrue(getattr(firewall, name).endswith("."), name)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
