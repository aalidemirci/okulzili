from __future__ import annotations

import ast
from importlib import metadata
import io
from pathlib import Path
import re
import tarfile
import tempfile
import unittest
from unittest import mock

from okul_zili import __version__


ROOT = Path(__file__).resolve().parents[1]


# Çevrimdışı ilke denetimi (U11). Yasak kökler: adın kendisi ve tüm alt
# modülleri reddedilir ("http" → http, http.client, http.server…). Liste hem
# istemci hem sunucu/taşıma modüllerini kapsar; eşleşme tam ad ya da "ad."
# önekiyle yapılır, bu yüzden "html" veya "selectolax" gibi adlar etkilenmez.
_FORBIDDEN_NETWORK_MODULES = frozenset(
    {
        # istemciler
        "requests",
        "httpx",
        "aiohttp",
        "websockets",
        "urllib",
        "http",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "nntplib",
        "telnetlib",
        "xmlrpc",
        # sunucular ve taşıma katmanı
        "socket",
        "socketserver",
        "wsgiref",
        "ssl",
        "select",
        "selectors",
        "asyncio",
        # C düzeyi karşılıklar: yasak adı tek alt çizgiyle aşmasınlar.
        "_socket",
        "_ssl",
        # 3.12'de kaldırıldı ama desteklenen 3.10/3.11'de dinleyen sunucu kurar.
        "asyncore",
        "asynchat",
        "smtpd",
        # Listener(("0.0.0.0", port)) TCP dinleyicisi açar; managers onu kullanır.
        "multiprocessing.connection",
        "multiprocessing.managers",
        # yaygın üçüncü taraf istemciler
        "urllib3",
        "websocket",
        "pycurl",
        "paramiko",
    }
)
# 8.6: import düğümü dışındaki kaçış yolları — alt süreçle indirme aracı,
# WinINet. (webbrowser bilinçli istisna: yalnız kullanıcı tıklamasıyla dış
# bağlantı açar, bkz. MIMARI.md.)
_FORBIDDEN_NETWORK_TEXT = re.compile(r"\b(curl|wget|Invoke-WebRequest|WinHttp|WinINet|urlmon)\b")
# Dize içinde kalan (exec/eval) dinamik içe aktarma: modül adı desenin içinde
# sınırlanmaz, bütün olarak yakalanıp yasak listeyle karşılaştırılır. Eski
# desen adı önek olarak arayıp sonuna \b koyduğu için
# import_module('socketserver') gözden kaçıyordu. Gerçek çağrılar ayrıca AST
# ile denetlenir (üç tırnak, bitişik dize, anahtar sözcük argümanı).
_DYNAMIC_IMPORT_TEXT = re.compile(r"(?:\bimport_module|__import__)\s*\(\s*[rRbBuU]{0,2}['\"]([\w.]+)['\"]")
_DYNAMIC_IMPORT_NAMES = frozenset({"import_module", "__import__"})


