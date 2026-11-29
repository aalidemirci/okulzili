"""Yerel ağ paneli için Windows Güvenlik Duvarı kuralı (Faz 11, madde 11.4).

Panel yerel ağa açıldığında Windows, dışarıdan gelen bağlantıyı güvenlik
duvarında durdurur. Gereken tek kuralı kurucu değil uygulama yazar ve siler;
böylece kural yalnız yönetici paneli ağa açmaya karar verdiğinde vardır.

Kuralın biçimi sabittir ve gevşetilemez:

* yalnız **Özel** ve **Etki alanı** ağ profili (Ortak profil asla),
* karşı adres yalnız **yerel alt ağ** (``remoteip=localsubnet``),
* yalnız TCP ve yalnız seçili tek kapı,
* yalnız çalışan program (paketli ``OkulZili.exe``).

Kural yazmak ve silmek yönetici izni ister; arayüz bunun için uygulamayı
``--guvenlik-duvari-kur <kapı>`` / ``--guvenlik-duvari-kaldir`` ile yükseltilmiş
(UAC) alt süreç olarak başlatır. Kuralın durumu yükseltme gerektirmeyen
``netsh … show rule`` sorgusuyla okunur.

Durum sorgusunda ``netsh`` seçildi, PowerShell ``Get-NetFirewallRule`` değil:
PowerShell dilden bağımsız nesne döndürür ama açılışı ve NetSecurity modülünün
yüklenmesi saniyeler sürer, yürütme ilkesi/kısıtlı dil kipiyle engellenebilir;
``netsh`` her Windows 10/11'de vardır ve anında yanıt verir. ``netsh`` çıktısının
alan adları Windows diline çevrilidir; bu yüzden ayrıştırma alan ADINA değil
yapıya bakar (kural adını taşıyan satır + çizgi satırı + sabit alan sırası).
Güvenilir biçimde ayrıştırılamayan çıktı "bilinmiyor" sayılır; modül asla
kanıtsız "kural var" demez.

Linux'ta otomatik değişiklik yapılmaz: yalnız yöneticinin ne yapacağını anlatan
metin üretilir (``linux_instructions``).

Bu modül Tk'sizdir ve ağ modülü içe aktarmaz; yalnız ``subprocess`` kullanır.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import ipaddress
import json
import logging
import os
import subprocess
import sys
from typing import Sequence

from .remote_access import validate_port

# Kural adı bilerek ASCII'dir: netsh çıktısı konsolun OEM kod sayfasıyla gelir
# ve Türkçe harf taşıyan ad kod sayfasına göre farklı okunabilirdi. Aynı ad
# kaldırıcıda da (packaging/windows/okul-zili.iss) yazılıdır; test eşler.
RULE_NAME = "Okul Zili Yerel Ag Paneli"
RULE_PROFILES = "private,domain"
RULE_REMOTE_ADDRESS = "localsubnet"

INSTALL_FLAG = "--guvenlik-duvari-kur"
REMOVE_FLAG = "--guvenlik-duvari-kaldir"

QUERY_TIMEOUT_SECONDS = 10.0
CHANGE_TIMEOUT_SECONDS = 30.0
_LOG_OUTPUT_LIMIT = 400

# Komut satırı çıkış kodları (yükseltilmiş alt süreç bunlarla sonuç bildirir).
EXIT_OK = 0
EXIT_FAILED = 15
EXIT_INVALID_PORT = 16
EXIT_UNSUPPORTED = 17

MESSAGE_UNSUPPORTED = (
    "Güvenlik duvarı kuralı yalnız Windows'ta otomatik yazılır. "
    "Bu bilgisayarda kuralı yöneticinin elle eklemesi gerekir."
)
MESSAGE_NEEDS_ELEVATION = (
    "Güvenlik duvarı kuralını değiştirmek için yönetici izni gerekir. "
    "Windows izin penceresinde “Evet”i seçin."
)
MESSAGE_ELEVATION_DECLINED = (
    "Yönetici izni verilmedi; güvenlik duvarı kuralı değiştirilmedi."
)
MESSAGE_ELEVATION_STARTED = (
    "Yönetici izni istendi. İzin verildikten birkaç saniye sonra kuralın durumu yenilenir."
)
MESSAGE_RULE_MISSING = (
    "Güvenlik duvarı kuralı yok. Ağdaki diğer cihazlar panele ulaşamayabilir."
)
MESSAGE_RULE_UNKNOWN = (
    "Güvenlik duvarı kuralının durumu okunamadı. Windows Güvenlik Duvarı "
    "ayarlarından “Okul Zili Yerel Ag Paneli” kuralına elle bakın."
)
MESSAGE_REMOVED = "Güvenlik duvarı kuralı kaldırıldı."
MESSAGE_ALREADY_ABSENT = "Güvenlik duvarı kuralı zaten yok."


class RuleState(Enum):
    """Kuralın varlığı; ``UNKNOWN`` asla "var" gibi yorumlanmamalıdır."""

    PRESENT = "var"
    ABSENT = "yok"
    UNKNOWN = "bilinmiyor"


@dataclass(frozen=True, slots=True)
class RuleStatus:
    """Kural sorgusunun sonucu.

    ``port`` ve ``public_profile`` yalnız çıktı güvenle ayrıştırılabildiğinde
    doludur; ``None`` "bilinmiyor" demektir (yanlış bilgi verilmez).
    ``usable``: kural ETKİN, GELEN yönlü ve İZİN VER eylemli mi? ``False`` =
    kesin olarak değil (devre dışı bırakılmış, "engelle"ye çevrilmiş ya da giden
    yönlü); ``None`` = bu alanlar tanınamadı. Yalnız ``True`` "uygun" sayılır.
    """

    state: RuleState
    detail: str
    port: int | None = None
    local_subnet_only: bool | None = None
    public_profile: bool | None = None
    rule_count: int = 0
    usable: bool | None = True

    @property
    def present(self) -> bool:
        return self.state is RuleState.PRESENT

    def matches(self, port: int) -> bool:
        """Kural var mı, işler durumda mı ve kesin olarak bu kapı için mi yazılmış?"""
        return (
            self.state is RuleState.PRESENT
            and self.rule_count == 1
            and self.port == port
            and self.usable is True
        )


@dataclass(frozen=True, slots=True)
class FirewallResult:
    """Kural yazma/silme işleminin sonucu; ``message`` kullanıcıya gösterilir."""

    ok: bool
    message: str
    needs_elevation: bool = False


@dataclass(frozen=True, slots=True)
class ElevatedCommand:
    """Yükseltilmiş yeniden başlatma için program ve bağımsız değişkenleri."""

    executable: str
    arguments: tuple[str, ...]

    @property
    def parameters(self) -> str:
        """ShellExecute'un beklediği tek satırlık, doğru tırnaklanmış biçim."""
        return subprocess.list2cmdline(list(self.arguments))


def is_supported() -> bool:
    """Kuralı uygulamanın kendisi yazabilir mi? (Yalnız Windows.)"""
    return sys.platform == "win32"


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def program_path() -> str:
    """Kuralın bağlanacağı program: paketli kurulumda ``OkulZili.exe``.

    Kaynaktan çalıştırmada bu, Python yorumlayıcısıdır (geliştirici ortamı).
    """
    return os.path.abspath(sys.executable)


# --- Komut satırları --------------------------------------------------------


def show_rule_command() -> list[str]:
    return ["netsh", "advfirewall", "firewall", "show", "rule", f"name={RULE_NAME}"]


def delete_rule_command() -> list[str]:
    return ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={RULE_NAME}"]


def add_rule_command(port: int, program: str | None = None) -> list[str]:
    """Kuralı yazan ``netsh`` bağımsız değişkenleri (kabuk kullanılmaz)."""
    port = validate_port(port)
    program = program or program_path()
    if not program or any(character in program for character in '"\r\n\x00'):
        raise ValueError("Program yolu geçersiz.")
    return [
        "netsh",
        "advfirewall",
        "firewall",
        "add",
        "rule",
        f"name={RULE_NAME}",
        "dir=in",
        "action=allow",
        "enable=yes",
        "protocol=TCP",
        f"localport={port}",
        f"profile={RULE_PROFILES}",
        f"remoteip={RULE_REMOTE_ADDRESS}",
        f"program={program}",
    ]