def _is_forbidden_network_module(name: str) -> bool:
    return any(name == item or name.startswith(item + ".") for item in _FORBIDDEN_NETWORK_MODULES)


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _network_violations(text: str, label: str) -> list[str]:
    """Kaynak metnindeki ağ istemcisi/sunucusu izlerini listeler (boşsa temiz).

    Denetim bilinçli olarak sıkıdır; sözleşme öz-testte sabitlenmiştir:

    * Metin taraması yorumları ve dizeleri de kapsar (exec/eval kaçışı için);
      "curl" ya da import_module('socket') geçen bir YORUM da ihlaldir.
    * `import_module` / `__import__` adları yalnız doğrudan çağrı olarak ve
      sabit, mutlak, yasak olmayan bir modül adıyla kullanılabilir. Takma ad
      verme, değişkene atama, argüman olarak geçirme, adı dize olarak taşıma
      (getattr), değişkenli ya da göreli ad ve aynı adı taşıyan ilgisiz bir
      yöntemin değişkenle çağrılması reddedilir — paket dinamik içe aktarma
      kullanmaz, bu yüzden sıkılığın bedeli yoktur.
    """
    violations: list[str] = []
    for match in _FORBIDDEN_NETWORK_TEXT.finditer(text):
        violations.append(
            f"{label}: metin '{match.group(0)}' (satır {_line_of(text, match.start())}; yorum ve dizeler de taranır)"
        )
    for match in _DYNAMIC_IMPORT_TEXT.finditer(text):
        if _is_forbidden_network_module(match.group(1)):
            violations.append(
                f"{label}: metinde dinamik içe aktarma '{match.group(1)}' "
                f"(satır {_line_of(text, match.start())}; yorum ve dizeler de taranır)"
            )
    tree = ast.parse(text, filename=label)
    call_targets = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # Göreli içe aktarma paketin kendi modülüdür (from .http import x).
            if node.level or not node.module:
                continue
            # "from multiprocessing import connection" biçimi için modül + ad
            # birleşimi de denetlenir.
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            for alias in node.names:
                if alias.name in _DYNAMIC_IMPORT_NAMES and alias.asname not in (None, alias.name):
                    violations.append(
                        f"{label}: '{alias.name}' takma adla ('{alias.asname}') içe aktarılamaz (satır {node.lineno})"
                    )
        elif isinstance(node, ast.Call):
            function = node.func
            called = function.id if isinstance(function, ast.Name) else getattr(function, "attr", None)
            if called not in _DYNAMIC_IMPORT_NAMES:
                continue
            target = node.args[0] if node.args else None
            if target is None:
                target = next((keyword.value for keyword in node.keywords if keyword.arg == "name"), None)
            if isinstance(target, ast.Constant) and isinstance(target.value, str) and not target.value.startswith("."):
                # AST üç tırnaklı ve bitişik dizeleri tek sabit olarak verir.
                if _is_forbidden_network_module(target.value):
                    violations.append(f"{label}: dinamik içe aktarma '{target.value}' (satır {node.lineno})")
                continue
            # Adı çalışma anında kurulan ya da göreli (package= ile başka pakete
            # çözülebilen) içe aktarma denetlenemez. Aynı adlı ilgisiz bir
            # yöntemin değişkenle çağrılması da buraya düşer.
            violations.append(
                f"{label}: denetlenemeyen dinamik içe aktarma — '{called}' yalnız sabit ve mutlak "
                f"modül adıyla çağrılabilir (satır {node.lineno})"
            )
            continue
        elif isinstance(node, (ast.Name, ast.Attribute)):
            used = node.id if isinstance(node, ast.Name) else node.attr
            if used in _DYNAMIC_IMPORT_NAMES and isinstance(node.ctx, ast.Load) and id(node) not in call_targets:
                violations.append(
                    f"{label}: '{used}' çağrı dışında kullanılamaz (atama/argüman ile takma ad; satır {node.lineno})"
                )
            continue
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str) and node.value in _DYNAMIC_IMPORT_NAMES:
                violations.append(f"{label}: '{node.value}' adı dize olarak taşınamaz (satır {node.lineno})")
            continue
        else:
            continue
        violations.extend(f"{label}: {name}" for name in names if _is_forbidden_network_module(name))
    return violations


def _deb_data_names_and_md5sums(payload: bytes) -> tuple[list[str], str]:
    """Bir .deb'in data.tar.xz üye adlarını ve md5sums metnini döndürür."""
    members: dict[str, bytes] = {}
    offset = 8
    while offset < len(payload):
        header = payload[offset : offset + 60]
        size = int(header[48:58].decode("ascii").strip())
        offset += 60
        members[header[:16].decode("ascii").strip().rstrip("/")] = payload[offset : offset + size]
        offset += size + (size % 2)
    with tarfile.open(fileobj=io.BytesIO(members["data.tar.xz"]), mode="r:xz") as archive:
        names = archive.getnames()
    with tarfile.open(fileobj=io.BytesIO(members["control.tar.xz"]), mode="r:xz") as archive:
        md5sums = archive.extractfile("./md5sums").read().decode("utf-8")  # type: ignore[union-attr]
    return names, md5sums