@dataclass(frozen=True, slots=True)
class _Completed:
    returncode: int | None
    output: str
    error: str = ""


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    # netsh çıktısı konsolun OEM kod sayfasıyladır (Türkçe Windows'ta cp857).
    return data.decode("oem" if sys.platform == "win32" else "utf-8", errors="replace")


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LOG_OUTPUT_LIMIT else text[:_LOG_OUTPUT_LIMIT] + "…"


LOG_EVENT = "guvenlik_duvari_komutu"
# Durum sorgusu sistem kontrolünde düzenli yinelenir; aynı sonuç günlüğe bir kez yazılır.
_last_logged_query: tuple[int | None, str] | None = None


def _log(level: str, message: str, **details: object) -> None:
    """Olay günlüğüyle aynı biçimde (tek satır JSON) kayıt yazar.

    Günlük dosyası JSON satırlarıdır; düz metin satırı pilot günlük çözümlemesinde
    "bozuk satır" sayılırdı. Kayıt ``panel_`` önekli değildir: denetim izine düşmez.
    """
    payload = {
        **details,
        "mesaj": message,
        "zaman": datetime.now().astimezone().isoformat(timespec="seconds"),
        "seviye": level,
        "olay": LOG_EVENT,
    }
    logger = logging.getLogger("okul_zili")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if level == "bilgi":
        logger.info(text)
    else:
        logger.warning(text)


def _run(
    command: Sequence[str],
    timeout: float,
    *,
    label: str | None = None,
    log_output: bool = True,
) -> _Completed:
    """Tek alt süreç kapısı: liste bağımsız değişken, kabuk yok, zaman aşımı.

    ``log_output=False``: çıktı günlüğe yazılmaz (düzenli yinelenen salt okuma
    sorguları; sonucu çağıran yorumlayıp gerekirse kendisi yazar). Hata yine yazılır.
    """
    global _last_logged_query
    if label is not None:
        command_label = label
    else:
        command_label = " ".join(command[3:5])
    try:
        completed = subprocess.run(
            list(command),
            capture_output=True,
            timeout=timeout,
            check=False,
            shell=False,
            creationflags=_no_window_flags(),
        )
    except subprocess.TimeoutExpired:
        _log("uyarı", "Güvenlik duvarı komutu zaman aşımına uğradı.", komut=command_label)
        return _Completed(None, "", "Komut zamanında yanıt vermedi.")
    except (OSError, subprocess.SubprocessError) as exc:
        _log("uyarı", f"Güvenlik duvarı komutu çalıştırılamadı: {_clip(str(exc))}", komut=command_label)
        return _Completed(None, "", f"Komut çalıştırılamadı: {exc}")
    output = _decode(completed.stdout) + _decode(completed.stderr)
    if not log_output:
        return _Completed(completed.returncode, output)
    clipped = _clip(output)
    is_query = list(command[3:4]) == ["show"]
    outcome = (completed.returncode, clipped)
    if not is_query or outcome != _last_logged_query:
        if is_query:
            _last_logged_query = outcome
        _log("bilgi", clipped, komut=" ".join(command[3:5]), kod=completed.returncode)
    return _Completed(completed.returncode, output)


# --- Durum sorgusu ----------------------------------------------------------

# Profil adları dile göre çevrilidir; yalnız tanınan sözcüklerle karar verilir,
# tanınmayan sözcük "bilinmiyor" sonucunu verir.
_PUBLIC_PROFILE_WORDS = frozenset({"public", "ortak", "genel"})
_NON_PUBLIC_PROFILE_WORDS = frozenset({"private", "domain", "özel", "ozel", "etki alanı", "etki alani"})

# netsh "show rule" (verbose olmadan) alanları her dilde aynı sırayla yazar:
# ad, etkin, yön, profiller, gruplandırma, yerel IP, uzak IP, protokol,
# yerel kapı, uzak kapı, kenar geçişi, eylem.
_FIELD_ENABLED = 1
_FIELD_DIRECTION = 2
_FIELD_PROFILES = 3
_FIELD_REMOTE_IP = 6
_FIELD_PROTOCOL = 7
_FIELD_LOCAL_PORT = 8
_FIELD_ACTION = 11
_FIELD_COUNT = 12

# Etkin / yön / eylem alanlarının değerleri de dile göre çevrilidir. Yalnız
# tanınan sözcüklerle karar verilir: tanınan olumsuz değer "kesin kullanılamaz",
# tanınmayan değer "bilinmiyor" demektir (ikisi de "uygun" sayılmaz).
_WORDS_YES = frozenset({"yes", "evet"})
_WORDS_NO = frozenset({"no", "hayır", "hayir"})
_WORDS_IN = frozenset({"in", "gelen", "içeri", "iceri", "giriş", "giris"})
_WORDS_OUT = frozenset({"out", "giden", "dışarı", "disari", "çıkış", "cikis"})
_WORDS_ALLOW = frozenset({"allow", "izin ver"})
_WORDS_BLOCK = frozenset({"block", "engelle", "bypass", "atla"})


def _fold(text: str) -> str:
    # "İzin Ver" küçültülünce "i" + birleşen nokta olur; nokta atılır.
    return " ".join(text.replace("İ", "i").casefold().replace("\u0307", "").split())


def _tristate(text: str, positive: frozenset[str], negative: frozenset[str]) -> bool | None:
    word = _fold(text)
    if word in positive:
        return True
    if word in negative:
        return False
    return None


def _value(line: str) -> str:
    return line.split(":", 1)[1].strip() if ":" in line else ""


def _is_rule_line(line: str) -> bool:
    return ":" in line and _value(line) == RULE_NAME