class PackagingDefinitionTests(unittest.TestCase):
    def test_release_versions_are_synchronized(self) -> None:
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        installer = (ROOT / "packaging" / "windows" / "okul-zili.iss").read_text(encoding="utf-8")
        linux = (ROOT / "packaging" / "linux" / "control").read_text(encoding="utf-8")
        self.assertIn(f'version = "{__version__}"', project)
        self.assertIn(f'#define MyAppVersion "{__version__}"', installer)
        self.assertIn(f"Version: {__version__}", linux)
        # deb üreticileri sürümü koddan okur; belge sürümle birlikte güncellenir.
        from tools.build_deb import VERSION as deb_builder_version

        self.assertEqual(__version__, deb_builder_version)
        build_script = (ROOT / "packaging" / "linux" / "build-deb.sh").read_text(encoding="utf-8")
        self.assertIn("okul_zili.__version__", build_script)
        self.assertIn("okul-zili_${VERSION}_all.deb", build_script)
        setup_guide = (ROOT / "KURULUM.md").read_text(encoding="utf-8")
        self.assertIn(f"okul-zili_{__version__}_all.deb", setup_guide)
        self.assertIn(f"OkulZili-Kurulum-{__version__}.exe", setup_guide)
        # uv.lock de sürümü taşır; bayat kalmasın.
        self.assertIn(f'name = "okul-zili"\nversion = "{__version__}"', (ROOT / "uv.lock").read_text(encoding="utf-8"))
        release_notes = (ROOT / "SURUM-NOTLARI.md").read_text(encoding="utf-8")
        self.assertIn(f"## {__version__}", release_notes)

    def test_windows_installer_is_turkish_and_runs_sound_test_flow(self) -> None:
        script = (ROOT / "packaging" / "windows" / "okul-zili.iss").read_text(
            encoding="utf-8"
        )
        self.assertIn('Name: "turkish"', script)
        self.assertIn("Turkish.isl", script)
        self.assertIn("postinstall", script)
        self.assertIn("--otomatik-baslatmayi-kur", script)
        self.assertIn("uninstall-stop.ps1", script)
        self.assertIn('RunOnceId: "StopOkulZili"', script)
        spec = (ROOT / "packaging" / "windows" / "okul-zili.spec").read_text(encoding="utf-8")
        self.assertIn('"_cffi_backend"', spec)
        self.assertIn('okul-zili.ico', spec)
        self.assertIn('okul_zili/assets', spec)
        self.assertIn('assets/sounds/*.wav', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn('SetupIconFile=', script)
        self.assertIn('LICENSE', script)
        self.assertIn('NOTICE', script)
        # D13: görev kaydı kurulumu başlatan hesapta; yükseltmede çalışan uygulama durur.
        self.assertIn("ExecAsOriginalUser", script)
        # 0.8.0 hatası: görev yazılamadığında kurucu sessiz kalıyordu.
        self.assertIn("ResultCode <> 0", script)
        self.assertIn(r"{app}\install-task.ps1", script)  # [InstallDelete]
        self.assertIn("function PrepareToInstall", script)
        self.assertIn("VersionInfoVersion={#MyAppVersion}", script)
        self.assertIn("version=str(version_file)", spec)
        self.assertTrue((ROOT / "packaging" / "windows" / "make_version_info.py").is_file())
        task_script = (ROOT / "src" / "okul_zili" / "autostart.py").read_text(encoding="utf-8")
        self.assertIn("USERDOMAIN", task_script)
        build_script = (ROOT / "packaging" / "windows" / "build.ps1").read_text(encoding="utf-8")
        # D12: derleme yorumlayıcısı PATH'ten değil, sürüm ve modül denetimiyle seçilir.
        self.assertIn("(3, 12)", build_script)
        self.assertIn("make_version_info.py", build_script)
        self.assertNotIn('$python = "python"', build_script)

    def test_windows_logon_task_allows_battery_operation(self) -> None:
        script = (ROOT / "src" / "okul_zili" / "autostart.py").read_text(
            encoding="utf-8"
        )
        # Kullanıcısız AtLogOn yetkisiz bağlamda "Erişim engellendi" verir.
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn -User $user", script)
        self.assertIn("-AllowStartIfOnBatteries", script)
        self.assertIn("-DontStopIfGoingOnBatteries", script)
        self.assertIn("-StartWhenAvailable", script)
        self.assertIn("-RestartCount 5", script)
        self.assertIn("-RestartInterval", script)
        verifier = (ROOT / "tools" / "verify-windows-install.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("DisallowStartIfOnBatteries", verifier)
        self.assertIn("--ses-cihazi-kontrol", verifier)
        # 7.10: zaman aşımına düşen öz-test başarılı sayılmaz.
        self.assertIn("zaman aşımı", verifier)
        entrypoint = (ROOT / "packaging" / "windows" / "entrypoint.py").read_text(encoding="utf-8")
        self.assertIn("os._exit(3)", entrypoint)

        stop_script = (
            ROOT / "packaging" / "windows" / "uninstall-stop.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("GetFullPath", stop_script)
        self.assertIn("OrdinalIgnoreCase", stop_script)
        self.assertIn("Stop-Process -Id", stop_script)

    def test_linux_package_has_service_menu_autostart_and_audio_alternatives(self) -> None:
        service = (ROOT / "packaging" / "linux" / "okul-zili.service").read_text(
            encoding="utf-8"
        )
        menu = (ROOT / "packaging" / "linux" / "okul-zili.desktop").read_text(
            encoding="utf-8"
        )
        autostart = (
            ROOT / "packaging" / "linux" / "okul-zili-autostart.desktop"
        ).read_text(encoding="utf-8")
        control = (ROOT / "packaging" / "linux" / "control").read_text(
            encoding="utf-8"
        )
        self.assertIn("WantedBy=default.target", service)
        self.assertIn("Name=Okul Zili", menu)
        self.assertIn("Icon=okul-zili", menu)
        self.assertIn("X-GNOME-Autostart-enabled=true", autostart)
        self.assertIn("pipewire-bin | pulseaudio-utils | alsa-utils", control)
        verifier = (ROOT / "tools" / "verify-linux-install.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("systemctl --user cat okul-zili.service", verifier)
        self.assertIn("--ses-cihazi-kontrol", verifier)

    def test_linux_package_embeds_gui_dependencies(self) -> None:
        # K1: customtkinter/darkdetect/packaging Pardus depolarında yok;
        # temiz makinede ModuleNotFoundError yaşanmaması için her iki deb
        # üretim yolu da vendor/ kopyalarını gömer, doğrulama betiği
        # importlarını denetler.
        build_script = (ROOT / "packaging" / "linux" / "build-deb.sh").read_text(encoding="utf-8")
        verifier = (ROOT / "tools" / "verify-linux-install.sh").read_text(encoding="utf-8")
        launcher = (ROOT / "packaging" / "linux" / "okul-zili").read_text(encoding="utf-8")
        for name in ("customtkinter", "darkdetect", "packaging"):
            self.assertIn(f'vendor/{name}"', build_script)
            self.assertTrue((ROOT / "vendor" / name / "__init__.py").is_file())
        self.assertIn(
            "import okul_zili, tkinter, PIL, pystray, six, customtkinter, darkdetect, packaging",
            verifier,
        )
        # D10: gömülü kütüphaneler sistemin dist-packages dizinine yazılmaz;
        # başlatıcı ve doğrulama betiği aynı vendor yolunu kullanır.
        self.assertIn("/usr/lib/okul-zili/vendor", build_script)
        self.assertNotIn('vendor/packaging" "$BUILD_ROOT/usr/lib/python3/dist-packages', build_script)
        self.assertIn("/usr/lib/okul-zili/vendor", launcher)
        self.assertIn("PYTHONPATH", launcher)
        self.assertIn("PYTHONPATH=/usr/lib/okul-zili/vendor", verifier)
        self.assertIn("md5sums", build_script)
        self.assertIn("Installed-Size", build_script)

    def test_timezone_data_is_an_explicit_dependency(self) -> None:
        # D11: tzdata derleme makinesinde tesadüfen kurulu olduğu için çalışıyordu.
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        spec = (ROOT / "packaging" / "windows" / "okul-zili.spec").read_text(encoding="utf-8")
        control = (ROOT / "packaging" / "linux" / "control").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "testler.yml").read_text(encoding="utf-8")
        self.assertRegex(project, r'"tzdata>=')
        self.assertIn('collect_data_files("tzdata")', spec)
        self.assertIn("tzdata", control)
        # CI bağımlılıkları pyproject'ten kurar; ayrı bir liste ayrışamaz.
        self.assertIn("pip install -e .", workflow)

    def test_ci_matrix_covers_target_python_versions(self) -> None:
        # 8.5: Pardus 23 = 3.11, Ubuntu 22.04 = 3.10, Windows paketi = 3.12.
        workflow = (ROOT / ".github" / "workflows" / "testler.yml").read_text(encoding="utf-8")
        for version in ("3.10", "3.11", "3.12"):
            self.assertIn(f'"{version}"', workflow)
        self.assertIn("windows-latest", workflow)

    def test_vendored_customtkinter_matches_pinned_and_installed_version(self) -> None:
        # 8.3: Windows paketi pip kopyasını, Linux paketi vendor kopyasını taşır;
        # ikisi ayrışırsa arayüz iki platformda farklı davranır.
        vendored = re.search(r'__version__ = "([^"]+)"', (ROOT / "vendor" / "customtkinter" / "__init__.py").read_text(encoding="utf-8"))
        self.assertIsNotNone(vendored)
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'"customtkinter=={vendored.group(1)}"', project)  # type: ignore[union-attr]
        try:
            installed = metadata.version("customtkinter")
        except metadata.PackageNotFoundError:
            self.skipTest("customtkinter kurulu değil")
        self.assertEqual(vendored.group(1), installed)  # type: ignore[union-attr]

    def test_third_party_license_texts_cover_bundled_components(self) -> None:
        # 8.7: Windows paketine cffi ve tzdata, her iki pakete Roboto yazı tipi giriyor.
        licenses = {item.name for item in (ROOT / "THIRD_PARTY_LICENSES").iterdir()}
        for expected in ("tzdata-LICENSE.txt", "cffi-LICENSE.txt", "Roboto-LICENSE.txt", "packaging-LICENSE.txt"):
            self.assertIn(expected, licenses)

    def test_runtime_has_no_network_client_dependency(self) -> None:
        # Bilinçli üç istisna dışında hiçbir modül ağ istemcisi YA DA sunucusu
        # (dinleyen soket, HTTP sunucusu, TLS/soket çoklayıcı) içeremez:
        # sound_catalog yalnız yönetici onayıyla MEB indirmesi yapar,
        # time_check yalnız isteğe bağlı SNTP saat karşılaştırması yapar,
        # update_check yalnız okulapp.org'dan sürüm numarasını okur.
        # Yollar pakete göredir; tarama alt paketleri de kapsar (U11) — alt
        # pakete konan bir modül ad benzerliğiyle istisnaya giremez.
        allowed_sources = {"sound_catalog.py", "time_check.py", "update_check.py"}
        package_root = ROOT / "src" / "okul_zili"
        scanned: set[str] = set()
        violations: list[str] = []
        for source in sorted(package_root.rglob("*.py")):
            relative = source.relative_to(package_root)
            if "__pycache__" in relative.parts:
                continue
            label = relative.as_posix()
            scanned.add(label)
            if label in allowed_sources:
                continue
            violations.extend(_network_violations(source.read_text(encoding="utf-8"), label))
        self.assertEqual([], violations)
        # İstisna listesi bayatlamasın: adı geçen her modül gerçekten var.
        self.assertEqual(set(), allowed_sources - scanned)

    def test_network_checker_flags_server_and_dynamic_imports(self) -> None:
        # U11: denetleyicinin kendisi sınanır; sunucu/taşıma modülleri ve
        # dinamik içe aktarma biçimleri yakalanmalıdır.
        flagged = (
            "import http.server\n",
            "import http\n",
            "import http.client as istemci\n",
            "from http import server\n",
            "from socketserver import TCPServer\n",
            "import socketserver\n",
            "import os, ssl\n",
            "import select\n",
            "import selectors\n",
            "from wsgiref.simple_server import make_server\n",
            "import telnetlib, poplib\n",
            "import imaplib\n",
            "import nntplib\n",
            "import websockets\n",
            "import aiohttp\n",
            "import asyncio\n",
            "import urllib.request\n",
            "import importlib\nimportlib.import_module(\"ssl\")\n",
            # Denetimde kaçtığı görülen biçim: eski desenin sondaki \\b'si
            # 'socket' + 'server' birleşiminde eşleşmiyordu.
            "from importlib import import_module\nimport_module('socketserver')\n",
            "import_module( 'http.server' )\n",
            "__import__('socket')\n",
            "modul = __import__(\"http.server\", fromlist=['x'])\n",
            # Sabit ad AST ile denetlenir: üç tırnak, bitişik dize ve anahtar
            # sözcük argümanı metin desenine takılmaz ama modülü yükler.
            "from importlib import import_module\nimport_module('''socket''')\n",
            "from importlib import import_module\nimport_module('soc' 'ket')\n",
            '__import__("""http.server""")\n',
            "import importlib\nimportlib.import_module(name='ssl')\n",
            # Adı çalışma anında kurulan içe aktarma denetlenemez; reddedilir.
            "import importlib\nad = 'so' + 'cket'\nimportlib.import_module(ad)\n",
            "__import__(ad)\n",
            # Göreli ad package= ile başka pakete çözülebilir (http.client).
            "import importlib\nimportlib.import_module('.client', 'http')\n",
            # Takma adla dinamik içe aktarma.
            "from importlib import import_module as im\nim('socket')\n",
            "from builtins import __import__ as yukle\nyukle('socket')\n",
            "yukle = __import__\nyukle('socket')\n",
            "import importlib\nyukle = importlib.import_module\nyukle('socket')\n",
            "from importlib import import_module\nlist(map(import_module, ['socket']))\n",
            "import builtins\ngetattr(builtins, '__import__')('socket')\n",
            # C düzeyi karşılıklar, 3.10/3.11 sunucu modülleri, IPC dinleyicisi
            # ve yaygın üçüncü taraf istemciler.
            "import _socket\n",
            "import _ssl\n",
            "import asyncore\n",
            "import asynchat\n",
            "import smtpd\n",
            "from multiprocessing.connection import Listener\n",
            "from multiprocessing import connection\n",
            "import multiprocessing.connection\n",
            "from multiprocessing.managers import BaseManager\n",
            "import urllib3\n",
            "import websocket\n",
            "import pycurl\n",
            "import paramiko\n",
            # BİLİNÇLİ SIKILIK (sözleşme): aynı adı taşıyan ilgisiz bir yöntemin
            # değişkenle çağrılması ve yasak izi taşıyan YORUM da ihlaldir.
            # Paket dinamik içe aktarma kullanmadığı için bedeli yoktur; hata
            # iletisi satırı ve nedeni söyler.
            "class A:\n    def import_module(self, x):\n        return x\nA().import_module(x)\n",
            "# import_module('socket') kullanma\n",
            "x = 1  # curl ile indirme yapma\n",
            # Metin içinde kalan dinamik içe aktarma (exec/eval kaçışı).
            "exec(\"__import__('ssl')\")\n",
            "import subprocess\nsubprocess.run(['curl', 'https://ornek.invalid'])\n",
            "komut = 'Invoke-WebRequest -Uri x'\n",
        )
        for text in flagged:
            with self.subTest(kaynak=text):
                self.assertNotEqual([], _network_violations(text, "ornek.py"))

        # İleti nedeni ve satırı söyler; yorum kaynaklı kırılma anlaşılır olsun.
        self.assertIn("satır 2", _network_violations("x = 1\n# wget\n", "ornek.py")[0])
        self.assertIn("yorum ve dizeler de taranır", _network_violations("# wget\n", "ornek.py")[0])
        self.assertIn("takma adla", _network_violations("from importlib import import_module as im\n", "ornek.py")[0])

        # İlgisiz adlar yanlışlıkla yasaklanmaz.
        clean = (
            "from importlib import import_module\nimport_module('json')\n",
            "import importlib\nimportlib.import_module(name='json')\n",
            "from os import path\nfrom multiprocessing import cpu_count\n",
            "import socket_yardimcisi\nimport _sockets\n",
            "import os\nimport json\nfrom pathlib import Path\n",
            "import html\nimport html.parser\n",
            "import selectolax\n",
            "from . import http\n",
            "from .socket import yardimci\n",
            "from .. import ssl as yerel\n",
            "import importlib\nimportlib.import_module('json')\n",
            "__import__('os')\n",
            "ad_alani = '{http://schemas.microsoft.com/windows/2004/02/mit/task}'\n",
            "def select(ogeler):\n    return ogeler\nsecim = select([1])\nsocket_adi = 'x'\n",
        )
        for text in clean:
            with self.subTest(kaynak=text):
                self.assertEqual([], _network_violations(text, "ornek.py"))

    _NESTED_PACKAGE_FILES = [
        "__init__.py",
        "alt/__init__.py",
        "alt/derin/__init__.py",
        "alt/derin/yaprak.py",
        "alt/modul.py",
        "alt/py.typed",
        "alt/sablon.json",
        "app.py",
        "assets/icon.png",
        "assets/sounds/zil.wav",
        "assets/yardimci.py",
    ]

    def _write_nested_package(self, package: Path) -> None:
        (package / "alt" / "derin").mkdir(parents=True)
        (package / "__pycache__").mkdir()
        (package / "alt" / "__pycache__").mkdir()
        (package / "assets" / "sounds").mkdir(parents=True)
        # alt/sablon.json ve alt/py.typed: cp -R ile eşdeğerlik için alt
        # paketteki veri dosyaları da girer. assets/yardimci.py: assets
        # altındaki .py yalnız bir kez listelenir.
        for name in self._NESTED_PACKAGE_FILES:
            (package / name).write_bytes(b"")
        # Pakete girmemesi gereken artıklar.
        (package / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"")
        (package / "alt" / "__pycache__" / "onbellek.py").write_bytes(b"")
        (package / "alt" / "bayat.pyc").write_bytes(b"")
        (package / "alt" / "bayat.pyo").write_bytes(b"")

    def test_deb_builder_collects_nested_package_modules(self) -> None:
        # U11: build_deb.py yalnız üst düzey *.py aldığında alt paketler .deb'e
        # girmiyordu; build-deb.sh ise ağacı cp -R ile kopyalar. Toplayıcı
        # __pycache__ ve *.pyc/*.pyo dışındaki TÜM dosyaları verir; böylece alt
        # pakete konan veri dosyası iki üretim yolunda da pakete girer.
        from tools.build_deb import collect_package_sources

        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "okul_zili"
            self._write_nested_package(package)
            collected = collect_package_sources(package)
            self.assertEqual(self._NESTED_PACKAGE_FILES, [relative for _source, relative in collected])
            for source, relative in collected:
                self.assertEqual(package / relative, source)
                self.assertTrue(source.is_file())

        # Gerçek paket: toplanan liste kaynak ağacındaki tüm dosyaları kapsar.
        package_root = ROOT / "src" / "okul_zili"
        expected = {
            item.relative_to(package_root).as_posix()
            for item in package_root.rglob("*")
            if item.is_file() and "__pycache__" not in item.parts and item.suffix not in (".pyc", ".pyo")
        }
        collected_real = [relative for _source, relative in collect_package_sources(package_root)]
        self.assertEqual(expected, set(collected_real))
        self.assertEqual(len(collected_real), len(set(collected_real)))
        self.assertIn("__init__.py", expected)
        self.assertIn("assets/sounds/meb-ogretmen.wav", expected)
        # Kabuk betiği ağacı bütün olarak kopyalar ve aynı artıkları ayıklar.
        build_script = (ROOT / "packaging" / "linux" / "build-deb.sh").read_text(encoding="utf-8")
        self.assertIn('cp -R "$PROJECT_ROOT/src/okul_zili"', build_script)
        self.assertIn("-name __pycache__", build_script)
        self.assertIn("-name '*.py[co]'", build_script)

    def test_deb_builder_maps_nested_package_files_to_archive_paths(self) -> None:
        # Alt paket dosyaları arşive GÖRELİ yoluyla girer; yalnız dosya adı
        # kullanılırsa alt/__init__.py üst düzey __init__.py'yi ezer ve paket
        # Pardus'ta açılmaz.
        from tools.build_deb import package_data_entries

        prefix = "./usr/lib/python3/dist-packages/okul_zili/"
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "okul_zili"
            self._write_nested_package(package)
            entries = package_data_entries(package)
            self.assertEqual([prefix + name for name in self._NESTED_PACKAGE_FILES], [entry[1] for entry in entries])
            for source, name, mode, inline in entries:
                self.assertEqual(package / name[len(prefix):], source)
                self.assertEqual(0o644, mode)
                self.assertIsNone(inline)

    def test_deb_build_takes_package_files_from_the_tested_helper(self) -> None:
        # build() paket dosyalarını package_data_entries üzerinden alır; satır
        # yeniden glob("*.py")'ye dönerse ya da paket dosyaları ikinci bir
        # döngüyle de eklenirse bu test kırılır.
        from tools import build_deb

        prefix = "./usr/lib/python3/dist-packages/okul_zili/"
        marker = prefix + "alt/derin/isaret.py"
        requested: list[Path] = []

        def fake_entries(package_root: Path) -> list[tuple[Path | None, str, int, bytes | None]]:
            requested.append(package_root)
            return [(None, marker, 0o644, b"# isaret\n")]

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "okul-zili.deb"
            with mock.patch.object(build_deb, "package_data_entries", side_effect=fake_entries):
                build_deb.build(ROOT, output)
            names, md5sums = _deb_data_names_and_md5sums(output.read_bytes())
        self.assertEqual([ROOT / "src" / "okul_zili"], requested)
        self.assertEqual([marker], [name for name in names if name.startswith(prefix)])
        self.assertIn("  " + marker[2:] + "\n", md5sums)

    def test_deb_build_rejects_duplicate_archive_members(self) -> None:
        # Aynı tar üyesi iki kez yazılırsa md5sums da çift satır taşır; sessizce
        # paket üretmek yerine derleme durur ve çıktı dosyası yazılmaz.
        from tools import build_deb

        duplicate = "./usr/bin/okul-zili"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "okul-zili.deb"
            with mock.patch.object(build_deb, "package_data_entries", return_value=[(None, duplicate, 0o644, b"x")]):
                with self.assertRaises(ValueError) as caught:
                    build_deb.build(ROOT, output)
            self.assertIn(duplicate, str(caught.exception))
            self.assertFalse(output.exists())

    def test_application_sources_do_not_contain_common_english_ui_commands(self) -> None:
        forbidden = re.compile(
            r"\b(Cancel|Save|Settings|Exit|Error|Warning|Ready|Play|Stop|Next|Open|Close)\b"
        )
        violations: list[str] = []
        for filename in ("app.py", "dialogs.py", "tray.py"):
            source = ROOT / "src" / "okul_zili" / filename
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node.value.endswith(".TLabel"):
                        continue
                    if forbidden.search(node.value):
                        violations.append(f"{filename}: {node.value}")
        self.assertEqual([], violations)


if __name__ == "__main__":
    unittest.main()