def _is_dash_line(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 10 and set(stripped) == {"-"}


def _rule_blocks(lines: list[str]) -> list[list[str]]:
    """Adı bizim kuralımız olan blokların alan değerleri (sırayla)."""
    blocks: list[list[str]] = []
    index = 0
    while index < len(lines) - 1:
        if _is_rule_line(lines[index]) and _is_dash_line(lines[index + 1]):
            values = [RULE_NAME]
            cursor = index + 2
            while cursor < len(lines) and lines[cursor].strip() and ":" in lines[cursor]:
                if cursor + 1 < len(lines) and _is_dash_line(lines[cursor + 1]):
                    break  # sonraki kuralın ad satırı
                values.append(_value(lines[cursor]))
                cursor += 1
            blocks.append(values)
            index = cursor
        else:
            index += 1
    return blocks


def _public_profile(text: str) -> bool | None:
    words = [word.strip().casefold() for word in text.split(",") if word.strip()]
    if not words:
        return None
    if any(word in _PUBLIC_PROFILE_WORDS for word in words):
        return True
    if all(word in _NON_PUBLIC_PROFILE_WORDS for word in words):
        return False
    return None


def parse_show_rule(returncode: int | None, output: str) -> RuleStatus:
    """``netsh … show rule name=…`` çıktısını dilden bağımsız yorumlar.

    * Çıkış kodu 0 ve kural adını taşıyan satır + altında çizgi satırı → VAR.
    * Çıkış kodu sıfırdan farklı ve çıktı tek satırlık bir ileti ("ölçütlere
      uyan kural yok") → YOK.
    * Geri kalan her şey (hizmet hatası, boş çıktı, tanınmayan biçim) →
      BİLİNMİYOR.
    """
    if returncode is None:
        return RuleStatus(RuleState.UNKNOWN, MESSAGE_RULE_UNKNOWN)
    lines = [line.rstrip() for line in output.replace("\r", "").split("\n")]
    blocks = _rule_blocks(lines)
    if returncode == 0 and blocks:
        port: int | None = None
        local_subnet: bool | None = None
        public: bool | None = None
        usable: bool | None = None
        problems: list[str] = []
        if len(blocks) == 1 and len(blocks[0]) == _FIELD_COUNT:
            fields = blocks[0]
            enabled = _tristate(fields[_FIELD_ENABLED], _WORDS_YES, _WORDS_NO)
            inbound = _tristate(fields[_FIELD_DIRECTION], _WORDS_IN, _WORDS_OUT)
            allows = _tristate(fields[_FIELD_ACTION], _WORDS_ALLOW, _WORDS_BLOCK)
            if enabled is False:
                problems.append("devre dışı bırakılmış")
            if inbound is False:
                problems.append("gelen değil giden bağlantılar için yazılmış")
            if allows is False:
                problems.append("izin vermiyor (engelliyor)")
            if problems:
                usable = False
            elif enabled and inbound and allows:
                usable = True
            if fields[_FIELD_PROTOCOL].upper() == "TCP" and fields[_FIELD_LOCAL_PORT].isascii() and fields[_FIELD_LOCAL_PORT].isdigit():
                port = int(fields[_FIELD_LOCAL_PORT])
            remote = fields[_FIELD_REMOTE_IP].casefold()
            if remote == RULE_REMOTE_ADDRESS:
                local_subnet = True
            elif remote[:1].isdigit():
                local_subnet = False
            public = _public_profile(fields[_FIELD_PROFILES])
        if len(blocks) > 1:
            detail = (
                f"Aynı adla {len(blocks)} güvenlik duvarı kuralı var; "
                "kuralı kaldırıp yeniden kurun."
            )
        elif port is None:
            detail = "Güvenlik duvarı kuralı var (kapı numarası okunamadı)."
        else:
            detail = f"Güvenlik duvarı kuralı var (kapı {port})."
        if public:
            detail += " UYARI: kural Ortak ağ profilini de kapsıyor; kaldırıp yeniden kurun."
        if local_subnet is False:
            detail += " UYARI: kural yerel alt ağla sınırlı değil; kaldırıp yeniden kurun."
        if problems:
            detail += (
                f" UYARI: kural {', '.join(problems)}; bu hâliyle ağdaki cihazlar panele "
                "ulaşamaz. “Kuralı güncelle” ile yeniden kurun."
            )
        elif usable is None and len(blocks) == 1:
            detail += (
                " Kuralın etkin, gelen yönlü ve izin verir durumda olduğu okunamadı; emin "
                "olmak için “Kuralı güncelle” ile yeniden kurun."
            )
        return RuleStatus(
            RuleState.PRESENT, detail, port, local_subnet, public, len(blocks), usable
        )
    non_empty = [line for line in lines if line.strip()]
    if returncode != 0 and len(non_empty) == 1 and not blocks:
        return RuleStatus(RuleState.ABSENT, MESSAGE_RULE_MISSING)
    return RuleStatus(RuleState.UNKNOWN, MESSAGE_RULE_UNKNOWN)


def query_rule() -> RuleStatus:
    """Kuralın durumunu yönetici izni istemeden okur."""
    if not is_supported():
        return RuleStatus(RuleState.UNKNOWN, MESSAGE_UNSUPPORTED)
    completed = _run(show_rule_command(), QUERY_TIMEOUT_SECONDS)
    return parse_show_rule(completed.returncode, completed.output)


# --- Etkin ağ profili (Ortak / Özel / Etki alanı) ---------------------------
#
# Kural yalnız Özel ve Etki alanı profilinde geçerlidir. Seçili adresin bağlı
# olduğu ağ "Ortak" ise o profilde programa uyan kural yoktur; ağda dinlemeye
# başlamak Windows'un "erişime izin ver" penceresini (Ortak ağlar işaretli)
# açabilir ve oradaki "izin ver" programa geniş izin yazar. Bu yüzden ağ
# dinleyicisi Ortak profilde açılmaz.
#
# Profil, ARAYÜZ başına tutulur; ``netsh advfirewall show currentprofile`` yalnız
# etkin profillerin listesini (dile çevrili başlıklarla) verir ve hangi adresin
# hangi profilde olduğunu söylemez. Bu yüzden yükseltme istemeyen tek bir
# PowerShell sorgusu kullanılır: her IPv4 adresi ve arayüzünün ağ profili,
# SAYI olarak (0 = Ortak, 1 = Özel, 2 = Etki alanı; dilden bağımsız). Sorgu
# yalnız okur; adres komuta yazılmaz (komut sabittir).


class NetworkCategory(Enum):
    """Seçili adresin ağ profili; ``UNKNOWN`` engel sayılmaz, uyarı gösterilir."""

    PUBLIC = "ortak"
    PRIVATE = "ozel"
    DOMAIN = "etki_alani"
    UNKNOWN = "bilinmiyor"


PROFILE_QUERY_TIMEOUT_SECONDS = 30.0
_CATEGORY_BY_NUMBER = {0: NetworkCategory.PUBLIC, 1: NetworkCategory.PRIVATE, 2: NetworkCategory.DOMAIN}
_PROFILE_SCRIPT = (
    "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { "
    "$c = @(Get-NetConnectionProfile -InterfaceIndex $_.InterfaceIndex "
    "-ErrorAction SilentlyContinue | ForEach-Object { [int]$_.NetworkCategory }); "
    "'{0} {1}' -f $_.IPAddress, ($c -join ',') }"
)


def network_profile_command() -> list[str]:
    """Adres → ağ profili sorgusu (salt okunur, yükseltme istemez, sabit metin)."""
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PROFILE_SCRIPT]


def parse_network_profiles(returncode: int | None, output: str) -> dict[str, tuple[int, ...]] | None:
    """Sorgu çıktısı → ``{adres: (profil sayıları…)}``; çıktı güvenilmezse ``None``.

    Her satır ``<IPv4> <sayı[,sayı…]>`` biçimindedir; profili olmayan arayüzde
    sayı kısmı boştur. Tanınmayan satırlar atlanır.
    """
    if returncode != 0:
        return None
    result: dict[str, tuple[int, ...]] = {}
    for line in output.replace("\r", "").split("\n"):
        parts = line.strip().split(None, 1)
        if not parts:
            continue
        try:
            address = str(ipaddress.IPv4Address(parts[0]))
        except ValueError:
            continue
        numbers: list[int] = []
        for word in (parts[1] if len(parts) > 1 else "").split(","):
            word = word.strip()
            if word.isascii() and word.isdigit():
                numbers.append(int(word))
        result[address] = tuple(numbers)
    return result if result else None


def category_for(address: str, profiles: dict[str, tuple[int, ...]] | None) -> NetworkCategory:
    """Seçili adresin profili. Birden çok profil varsa en kısıtlısı (Ortak) kazanır."""
    if not profiles:
        return NetworkCategory.UNKNOWN
    numbers = profiles.get(str(address or "").strip())
    if not numbers:
        return NetworkCategory.UNKNOWN
    categories = {_CATEGORY_BY_NUMBER.get(number, NetworkCategory.UNKNOWN) for number in numbers}
    if NetworkCategory.PUBLIC in categories:
        return NetworkCategory.PUBLIC
    if NetworkCategory.UNKNOWN in categories:
        return NetworkCategory.UNKNOWN
    if NetworkCategory.DOMAIN in categories:
        return NetworkCategory.DOMAIN
    return NetworkCategory.PRIVATE


def query_network_category(address: str) -> NetworkCategory:
    """Seçili adresin bağlı olduğu ağın Windows profili; istisna fırlatmaz.

    Windows dışında ya da sorgu başarısızsa ``UNKNOWN``. Sonuç günlüğe yalnız
    değişince yazılır (sorgu düzenli yinelenir).
    """
    global _last_logged_profile
    if not is_supported():
        return NetworkCategory.UNKNOWN
    completed = _run(
        network_profile_command(),
        PROFILE_QUERY_TIMEOUT_SECONDS,
        label="ag profili",
        log_output=False,
    )
    try:
        category = category_for(address, parse_network_profiles(completed.returncode, completed.output))
    except Exception:
        category = NetworkCategory.UNKNOWN
    if category.value != _last_logged_profile:
        _last_logged_profile = category.value
        _log(
            "bilgi" if category in (NetworkCategory.PRIVATE, NetworkCategory.DOMAIN) else "uyarı",
            f"Seçili ağ adresinin Windows ağ profili: {category.value}.",
            komut="ag profili",
        )
    return category


_last_logged_profile: str | None = None


# --- Kural yazma / silme (yönetici izni ister) ------------------------------


def is_elevated() -> bool:
    """Süreç yönetici yetkisiyle mi çalışıyor? (Windows dışında hep ``False``.)"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def needs_elevation() -> bool:
    """Kuralı değiştirmek için UAC ile yeniden başlatma gerekir mi?"""
    return is_supported() and not is_elevated()


def install_rule(port: int, program: str | None = None) -> FirewallResult:
    """Kuralı (yeniden) yazar; aynı adlı eski kural önce silinir.

    Böylece kapı değişikliği "güncelleme" olur ve aynı adla iki kural kalmaz.
    Yönetici yetkisiyle çağrılmalıdır.
    """
    try:
        command = add_rule_command(port, program)
    except ValueError as exc:
        return FirewallResult(False, str(exc))
    if not is_supported():
        return FirewallResult(False, MESSAGE_UNSUPPORTED)
    if not is_elevated():
        return FirewallResult(False, MESSAGE_NEEDS_ELEVATION, needs_elevation=True)
    # Eski kural yoksa silme komutu hata kodu döndürür; bu beklenen durumdur.
    _run(delete_rule_command(), CHANGE_TIMEOUT_SECONDS)
    completed = _run(command, CHANGE_TIMEOUT_SECONDS)
    if completed.returncode != 0:
        reason = completed.error or _clip(completed.output) or f"çıkış kodu {completed.returncode}"
        return FirewallResult(False, f"Güvenlik duvarı kuralı yazılamadı: {reason}")
    return FirewallResult(
        True,
        f"Güvenlik duvarı kuralı yazıldı (kapı {port}; yalnız Özel ve Etki alanı ağlarında, yalnız yerel alt ağdan).",
    )


def remove_rule() -> FirewallResult:
    """Kuralı siler; kural zaten yoksa da başarı sayılır."""
    if not is_supported():
        return FirewallResult(False, MESSAGE_UNSUPPORTED)
    before = query_rule()
    if before.state is RuleState.ABSENT:
        return FirewallResult(True, MESSAGE_ALREADY_ABSENT)
    if not is_elevated():
        return FirewallResult(False, MESSAGE_NEEDS_ELEVATION, needs_elevation=True)
    completed = _run(delete_rule_command(), CHANGE_TIMEOUT_SECONDS)
    if completed.returncode == 0:
        return FirewallResult(True, MESSAGE_REMOVED)
    if query_rule().state is RuleState.ABSENT:
        return FirewallResult(True, MESSAGE_ALREADY_ABSENT)
    reason = completed.error or _clip(completed.output) or f"çıkış kodu {completed.returncode}"
    return FirewallResult(False, f"Güvenlik duvarı kuralı kaldırılamadı: {reason}")


# --- Yükseltilmiş yeniden başlatma ------------------------------------------


def _self_command_prefix() -> tuple[str, tuple[str, ...]]:
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable), ()
    return os.path.abspath(sys.executable), ("-m", "okul_zili")


def elevated_install_command(port: int) -> ElevatedCommand:
    """``--guvenlik-duvari-kur <kapı>`` ile yeniden başlatma komutu."""
    port = validate_port(port)
    executable, prefix = _self_command_prefix()
    return ElevatedCommand(executable, prefix + (INSTALL_FLAG, str(port)))


def elevated_remove_command() -> ElevatedCommand:
    """``--guvenlik-duvari-kaldir`` ile yeniden başlatma komutu."""
    executable, prefix = _self_command_prefix()
    return ElevatedCommand(executable, prefix + (REMOVE_FLAG,))


def _shell_execute_runas(executable: str, parameters: str) -> int:
    """UAC izin penceresini açan tek çağrı (testlerde sahtelenir).

    ShellExecuteW 32'den büyük değer döndürürse süreç başlatılmıştır.
    Pencere gizli açılır (SW_HIDE); alt süreç arayüz kurmaz.
    """
    import ctypes

    shell_execute = ctypes.windll.shell32.ShellExecuteW
    shell_execute.restype = ctypes.c_void_p
    result = shell_execute(None, "runas", executable, parameters, None, 0)
    return int(result or 0)


def run_elevated(command: ElevatedCommand) -> FirewallResult:
    """Komutu yönetici izniyle başlatır; bitmesini BEKLEMEZ.

    Başarı yalnız "izin istendi ve süreç başladı" demektir; kuralın gerçekten
    yazılıp yazılmadığı birkaç saniye sonra ``query_rule`` ile okunmalıdır.
    """
    if not is_supported():
        return FirewallResult(False, MESSAGE_UNSUPPORTED)
    try:
        code = _shell_execute_runas(command.executable, command.parameters)
    except (AttributeError, OSError) as exc:
        return FirewallResult(False, f"Yönetici izni istenemedi: {exc}", needs_elevation=True)
    if code > 32:
        return FirewallResult(True, MESSAGE_ELEVATION_STARTED)
    _log("uyarı", "Yönetici izni verilmedi; yükseltilmiş başlatma yapılmadı.", kod=code)
    return FirewallResult(False, MESSAGE_ELEVATION_DECLINED, needs_elevation=True)


# --- Komut satırı girişleri (app.main çağırır) ------------------------------


def parse_port_argument(text: object) -> int:
    """Komut satırından gelen kapıyı doğrular; geçersizse ``ValueError``."""
    if not isinstance(text, str) or not text.isascii() or not text.isdigit() or len(text) > 5:
        raise ValueError("Kapı numarası yalnız rakamlardan oluşmalıdır.")
    return validate_port(int(text))


def cli_install(arguments: Sequence[str]) -> int:
    """``--guvenlik-duvari-kur <kapı>``: ``arguments`` bayraktan SONRAKİ ögelerdir."""
    if not is_supported():
        return EXIT_UNSUPPORTED
    try:
        port = parse_port_argument(arguments[0] if arguments else None)
    except ValueError:
        return EXIT_INVALID_PORT
    return EXIT_OK if install_rule(port).ok else EXIT_FAILED


def cli_remove() -> int:
    """``--guvenlik-duvari-kaldir``."""
    if not is_supported():
        return EXIT_UNSUPPORTED
    return EXIT_OK if remove_rule().ok else EXIT_FAILED


# --- Linux: yalnız yönerge --------------------------------------------------


def linux_instructions(port: int, subnet: str) -> str:
    """Linux'ta yöneticinin elle yapacağı işlemi anlatan metin (ufw örneği).

    ``subnet`` özel bir IPv4 alt ağı olmalıdır (ör. ``192.168.1.0/24``);
    uygulama güvenlik duvarına kendisi dokunmaz.
    """
    port = validate_port(port)
    try:
        network = ipaddress.ip_network(subnet.strip(), strict=False)
    except (ValueError, AttributeError) as exc:
        raise ValueError("Alt ağ 192.168.1.0/24 biçiminde yazılmalıdır.") from exc
    if network.version != 4 or not network.is_private or network.is_loopback or network.prefixlen == 0:
        raise ValueError("Alt ağ okulun yerel (özel) IPv4 ağı olmalıdır.")
    return "\n".join(
        (
            "Bu bilgisayarda güvenlik duvarını Okul Zili değiştirmez.",
            "Güvenlik duvarı (ufw) açıksa, panelin yerel ağdan görülebilmesi için "
            "bilgisayarın yöneticisi Uçbirim'de şu komutu bir kez çalıştırmalıdır:",
            "",
            f"    sudo ufw allow from {network} to any port {port} proto tcp comment 'Okul Zili paneli'",
            "",
            f"Bu kural yalnız {network} ağındaki cihazların {port} numaralı kapıya "
            "ulaşmasına izin verir. Paneli ağa kapattığınızda kuralı kaldırın:",
            "",
            f"    sudo ufw delete allow from {network} to any port {port} proto tcp",
            "",
            "Güvenlik duvarının açık olup olmadığını görmek için: sudo ufw status",
        )
    )
