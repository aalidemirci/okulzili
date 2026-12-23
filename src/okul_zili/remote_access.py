"""Yerel panelin ayarları, parolası, deneme sınırı ve oturumları (Faz 10.4, Faz 11).

Bu modül bilinçli olarak AĞ MODÜLÜ İÇE AKTARMAZ: dinleyen sunucu yalnız
``remote_panel`` içindedir ve yalnız panel açıkken yüklenir. Buradaki her şey
(dosya, parola özeti, sayaçlar, oturum tablosu, erişim kapsamı, izin listesi,
istemci kabul kararı, bu bilgisayarın adres listesi) ağsız sınanabilir.

Faz 11 (yerel ağa açma) kararları:

* Erişim kapsamı üç durumludur (``SCOPE_LOCAL`` varsayılan, ``SCOPE_LIST``,
  ``SCOPE_NETWORK``). Adres sınırlaması isteğe bağlıdır ve parolanın yerine
  geçmez. Özel ağ dışı istemci HER kapsamda reddedilir; bunu kapatan ayar yoktur.
* ``scope`` yöneticinin istediği kapsamdır; uygulanan kapsam ``effective_scope``
  ile hesaplanır ve şüphede "yalnız bu bilgisayar"dır: risk onayı yoksa ya da
  başka metin sürümüne aitse, bağlanma adresi boş/geçersizse, liste geçersizse
  ya da "liste" kipinde boşsa ağ erişimi yoktur.
* Risk bilgilendirmesinin metni ve sürümü burada TEK kaynaktır (``RISK_ITEMS``,
  ``RISK_TEXT_VERSION``); onay (sürüm + zaman) dosyaya yazılır.
* Şema 2. Şema 1 (Faz 10) dosyası kayıpsız okunur ve yerelde kalır.

Temel kararlar:

* Ayar ``ayarlar.json``'a girmez; veri dizininde kendi şema sürümüyle
  ``uzak-erisim.json`` dosyasında durur. Paylaşım yedeğine (``.okulzili``)
  girmez ve geri yüklemeyle değişmez (bkz. ``backup.py``).
* KAPALI-VARSAYILAN: dosya yoksa, okunamıyorsa, sürümü tanınmıyorsa ya da
  içeriği geçersizse panel kapalıdır. Okunamayan dosya ``.bozuk-<tarih>``
  adıyla kenara alınır ve ``recovery_note`` arayüzde gösterilir.
* Panel parolası yerel PIN'lerden ayrıdır; yerel ``LoginThrottle`` dosyası
  buradan ne okunur ne yazılır (ağdan yanlış parola yerel girişi kilitlemez).
* Sayaçlar ve oturumlar yalnız bellektedir ve tekdüze saatle (``monotonic``)
  ölçülür; sistem saatinin değişmesi süreleri etkilemez.
* KVKK: bu modül parola, belirteç ya da serbest metin günlüğe yazmaz.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
import hashlib
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import sys
import threading
import time
from typing import Callable, Iterable
import unicodedata

from .auth import _atomic_write_text, _lock_for, _remove_stale_temporaries


FILE_NAME = "uzak-erisim.json"
# Şema 2 (Faz 11): erişim kapsamı, izin listesi, bağlanma adresi ve risk onayı
# eklendi. Şema 1 (Faz 10) dosyası kayıpsız okunur ve "yalnız bu bilgisayar"
# kipinde kalır; ilk ayar değişikliğinde şema 2 olarak yazılır.
SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = (1, 2)
DEFAULT_PORT = 8765
MIN_PORT = 1024
MAX_PORT = 65535
LOOPBACK_HOST = "127.0.0.1"
# Yerel dinleyicinin adresi her kipte 127.0.0.1'dir (``bind_host`` alanı). Ağ
# kiplerinde buna EK olarak yöneticinin seçtiği tek adres (``bind_address``)
# dinlenir; ``0.0.0.0`` hiçbir alanda kabul edilmez.
ALLOWED_BIND_HOSTS = frozenset({LOOPBACK_HOST})

# --- Erişim kapsamı (Faz 11, K1) -------------------------------------------
SCOPE_LOCAL = "bu_bilgisayar"
SCOPE_LIST = "liste"
SCOPE_NETWORK = "yerel_ag"
SCOPES: tuple[str, ...] = (SCOPE_LOCAL, SCOPE_LIST, SCOPE_NETWORK)
SCOPE_LABELS: dict[str, str] = {
    SCOPE_LOCAL: "Yalnız bu bilgisayar",
    SCOPE_LIST: "Yalnız listedeki adresler",
    SCOPE_NETWORK: "Yerel ağdaki tüm cihazlar",
}
MAX_ALLOWLIST_ENTRIES = 64
# Dosyadan okunan listenin yapısal üst sınırı (aşan dosya bozuk sayılır).
_MAX_ALLOWLIST_FILE_ITEMS = 256

# --- Risk bilgilendirmesi (Faz 11, K4) — TEK KAYNAK --------------------------
# Ayar penceresi, KULLANIM.md ve testler bu sabitleri kullanır. Maddelerden
# biri değişirse RISK_TEXT_VERSION artırılır: eski onay geçersiz sayılır, panel
# yalnız bu bilgisayara düşer ve yöneticiden yeniden onay istenir.
RISK_TEXT_VERSION = 1
RISK_TITLE = "Paneli okul ağına açmadan önce okuyun"
RISK_INTRO = (
    "Bu ayar, paneli bu bilgisayarın dışındaki cihazlara açar. Aşağıdaki "
    "dokuz maddeyi okuyup kabul etmeden panel ağa açılmaz."
)
RISK_ITEMS: tuple[str, ...] = (
    "Bu özellik zil bilgisayarını okul ağındaki başka cihazlara açar. Kapalıyken "
    "uygulama hiçbir bağlantı kabul etmez.",
    "Bağlantı şifresizdir: aynı ağdaki teknik bilgisi olan biri panel parolasını "
    "görebilir. Panel parolasını başka hiçbir yerde kullanmayın.",
    "Akıllı tahtalar ya da öğrenci/misafir Wi-Fi'ı aynı ağdaysa panel onlara da "
    "görünür. Adres sınırlaması kullanın ve öğrenci ağındaki bir cihazdan sayfanın "
    "açılmadığını deneyin.",
    "Adres sınırlaması ek bir engeldir, kimlik doğrulama değildir; adres taklit "
    "edilebilir. Asıl koruma panel parolasıdır.",
    "Zil bilgisayarına ve izin verdiğiniz bilgisayarlara sabit adres verin (modemde "
    "DHCP rezervasyonu). Adres değişirse hem yer imi hem izin listesi bozulur.",
    "Modemde port yönlendirme yapmayın. Uygulama internet adreslerinden gelen "
    "bağlantıyı reddeder; ama yönlendirme yapan bazı cihazlar bağlantıyı okul içinden "
    "geliyormuş gibi gösterir ve panel o zaman internete açılmış olur.",
    "Anonsta bir öğrencinin adını bir olayla birlikte anmayın; anons bütün okula "
    "yayınlanır.",
    "Panel parolasını tarayıcıya kaydetmeyin. Ortak bilgisayarda işiniz bitince çıkış "
    "yapın; görev değişikliğinde parolayı değiştirin.",
    "Kullanmadığınız dönemde paneli kapatın ve uygulama güncellemelerini izleyin.",
)
RISK_CONSENT_LABEL = "Dokuz maddeyi okudum; paneli okul ağına açmanın riskini kabul ediyorum."


def risk_text() -> str:
    """Bilgilendirmenin düz metni (başlık, giriş ve numaralı dokuz madde)."""
    lines = [RISK_TITLE, "", RISK_INTRO, ""]
    lines.extend(f"{index}. {item}" for index, item in enumerate(RISK_ITEMS, start=1))
    return "\n".join(lines)

PASSWORD_ITERATIONS = 310_000
# Dosyadan okunan yineleme sayısı bu sınırı aşıyorsa dosya geçersizdir; elle
# bozulmuş bir dosya tek doğrulamayı dakikalarca sürdüremesin.
MAX_PASSWORD_ITERATIONS = 5_000_000
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128
MIN_DISTINCT_CHARACTERS = 4
# Ayar dosyası birkaç yüz bayttır; bundan büyüğü okunmadan geçersiz sayılır.
MAX_FILE_BYTES = 64 * 1024
# Tanımsız parolada da gerçek doğrulamayla benzer süre harcansın diye
# kullanılan sabit tuz; gizli değildir.
_DUMMY_SALT = bytes(16)
# Önerilen parolada karışan karakterler yoktur (0/o, 1/l/i).
_PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

# Kolay tahmin edilen parola denetimi (çevrimdışı, küçük, gömülü). Parolanın
# yalınlaştırılmış hâlinden yaygın sözcükler (harf yerine rakam/simge konmuş
# yazımları dâhil: p@ssw0rd), bilinen klavye yürüyüşleri, okul adının
# sözcükleri, klavye ve sayı/alfabe dizileri (en az 3'lü), yinelenen karakterler,
# parolada daha önce geçmiş en az 3'lük parçalar ve yıl sayıları çıkarılır;
# geriye kalan karakter sayısı bu sınırın altındaysa parola reddedilir.
# Bu bir sözlük değil kaba bir elektir; asıl güvence 'Öner' düğmesidir.
MIN_UNGUESSABLE_CHARACTERS = 6
_WEAK_WORDS: tuple[str, ...] = (
    "password", "passw0rd", "parola", "parolam", "sifre", "sifrem", "qwerty", "asdfgh",
    "admin", "administrator", "yonetici", "mudur", "idare", "okulzili", "okul", "zil",
    "lise", "ogretmen", "ogrenci", "nobetci", "panel", "letmein", "welcome", "iloveyou",
    "merhaba", "deneme", "test", "galatasaray", "fenerbahce", "besiktas", "trabzonspor",
    "istanbul", "ankara", "izmir", "turkiye", "ataturk", "abc123", "pardus", "windows",
    # Sütun/çapraz klavye yürüyüşleri (satır dizisi denetimi bunları görmez).
    "1q2w3e4r5t6y", "1q2w3e4r", "1q2w3e", "q1w2e3r4t5", "q1w2e3r4", "q1w2e3",
    "1qaz2wsx3edc", "1qaz2wsx", "zaq12wsx", "zaq1xsw2", "qazwsxedc", "qazwsx",
    "1qaz", "2wsx", "3edc", "zaq1", "xsw2", "qaz", "wsx", "edc", "rfv", "tgb",
)
# Harf yerine konan yaygın rakam/simgeler (tek karaktere tek karakter; konumlar
# kaymaz). Sözcük eşleşmesi parolanın hem kendisinde hem bu biçiminde aranır.
_LEET = str.maketrans("@4031!5$7", "aaoeiisst")
_SEQUENCE_MIN = 3
_REPEAT_MIN = 3
# Q ve F klavye sıraları, alfabe ve rakam sırası (yalınlaştırılmış; iki yönde).
_SEQUENCE_ROWS: tuple[str, ...] = tuple(
    row[::step]
    for row in (
        "01234567890",
        "abcdefghijklmnopqrstuvwxyz",
        "qwertyuiopgu",
        "asdfghjklsi",
        "zxcvbnmoc",
        "fggiodrnhpqw",
        "uieautkmlys",
        "jovcczsb",
    )
    for step in (1, -1)
)
_YEAR = re.compile(r"(?:19|20)[0-9]{2}")
_CONTEXT_WORD_MIN = 4


class RemoteAccessError(RuntimeError):
    """Panel ayarı diske yazılamadı (bellekteki durum değişmez)."""


class _InvalidFile(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PasswordRecord:
    salt: str = ""
    password_hash: str = ""
    iterations: int = PASSWORD_ITERATIONS

    @property
    def configured(self) -> bool:
        return bool(self.salt and self.password_hash)


@dataclass(frozen=True, slots=True)
class RemoteAccessSettings:
    enabled: bool = False
    port: int = DEFAULT_PORT
    bind_host: str = LOOPBACK_HOST
    password: PasswordRecord = PasswordRecord()
    password_changed_at: str = ""
    # Faz 11 alanları. ``scope`` yöneticinin İSTEDİĞİ kapsamdır; gerçekte
    # uygulanan kapsam ``effective_scope`` ile hesaplanır (onay/adres/liste
    # eksikse "yalnız bu bilgisayar").
    scope: str = SCOPE_LOCAL
    allowlist: tuple[str, ...] = ()
    bind_address: str = ""
    consent_version: int = 0
    consent_at: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "enabled": self.enabled,
            "port": self.port,
            "bind_host": self.bind_host,
            "password": {
                "salt": self.password.salt,
                "password_hash": self.password.password_hash,
                "iterations": self.password.iterations,
            },
            "password_changed_at": self.password_changed_at,
            "scope": self.scope,
            "allowlist": list(self.allowlist),
            "bind_address": self.bind_address,
            "risk_consent": {
                "version": self.consent_version,
                "accepted_at": self.consent_at,
            },
        }


def validate_port(port: object) -> int:
    """Kapı numarasını doğrular; geçersizse Türkçe iletili ``ValueError``."""
    if isinstance(port, bool) or not isinstance(port, int) or not MIN_PORT <= port <= MAX_PORT:
        raise ValueError(f"Kapı numarası {MIN_PORT}–{MAX_PORT} arasında bir tam sayı olmalıdır.")
    return port


def _normalize(password: str) -> str:
    # Aynı harf farklı klavye/tarayıcıda bileşik ya da ayrık gelebilir (ş, ğ).
    return unicodedata.normalize("NFC", password)


def _fold(text: str) -> str:
    """Karşılaştırma için yalın biçim: küçük harf, aksansız (ş→s, ı→i, İ→i)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _weak_run(text: str, plain: str, index: int, words: tuple[str, ...]) -> int:
    """``index``'ten başlayan tahmin edilebilir parçanın uzunluğu (yoksa 0).

    ``plain``, ``text``'in rakam/simge değişimleri geri alınmış eş uzunluklu
    biçimidir (``p@ssw0rd`` → ``password``); yalnız sözcük eşleşmesinde kullanılır.
    """
    best = 0
    for word in words:
        if text.startswith(word, index) or plain.startswith(word, index):
            best = max(best, len(word))
    end = index
    while end < len(text) and text[end] == text[index]:
        end += 1
    if end - index >= 3:
        best = max(best, end - index)
    for row in _SEQUENCE_ROWS:
        end = index + 1
        while end < len(text) and text[index : end + 1] in row:
            end += 1
        if end - index >= _SEQUENCE_MIN and text[index:end] in row:
            best = max(best, end - index)
    if _YEAR.match(text, index):
        best = max(best, 4)
    # Parolada daha önce geçmiş bir parçanın yinelenmesi (``abcd…abcd``).
    for size in range(len(text) - index, max(best, _REPEAT_MIN - 1), -1):
        if text.find(text[index : index + size]) < index:
            best = size
            break
    return best


def _repeated_unit(text: str) -> str | None:
    """Metin daha kısa bir birimin yinelenmesiyse o birim (``abcabc`` → ``abc``)."""
    for size in range(1, len(text) // 2 + 1):
        if len(text) % size == 0 and text[:size] * (len(text) // size) == text:
            return text[:size]
    return None


def is_guessable_password(password: str, context_words: Iterable[str] = ()) -> bool:
    """Parola kolay tahmin edilir mi (saf işlev; ağ ya da dosya kullanmaz).

    ``context_words`` okul adı gibi kuruma özgü metinlerdir; en az dört
    karakterlik sözcükleri (ve bitişik yazımı) yaygın sözcük gibi sayılır.
    """
    words = list(_WEAK_WORDS)
    for item in context_words:
        if not isinstance(item, str):
            continue
        tokens = [token for token in re.split(r"[^0-9a-z]+", _fold(item)) if token]
        words.extend(token for token in tokens if len(token) >= _CONTEXT_WORD_MIN)
        joined = "".join(tokens)
        if len(joined) >= _CONTEXT_WORD_MIN:
            words.append(joined)
    known = tuple(sorted(set(words), key=len, reverse=True))
    text = _fold(password)
    text = _repeated_unit(text) or text
    plain = text.translate(_LEET)
    if len(plain) != len(text):  # olmamalı; konum eşliği bozulursa değişimsiz ara
        plain = text
    remaining = 0
    index = 0
    while index < len(text):
        run = _weak_run(text, plain, index, known)
        if run:
            index += run
            continue
        if not text[index].isspace():
            remaining += 1
        index += 1
    return remaining < MIN_UNGUESSABLE_CHARACTERS


def validate_password(
    password: object,
    is_local_pin: Callable[[str], bool] | None = None,
    *,
    context_words: Iterable[str] = (),
) -> str:
    """Parola kuralını denetler; uygun parolanın normalleştirilmiş hâlini döndürür.

    Kural: 10–128 karakter, yalnız rakamdan oluşamaz, denetim karakteri
    içeremez, en az dört farklı karakter içerir, kolay tahmin edilir olamaz
    (yaygın sözcük ve rakam/simgeyle yazımı, klavye yürüyüşü, klavye/sayı
    dizisi, yineleme, yıl ve ``context_words`` ile verilen okul adı
    çıkarıldığında en az altı karakter kalmalıdır) ve yerel
    PIN'lerden biri olamaz (``is_local_pin`` yüklemini çağıran sağlar). Yüklem
    hata verirse parola reddedilir. Hata iletisi parolanın kendisini içermez.
    """
    if not isinstance(password, str):
        raise ValueError("Parola metin olmalıdır.")
    try:
        password.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Parola geçersiz karakter içeriyor.") from exc
    normalized = _normalize(password)
    if not MIN_PASSWORD_LENGTH <= len(normalized) <= MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Panel parolası {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} karakter olmalıdır."
        )
    if any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") for char in normalized):
        raise ValueError("Panel parolası satır sonu ya da denetim karakteri içeremez.")
    if normalized != normalized.strip():
        raise ValueError("Panel parolası boşlukla başlayamaz ya da bitemez.")
    if normalized.isdigit():
        raise ValueError("Panel parolası yalnız rakamlardan oluşamaz.")
    if len(set(normalized)) < MIN_DISTINCT_CHARACTERS:
        raise ValueError(
            f"Panel parolası en az {MIN_DISTINCT_CHARACTERS} farklı karakter içermelidir."
        )
    if is_guessable_password(normalized, context_words):
        raise ValueError(
            "Panel parolası kolay tahmin edilir (yaygın sözcük, okul adı, klavye ya da "
            "sayı dizisi, yineleme). Farklı bir parola yazın ya da 'Öner' düğmesini kullanın."
        )
    if is_local_pin is not None:
        try:
            same = bool(is_local_pin(password)) or (
                normalized != password and bool(is_local_pin(normalized))
            )
        except Exception as exc:
            raise ValueError("Parola yerel PIN'lerle karşılaştırılamadı; kaydedilmedi.") from exc
        if same:
            raise ValueError("Panel parolası yerel PIN'lerden biriyle aynı olamaz.")
    return normalized


def generate_password() -> str:
    """Okunaklı rastgele parola önerir: dörder karakterlik dört öbek (~79 bit)."""
    while True:
        groups = [
            "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(4)) for _ in range(4)
        ]
        candidate = "-".join(groups)
        try:
            validate_password(candidate)
        except ValueError:
            continue
        if any(char.isalpha() for char in candidate):
            return candidate


def _reject_constant(name: str) -> object:
    raise _InvalidFile(f"sayı olmayan değer: {name}")


def _require(raw: dict, key: str) -> object:
    if key not in raw:
        raise _InvalidFile(f"eksik alan: {key}")
    return raw[key]


def _is_hex(value: str, minimum_bytes: int, maximum_bytes: int) -> bool:
    try:
        return minimum_bytes <= len(bytes.fromhex(value)) <= maximum_bytes and value.isascii()
    except ValueError:
        return False


def _parse_network_fields(raw: dict) -> tuple[str, tuple[str, ...], str, int, str, str | None]:
    """Şema 2'nin ağ alanları: ``(kapsam, liste, adres, onay_sürümü, onay_zamanı, not)``.

    Türü yanlış alan ``_InvalidFile`` yükseltir (dosya karantinaya alınır,
    panel tümüyle kapalı). Türü doğru ama içeriği kabul edilmeyen alan
    (tanınmayan kapsam, özel ağ dışı liste girdisi, ``0.0.0.0`` gibi bağlanma
    adresi) yumuşak nottur ve DAİMA daha dar erişime çevrilir: kapsam "yalnız
    bu bilgisayar" olur, geçersiz liste/adres boşaltılır.
    """
    scope = _require(raw, "scope")
    if not isinstance(scope, str):
        raise _InvalidFile("'scope' metin değil")
    entries = _require(raw, "allowlist")
    if (
        not isinstance(entries, list)
        or len(entries) > _MAX_ALLOWLIST_FILE_ITEMS
        or any(not isinstance(item, str) or len(item) > 64 for item in entries)
    ):
        raise _InvalidFile("'allowlist' geçersiz")
    bind_address = _require(raw, "bind_address")
    if not isinstance(bind_address, str) or len(bind_address) > 64:
        raise _InvalidFile("'bind_address' geçersiz")
    consent = _require(raw, "risk_consent")
    if not isinstance(consent, dict):
        raise _InvalidFile("'risk_consent' nesne değil")
    consent_version = _require(consent, "version")
    if (
        isinstance(consent_version, bool)
        or not isinstance(consent_version, int)
        or not 0 <= consent_version <= 10**6
    ):
        raise _InvalidFile("onay sürümü geçersiz")
    consent_at = _require(consent, "accepted_at")
    if not isinstance(consent_at, str) or len(consent_at) > 40:
        raise _InvalidFile("onay zamanı geçersiz")
    if consent_at:
        try:
            datetime.fromisoformat(consent_at)
        except ValueError as exc:
            raise _InvalidFile("onay zamanı tarih değil") from exc

    problems: list[str] = []
    if scope not in SCOPES:
        problems.append("erişim kapsamı tanınmıyor")
    try:
        allowlist = normalize_allowlist(entries)
    except ValueError:
        allowlist = ()
        problems.append("izin listesi geçersiz")
    if bind_address:
        try:
            bind_address = validate_bind_address(bind_address)
        except ValueError:
            bind_address = ""
            problems.append("bağlanma adresi geçersiz")
    note: str | None = None
    if problems:
        scope = SCOPE_LOCAL
        note = (
            f"Panel ayar dosyasındaki ağ ayarı kabul edilmedi ({', '.join(problems)}). "
            "Panel yalnız bu bilgisayardan açılır; ağ erişimini Yönetim merkezi › Yerel "
            "panel bölümünden yeniden ayarlayın."
        )
    return scope, allowlist, bind_address, consent_version, consent_at, note


def _parse(raw: object) -> tuple[RemoteAccessSettings, str | None, str | None]:
    """Ham JSON'u ayara çevirir. Dönüş ``(ayar, yumuşak_not, ağ_notu)``.

    Biçimce bozuk dosya ``_InvalidFile`` yükseltir (karantina). Biçimi doğru
    ama bu sürümde kabul edilmeyen içerik (yerel olmayan ``bind_host``,
    parolasız "açık") yumuşak nottur: parola korunur, panel kapalı yüklenir.
    ``ağ_notu`` yalnız ağ erişiminin kapatıldığını bildirir; yerel panel
    bundan etkilenmez (bkz. ``_parse_network_fields``).
    """
    if not isinstance(raw, dict):
        raise _InvalidFile("kök nesne değil")
    version = _require(raw, "schema_version")
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version not in SUPPORTED_SCHEMA_VERSIONS
    ):
        # Dosya içeriği nota hiç yansıtılmaz (yalnız tam sayı sürüm yazılır).
        shown = f": {version}" if type(version) is int and abs(version) < 10**6 else ""
        raise _InvalidFile(f"desteklenmeyen dosya sürümü{shown}")
    enabled = _require(raw, "enabled")
    if not isinstance(enabled, bool):
        raise _InvalidFile("'enabled' doğru/yanlış değil")
    port = _require(raw, "port")
    try:
        validate_port(port)
    except ValueError as exc:
        raise _InvalidFile("kapı numarası geçersiz") from exc
    bind_host = _require(raw, "bind_host")
    if not isinstance(bind_host, str):
        raise _InvalidFile("'bind_host' metin değil")
    record_raw = _require(raw, "password")
    if not isinstance(record_raw, dict):
        raise _InvalidFile("'password' nesne değil")
    salt = _require(record_raw, "salt")
    password_hash = _require(record_raw, "password_hash")
    iterations = _require(record_raw, "iterations")
    if not isinstance(salt, str) or not isinstance(password_hash, str):
        raise _InvalidFile("parola kaydı metin değil")
    if (
        isinstance(iterations, bool)
        or not isinstance(iterations, int)
        or not 1 <= iterations <= MAX_PASSWORD_ITERATIONS
    ):
        raise _InvalidFile("parola yineleme sayısı geçersiz")
    if salt or password_hash:
        if not _is_hex(salt, 8, 64) or not _is_hex(password_hash, 32, 32):
            raise _InvalidFile("parola kaydı geçersiz")
    changed_at = _require(raw, "password_changed_at")
    if not isinstance(changed_at, str) or len(changed_at) > 40:
        raise _InvalidFile("'password_changed_at' geçersiz")
    if changed_at:
        try:
            datetime.fromisoformat(changed_at)
        except ValueError as exc:
            raise _InvalidFile("'password_changed_at' tarih değil") from exc
    record = PasswordRecord(salt, password_hash, iterations)
    scope, allowlist, bind_address, consent_version, consent_at = SCOPE_LOCAL, (), "", 0, ""
    network_note: str | None = None
    if version >= 2:
        (
            scope,
            allowlist,
            bind_address,
            consent_version,
            consent_at,
            network_note,
        ) = _parse_network_fields(raw)
    note: str | None = None
    if bind_host not in ALLOWED_BIND_HOSTS:
        note = (
            "Panel ayar dosyasındaki yerel dinleme adresi kabul edilmiyor (bu alan "
            "yalnız 127.0.0.1 olabilir). Panel kapalı; yeniden açmak için "
            "yönetim merkezinden etkinleştirin."
        )
        enabled = False
        bind_host = LOOPBACK_HOST
        # Kurcalanmış dosyada ağ erişimi de açık kalmaz.
        scope = SCOPE_LOCAL
    elif enabled and not record.configured:
        note = "Panel ayar dosyasında parola yok; panel kapalı. Önce panel parolası belirleyin."
        enabled = False
    settings = RemoteAccessSettings(
        enabled,
        port,
        bind_host,
        record,
        changed_at,
        scope,
        allowlist,
        bind_address,
        consent_version,
        consent_at,
    )
    return settings, note, network_note


# Etkin kapsamın "yalnız bu bilgisayar"a düşme nedenleri (kod -> Türkçe açıklama).
SCOPE_FALLBACK_MESSAGES: dict[str, str] = {
    "kapsam_gecersiz": "Erişim kapsamı tanınmıyor.",
    "onay_yok": "Risk bilgilendirmesi henüz onaylanmadı.",
    "onay_eski": "Risk bilgilendirmesi metni değişti; yeniden okuyup onaylamanız gerekiyor.",
    "adres_secilmedi": "Panelin dinleyeceği ağ adresi seçilmedi.",
    "adres_gecersiz": "Panelin dinleyeceği ağ adresi geçersiz.",
    "liste_gecersiz": "İzin listesinde geçersiz bir satır var.",
    "liste_bos": "İzin listesi boş.",
}


def scope_fallback_reason(settings: RemoteAccessSettings) -> str | None:
    """İstenen ağ kapsamı neden uygulanamıyor (kod); uygulanabiliyorsa ``None``.

    Saf işlevdir. Kapsam zaten "yalnız bu bilgisayar" ise de ``None`` döner.
    Kural kapalı-varsayılandır: onay yoksa ya da başka metin sürümüne aitse,
    bağlanma adresi boş/geçersizse, liste geçersizse ya da "liste" kipinde
    boşsa ağ erişimi YOKTUR.
    """
    scope = settings.scope
    if scope == SCOPE_LOCAL:
        return None
    if scope not in SCOPES:
        return "kapsam_gecersiz"
    if settings.consent_version != RISK_TEXT_VERSION or not settings.consent_at:
        return "onay_eski" if settings.consent_version and settings.consent_at else "onay_yok"
    if not settings.bind_address:
        return "adres_secilmedi"
    try:
        validate_bind_address(settings.bind_address)
    except ValueError:
        return "adres_gecersiz"
    try:
        entries = normalize_allowlist(settings.allowlist)
    except ValueError:
        return "liste_gecersiz"
    if scope == SCOPE_LIST and not entries:
        return "liste_bos"
    return None


def effective_scope(settings: RemoteAccessSettings) -> str:
    """Gerçekte uygulanan kapsam: şüphede her zaman ``SCOPE_LOCAL`` (saf işlev)."""
    try:
        if settings.scope in SCOPES and scope_fallback_reason(settings) is None:
            return settings.scope
    except Exception:
        pass
    return SCOPE_LOCAL


class RemoteAccessRepository:
    """``uzak-erisim.json`` deposu; iş parçacığı güvenlidir.

    ``settings`` değişmez bir anlık görüntüdür ve tek atamayla değişir; panel
    iş parçacıkları kilitsiz okuyabilir. Yazımlar dosya yoluna bağlı süreç içi
    kilit altında, benzersiz geçici dosyayla atomik yapılır; yazım başarısızsa
    bellekteki ayar değişmez ve ``RemoteAccessError`` yükselir.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _lock_for(path)
        self._settings = RemoteAccessSettings()
        self.recovery_note: str | None = None
        # Dosyadaki ağ ayarı kabul edilmediyse (yerel panel etkilenmez) nedeni.
        self.network_note: str | None = None
        _remove_stale_temporaries(path)
        self.load()

    @classmethod
    def for_data_dir(cls, data_dir: Path) -> "RemoteAccessRepository":
        return cls(Path(data_dir) / FILE_NAME)

    @property
    def settings(self) -> RemoteAccessSettings:
        return self._settings

    @property
    def panel_enabled(self) -> bool:
        """Panel gerçekten açılabilir mi: açık + parola tanımlı + yerel adres.

        Ağ erişimi ayrıca ``network_enabled`` ile sorulur; bu özellik yalnız
        panelin (en azından bu bilgisayarda) çalışıp çalışmayacağını söyler.
        """
        current = self._settings
        return (
            current.enabled
            and current.password.configured
            and current.bind_host in ALLOWED_BIND_HOSTS
        )

    @property
    def panel_url(self) -> str:
        current = self._settings
        return f"http://{current.bind_host}:{current.port}"

    def has_password(self) -> bool:
        return self._settings.password.configured

    @property
    def effective_scope(self) -> str:
        """Gerçekte uygulanan erişim kapsamı (şüphede ``SCOPE_LOCAL``)."""
        return effective_scope(self._settings)

    @property
    def scope_fallback_reason(self) -> str | None:
        """İstenen ağ kapsamı uygulanamıyorsa neden kodu (``SCOPE_FALLBACK_MESSAGES``)."""
        try:
            return scope_fallback_reason(self._settings)
        except Exception:
            return "kapsam_gecersiz"

    @property
    def network_enabled(self) -> bool:
        """Panel açık VE etkin kapsam bu bilgisayarın dışını kapsıyor mu."""
        return self.panel_enabled and self.effective_scope != SCOPE_LOCAL

    @property
    def consent_current(self) -> bool:
        """Risk bilgilendirmesinin geçerli sürümü onaylanmış mı."""
        current = self._settings
        return current.consent_version == RISK_TEXT_VERSION and bool(current.consent_at)

    def load(self) -> None:
        """Dosyayı okur; her hata yolunda panel kapalı kalır, istisna çıkmaz."""
        with self._lock:
            self._settings = RemoteAccessSettings()
            self.recovery_note = None
            self.network_note = None
            try:
                if not self.path.exists():
                    return
                if self.path.stat().st_size > MAX_FILE_BYTES:
                    raise _InvalidFile("dosya beklenenden büyük")
                text = self.path.read_bytes().decode("utf-8-sig")
                raw = json.loads(text, parse_constant=_reject_constant)
                self._settings, self.recovery_note, self.network_note = _parse(raw)
            except (
                OSError,
                ValueError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as exc:
                self._settings = RemoteAccessSettings()
                self.network_note = None
                reason = str(exc) if isinstance(exc, _InvalidFile) else type(exc).__name__
                quarantined = self._quarantine()
                saved_as = f" Eski dosya '{quarantined}' adıyla saklandı." if quarantined else ""
                self.recovery_note = (
                    f"Panel ayar dosyası okunamadı ({reason}); panel kapalı. Paneli "
                    f"kullanmak için parolayı yeniden belirleyip etkinleştirin.{saved_as}"
                )

    def _quarantine(self) -> str | None:
        """Okunamayan dosyayı kenara TAŞIR (olmuyorsa kopyalar).

        Taşıma tercih edilir: panel uzun süre yeniden kurulmayabilir; dosya
        yerinde kalsaydı her açılışta yeni bir ``.bozuk-`` kopyası birikirdi.
        """
        target = self.path.with_name(
            f"{self.path.name}.bozuk-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        )
        try:
            os.replace(self.path, target)
            return target.name
        except OSError:
            pass
        try:
            shutil.copy2(self.path, target)
            return target.name
        except OSError:
            return None

    def _commit(self, change: Callable[[RemoteAccessSettings], RemoteAccessSettings]) -> None:
        with self._lock:
            updated = change(self._settings)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(
                    self.path,
                    json.dumps(updated.to_dict(), ensure_ascii=False, indent=2) + "\n",
                )
            except OSError as exc:
                raise RemoteAccessError(f"Panel ayarı kaydedilemedi: {exc}") from exc
            try:
                # Geçici dosya POSIX'te zaten 0600 doğar; bu ek güvencedir.
                # Windows'ta veri dizini kullanıcı profili ACL'siyle sınırlıdır.
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            self._settings = updated
            self.recovery_note = None
            self.network_note = None

    # --- ağ erişimi (Faz 11) -------------------------------------------------

    @staticmethod
    def _require_network_ready(candidate: RemoteAccessSettings) -> None:
        """Ağ kapsamı kaydedilmeden önce eksikleri Türkçe iletiyle bildirir."""
        if candidate.scope == SCOPE_LOCAL:
            return
        if not candidate.password.configured:
            raise ValueError("Paneli ağa açmadan önce panel parolası belirleyin.")
        if candidate.consent_version != RISK_TEXT_VERSION or not candidate.consent_at:
            raise ValueError("Paneli ağa açmadan önce risk bilgilendirmesini okuyup onaylayın.")
        if not candidate.bind_address:
            raise ValueError("Paneli ağa açmadan önce panelin dinleyeceği ağ adresini seçin.")
        if candidate.scope == SCOPE_LIST and not candidate.allowlist:
            raise ValueError(
                "İzin listesi boşken 'Yalnız listedeki adresler' seçilemez. En az bir adres yazın."
            )

    def set_scope(self, scope: str) -> None:
        """Erişim kapsamını değiştirir.

        "Yalnız bu bilgisayar" her zaman kaydedilir. Ağ kapsamları için parola,
        güncel risk onayı, bağlanma adresi ve ("liste" kipinde) boş olmayan
        izin listesi gerekir; eksikse ``ValueError`` ve hiçbir şey yazılmaz.
        """
        if not isinstance(scope, str) or scope not in SCOPES:
            raise ValueError("Geçersiz erişim kapsamı.")

        def change(current: RemoteAccessSettings) -> RemoteAccessSettings:
            updated = replace(current, scope=scope)
            self._require_network_ready(updated)
            return updated

        self._commit(change)

    def set_allowlist(self, entries: object) -> None:
        """İzin listesini kaydeder (metin ya da girdi dizisi; bkz. ``parse_allowlist``).

        "Liste" kipi seçiliyken liste boşaltılamaz.
        """
        allowlist = parse_allowlist(entries)

        def change(current: RemoteAccessSettings) -> RemoteAccessSettings:
            if current.scope == SCOPE_LIST and not allowlist:
                raise ValueError(
                    "'Yalnız listedeki adresler' seçiliyken izin listesi boş bırakılamaz. "
                    "Önce kapsamı değiştirin ya da en az bir adres yazın."
                )
            return replace(current, allowlist=allowlist)

        self._commit(change)

    def set_bind_address(self, address: object) -> None:
        """Panelin ağda dinleyeceği TEK IPv4 adresini kaydeder (boş metin = seçimi sil).

        Ağ kapsamı seçiliyken adres silinemez. ``0.0.0.0`` ve özel ağ dışı
        adresler reddedilir.
        """
        if address == "":
            validated = ""
        else:
            validated = validate_bind_address(address)

        def change(current: RemoteAccessSettings) -> RemoteAccessSettings:
            if current.scope != SCOPE_LOCAL and not validated:
                raise ValueError(
                    "Panel ağa açıkken dinlenecek adres silinemez. Önce kapsamı "
                    "'Yalnız bu bilgisayar' yapın."
                )
            return replace(current, bind_address=validated)

        self._commit(change)

    def record_consent(self, version: object = None) -> str:
        """Risk bilgilendirmesi onayını (metin sürümü + zaman) kaydeder; zamanı döndürür.

        ``version`` arayüzün GÖSTERDİĞİ metnin sürümüdür; geçerli sürümden
        farklıysa (eski pencere açık kalmışsa) onay kaydedilmez.
        """
        shown = RISK_TEXT_VERSION if version is None else version
        if isinstance(shown, bool) or not isinstance(shown, int) or shown != RISK_TEXT_VERSION:
            raise ValueError(
                "Risk bilgilendirmesi metni değişti; pencereyi kapatıp güncel metni yeniden okuyun."
            )
        accepted_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self._commit(
            lambda current: replace(current, consent_version=shown, consent_at=accepted_at)
        )
        return accepted_at

    def configure_network(
        self,
        scope: str,
        *,
        allowlist: object = None,
        bind_address: object = None,
        consent_version: object = None,
    ) -> None:
        """Kapsam, liste, adres ve onayı TEK atomik yazımla kaydeder.

        ``None`` bırakılan alan değişmez. ``consent_version`` verilirse geçerli
        metin sürümü olmalıdır ve onay şimdi kaydedilir. Sonuç ağ kapsamıysa
        ``set_scope`` ile aynı koşullar aranır; herhangi biri sağlanmazsa
        ``ValueError`` yükselir ve dosya değişmez.
        """
        if not isinstance(scope, str) or scope not in SCOPES:
            raise ValueError("Geçersiz erişim kapsamı.")
        new_allowlist = None if allowlist is None else parse_allowlist(allowlist)
        new_address: str | None = None
        if bind_address is not None:
            new_address = "" if bind_address == "" else validate_bind_address(bind_address)
        accepted_at = ""
        if consent_version is not None:
            if (
                isinstance(consent_version, bool)
                or not isinstance(consent_version, int)
                or consent_version != RISK_TEXT_VERSION
            ):
                raise ValueError(
                    "Risk bilgilendirmesi metni değişti; pencereyi kapatıp güncel metni "
                    "yeniden okuyun."
                )
            accepted_at = datetime.now().astimezone().isoformat(timespec="seconds")

        def change(current: RemoteAccessSettings) -> RemoteAccessSettings:
            updated = replace(current, scope=scope)
            if new_allowlist is not None:
                updated = replace(updated, allowlist=new_allowlist)
            if new_address is not None:
                updated = replace(updated, bind_address=new_address)
            if accepted_at:
                updated = replace(
                    updated, consent_version=RISK_TEXT_VERSION, consent_at=accepted_at
                )
            self._require_network_ready(updated)
            return updated

        self._commit(change)

    def set_enabled(self, enabled: bool) -> None:
        """Paneli açar/kapatır (açık hedef durum). Parolasız açılamaz."""
        if not isinstance(enabled, bool):
            raise ValueError("Geçersiz panel durumu.")

        def change(current: RemoteAccessSettings) -> RemoteAccessSettings:
            if enabled and not current.password.configured:
                raise ValueError("Paneli açmadan önce panel parolası belirleyin.")
            return replace(current, enabled=enabled, bind_host=LOOPBACK_HOST)

        self._commit(change)

    def set_port(self, port: int) -> None:
        validate_port(port)
        self._commit(lambda current: replace(current, port=port))

    def set_password(
        self,
        password: str,
        is_local_pin: Callable[[str], bool] | None = None,
        *,
        context_words: Iterable[str] = (),
    ) -> None:
        """Panel parolasını kurala göre doğrulayıp özetini kaydeder.

        Çağıran, başarıdan sonra açık oturumları kapatmalıdır
        (``SessionStore.invalidate_all``); depo oturumları bilmez.
        """
        normalized = validate_password(password, is_local_pin, context_words=context_words)
        salt = os.urandom(16)
        iterations = PASSWORD_ITERATIONS
        digest = hashlib.pbkdf2_hmac("sha256", normalized.encode("utf-8"), salt, iterations)
        record = PasswordRecord(salt.hex(), digest.hex(), iterations)
        changed_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self._commit(
            lambda current: replace(current, password=record, password_changed_at=changed_at)
        )

    def clear_password(self) -> None:
        """Parolayı siler; parolasız panel olamayacağı için paneli de kapatır.

        Kapsam da "yalnız bu bilgisayar"a döner: yeni parola belirlenince panel
        kendiliğinden ağa açılmaz, yönetici kapsamı yeniden seçer.
        """
        self._commit(
            lambda current: replace(
                current,
                enabled=False,
                password=PasswordRecord(),
                password_changed_at="",
                scope=SCOPE_LOCAL,
            )
        )

    def verify_password(self, password: object) -> bool:
        """Parolayı sabit zamanlı karşılaştırır; istisna fırlatmaz, şüphede reddeder.

        Parola tanımsızken de sahte bir PBKDF2 koşulur; yanıt süresi parolanın
        tanımlı olup olmadığını ele vermez.
        """
        try:
            if not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH * 4:
                return False
            normalized = _normalize(password)
            if len(normalized) > MAX_PASSWORD_LENGTH:
                return False
            secret = normalized.encode("utf-8")
            record = self._settings.password
            if not record.configured or not 1 <= record.iterations <= MAX_PASSWORD_ITERATIONS:
                hashlib.pbkdf2_hmac("sha256", secret, _DUMMY_SALT, PASSWORD_ITERATIONS)
                return False
            salt = bytes.fromhex(record.salt)
            expected = bytes.fromhex(record.password_hash)
            digest = hashlib.pbkdf2_hmac("sha256", secret, salt, record.iterations)
            return hmac.compare_digest(digest, expected)
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Deneme sınırı
# ---------------------------------------------------------------------------

PANEL_FREE_FAILURES = 5
PANEL_DELAY_CAP_SECONDS = 300
GLOBAL_FAILURE_LIMIT = 10
GLOBAL_WINDOW_SECONDS = 60.0
GLOBAL_LOCKOUT_SECONDS = 300.0
# Tek adresten art arda bu kadar hata olunca uyarı üretilir; hatalar sürerse
# her CLIENT_ALARM_REPEAT hatada bir yinelenir (bekleme tavanında ~saatte bir).
CLIENT_ALARM_FAILURES = 8
CLIENT_ALARM_REPEAT = 12
# Adresten BAĞIMSIZ, başarılı girişle SIFIRLANMAYAN uzun pencere: son 24 saatte
# bu kadar hatalı deneme birikince uyarı üretilir ve bundan sonraki her hata
# bütün girişleri GLOBAL_LOCKOUT_SECONDS kadar kapatır (en çok ~12 tahmin/saat).
# Uyarı, sınır aşılmışken her SUSTAINED_ALARM_REPEAT hatada bir yinelenir.
SUSTAINED_FAILURE_LIMIT = 20
SUSTAINED_WINDOW_SECONDS = 24 * 3600.0
SUSTAINED_ALARM_REPEAT = 12
_SUSTAINED_TRACKED = 1024
# Geri döngü adreslerinin (127.0.0.0/8) ortak deneme anahtarı.
LOCAL_CLIENT_KEY = "yerel"
VERIFY_WAIT_SECONDS = 2.0
MAX_TRACKED_CLIENTS = 256
CLIENT_FORGET_SECONDS = 3600.0
# Faz 11 (K6): tek adres ağ genelindeki 24 saatlik sayaca en çok bu kadar hata
# "katar". Böylece bir adres tek başına ağ kilidini tetikleyemez (20'ye ulaşmak
# için en az dört ayrı adres gerekir); payını aşan adres yalnız KENDİNİ kilitler.
NETWORK_SHARE_PER_CLIENT = PANEL_FREE_FAILURES
# Bu süreçte doğru parolayla giriş yapmış ("tanınan") adresler: ağ kilidinden
# etkilenmezler. Küme sınırlıdır; en eski giriş düşer, süre dolunca unutulur.
MAX_RECOGNIZED_CLIENTS = 16
# ``take_sustained_alarm_kind`` sonuçları.
SUSTAINED_KIND_CLIENT = "adres"
SUSTAINED_KIND_NETWORK = "ag"
RECOGNIZED_FORGET_SECONDS = 24 * 3600.0


@dataclass(frozen=True, slots=True)
class ThrottleResult:
    """``PanelThrottle.attempt`` sonucu.

    ``code``: ``"tamam"`` doğrulandı · ``"hatali"`` parola denendi ve reddedildi ·
    ``"bekle"`` bu istemci bekleme süresinde (parola denenmedi) · ``"kilitli"``
    genel sınır aşıldı, bütün girişler kapalı (parola denenmedi) · ``"mesgul"``
    başka bir doğrulama sürüyor, sıra alınamadı (parola denenmedi).
    ``wait_seconds`` yeniden denemeden önce beklenecek süredir (0 = hemen).
    """

    ok: bool
    code: str
    wait_seconds: int = 0


def throttle_key(client: object) -> str:
    """Deneme sayacının anahtarı: geri döngü adreslerinin hepsi tek anahtardır.

    Yerel bir süreç kaynak adresini 127.0.0.0/8 içinde serbestçe seçebilir;
    bu adresler ayrı istemci sayılsaydı her biri yeni "serbest deneme" hakkı
    getirirdi. Diğer adresler olduğu gibi kalır.
    """
    text = str(client)
    return LOCAL_CLIENT_KEY if is_loopback_client(text) else text


class PanelThrottle:
    """Panel girişleri için bellekte tutulan deneme sınırı (Faz 11'de ağa göre).

    Üç ayrı engel vardır; hiçbiri diske yazılmaz, hepsi tekdüze saatle ölçülür:

    * ADRES BAŞI BEKLEME — istemci anahtarı başına (``throttle_key``:
      127.0.0.0/8'in tamamı tek anahtardır): 5 hatadan sonra üstel bekleme
      (2, 4, 8 … en çok 300 sn); başarılı giriş o anahtarın sayacını sıfırlar.
      Aynı anahtar art arda 8 hataya ulaşınca ``take_client_alarm`` bir kez
      ``True`` döner (hatalar sürerse her 12 hatada bir yinelenir).
    * ADRESİN KENDİ KİLİDİ — bir anahtarın son 24 saatteki hatası 20'ye
      ulaşınca (başarılı girişle SIFIRLANMAZ) o anahtarın bundan sonraki her
      hatası YALNIZ O ANAHTARI 300 sn kilitler (en çok ~12 tahmin/saat) ve
      ``take_sustained_alarm`` ``True`` döner. Geri döngü ("bu bilgisayar")
      için Faz 10'daki davranışın aynısıdır.
    * AĞ KİLİDİ — bu bilgisayar dışındaki, TANINMAYAN adresleri birlikte
      kapatır. İki yoldan kurulur: (kısa pencere) tanınmayan adreslerden 60 sn
      içinde 10'dan çok hata → 300 sn ve ``take_global_alarm``; (uzun pencere)
      tanınmayan adreslerin son 24 saatteki hataları, her adres en çok
      ``NETWORK_SHARE_PER_CLIENT`` (5) sayılarak toplandığında 20'ye ulaşmışsa,
      payını aşmamış bir adresin her yeni hatası → 300 sn ve
      ``take_sustained_alarm``. Dağıtık (adres değiştiren) tahmin böylece
      saatte ~12 denemeye iner.

    Kim kimi kilitleyebilir (K6):

    * Tek adres ağ kilidini tek başına KURAMAZ: kısa pencereye üstel bekleme
      izin vermez (60 sn'de en çok 9 hata), uzun pencerede payı 5'tir. Payını
      aşan adres yalnız kendi beklemesini ve kendi kilidini büyütür.
    * Ağ kilidi geri döngüyü ve "tanınan" adresleri ETKİLEMEZ. Tanınan adres,
      bu süreçte doğru parolayla giriş yapmış adrestir (en çok
      ``MAX_RECOGNIZED_CLIENTS``, son girişten 24 saat sonra unutulur; parola
      değişince ``forget_recognized`` ile silinir). Tanınan adresin hataları ağ
      sayaçlarına katılmaz; kendi beklemesi ve kendi kilidi sürer.
    * Bilinen sınır: payını tüketmiş N ayrı adres, her biri kendi kilidiyle
      saatte ~12 deneme yapabilir (toplam ~12×N). "Liste" kipinde N izin
      listesiyle sınırlıdır; her durumda kritik uyarı üretilir.

    Aynı anda tek parola doğrulaması koşar; sıra ``verify_wait_seconds``
    içinde gelmezse istek ``"mesgul"`` ile reddedilir (PBKDF2 seliyle
    işlemciyi meşgul etmeyi önler).

    Yerel ``LoginThrottle`` dosyasına dokunmaz; yeniden başlatmada sıfırlanır.
    Saat tekdüzedir ve sınama için dışarıdan verilebilir.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        verify_wait_seconds: float = VERIFY_WAIT_SECONDS,
    ) -> None:
        self._clock = clock
        self._verify_wait = max(0.0, float(verify_wait_seconds))
        self._state_lock = threading.Lock()
        self._gate = threading.Lock()
        # anahtar -> [art arda hata sayısı, son hata anı]
        self._clients: dict[str, list[float]] = {}
        # Ağ kilidinin kısa penceresi: tanınmayan, yerel olmayan hataların anları.
        self._recent_failures: deque[float] = deque()
        # Ağ kilidi (tanınmayan, yerel olmayan adresler için).
        self._locked_until: float | None = None
        # anahtar -> kendi kilidinin bitiş anı.
        self._key_locks: dict[str, float] = {}
        # Son 24 saatin hataları: (an, anahtar). Başarılı girişle silinmez.
        self._history: deque[tuple[float, str]] = deque(maxlen=_SUSTAINED_TRACKED)
        # anahtar -> son başarılı giriş anı (yalnız yerel olmayan adresler).
        self._recognized: dict[str, float] = {}
        self._recognized_generation = 0
        self._alarm_pending = False
        self._client_alarm_pending = False
        self._trip_count = 0
        self._sustained_over = 0
        self._sustained_alarm_pending = False
        # Bekleyen 24 saatlik uyarının türü: ağ kilidi mi, tek adresin kendi kilidi mi.
        self._sustained_alarm_kind = SUSTAINED_KIND_CLIENT
        self._sustained_trips = 0

    # -- iç yardımcılar (durum kilidi altında çağrılır) --

    def _client_wait(self, key: str, now: float) -> int:
        item = self._clients.get(key)
        if item is None:
            return 0
        if now - item[1] >= CLIENT_FORGET_SECONDS:
            del self._clients[key]
            return 0
        failures = int(item[0])
        if failures < PANEL_FREE_FAILURES:
            return 0
        exponent = min(failures - PANEL_FREE_FAILURES + 1, 16)
        delay = min(2 ** exponent, PANEL_DELAY_CAP_SECONDS)
        return max(0, math.ceil(item[1] + delay - now))

    def _is_exempt(self, key: str, now: float) -> bool:
        """Ağ kilidinden etkilenmeyen anahtar mı: bu bilgisayar ya da tanınan adres."""
        if key == LOCAL_CLIENT_KEY:
            return True
        seen = self._recognized.get(key)
        if seen is None:
            return False
        if now - seen >= RECOGNIZED_FORGET_SECONDS or now < seen:
            del self._recognized[key]
            return False
        return True

    def _global_wait(self, now: float) -> int:
        if self._locked_until is None:
            return 0
        if now >= self._locked_until:
            self._locked_until = None
            return 0
        return max(1, math.ceil(self._locked_until - now))

    def _key_wait(self, key: str, now: float) -> int:
        until = self._key_locks.get(key)
        if until is None:
            return 0
        if now >= until:
            del self._key_locks[key]
            return 0
        return max(1, math.ceil(until - now))

    def _lock_wait(self, key: str, now: float) -> int:
        """Bu anahtara uygulanan kilit: kendi kilidi ve (muaf değilse) ağ kilidi."""
        wait = self._key_wait(key, now)
        if not self._is_exempt(key, now):
            wait = max(wait, self._global_wait(now))
        return wait

    def _refusal(self, key: str) -> ThrottleResult | None:
        with self._state_lock:
            now = self._clock()
            locked = self._lock_wait(key, now)
            if locked:
                return ThrottleResult(False, "kilitli", locked)
            wait = self._client_wait(key, now)
            if wait:
                return ThrottleResult(False, "bekle", wait)
            return None

    def _lock_key(self, key: str, now: float) -> None:
        if key not in self._key_locks and len(self._key_locks) >= MAX_TRACKED_CLIENTS:
            for name in [name for name, until in self._key_locks.items() if now >= until]:
                del self._key_locks[name]
            if len(self._key_locks) >= MAX_TRACKED_CLIENTS:
                soonest = min(self._key_locks, key=lambda name: self._key_locks[name])
                del self._key_locks[soonest]
        self._key_locks[key] = now + GLOBAL_LOCKOUT_SECONDS

    def _record_failure(self, key: str) -> int:
        with self._state_lock:
            now = self._clock()
            item = self._clients.get(key)
            if item is None:
                if len(self._clients) >= MAX_TRACKED_CLIENTS:
                    oldest = min(self._clients, key=lambda name: self._clients[name][1])
                    del self._clients[oldest]
                item = self._clients[key] = [0, now]
            item[0] += 1
            item[1] = now
            failures = int(item[0])
            if (
                failures >= CLIENT_ALARM_FAILURES
                and (failures - CLIENT_ALARM_FAILURES) % CLIENT_ALARM_REPEAT == 0
            ):
                self._client_alarm_pending = True
            exempt = self._is_exempt(key, now)

            # Kısa pencere: yalnız tanınmayan ağ adreslerinin hataları sayılır.
            if not exempt:
                self._recent_failures.append(now)
                while (
                    self._recent_failures
                    and now - self._recent_failures[0] >= GLOBAL_WINDOW_SECONDS
                ):
                    self._recent_failures.popleft()
                if len(self._recent_failures) > GLOBAL_FAILURE_LIMIT:
                    self._locked_until = now + GLOBAL_LOCKOUT_SECONDS
                    self._recent_failures.clear()
                    self._alarm_pending = True
                    self._trip_count += 1

            # Uzun pencere (24 saat): anahtarın kendi toplamı ve ağın paylı toplamı.
            self._history.append((now, key))
            while self._history and now - self._history[0][0] >= SUSTAINED_WINDOW_SECONDS:
                self._history.popleft()
            counts: dict[str, int] = {}
            for _, name in self._history:
                counts[name] = counts.get(name, 0) + 1
            own = counts.get(key, 0)
            weight = sum(
                min(count, NETWORK_SHARE_PER_CLIENT)
                for name, count in counts.items()
                if not self._is_exempt(name, now)
            )
            tripped = False
            network_tripped = False
            if own >= SUSTAINED_FAILURE_LIMIT:
                # Bu anahtar tek başına sınırı aştı: yalnız kendisi kilitlenir.
                self._lock_key(key, now)
                tripped = True
            if (
                not exempt
                and weight >= SUSTAINED_FAILURE_LIMIT
                and own <= NETWORK_SHARE_PER_CLIENT
            ):
                # Dağıtık deneme: payını aşmamış adresin hatası ağ kilidini kurar.
                self._locked_until = max(self._locked_until or 0.0, now + GLOBAL_LOCKOUT_SECONDS)
                tripped = True
                network_tripped = True
            if tripped:
                if self._sustained_over % SUSTAINED_ALARM_REPEAT == 0:
                    self._sustained_alarm_pending = True
                    self._sustained_alarm_kind = (
                        SUSTAINED_KIND_NETWORK if network_tripped else SUSTAINED_KIND_CLIENT
                    )
                elif network_tripped and self._sustained_alarm_pending:
                    # Bekleyen uyarı varken ağ kilidi de kurulduysa daha geniş olan bildirilir.
                    self._sustained_alarm_kind = SUSTAINED_KIND_NETWORK
                self._sustained_over += 1
                self._sustained_trips += 1
            elif weight < SUSTAINED_FAILURE_LIMIT and max(counts.values()) < SUSTAINED_FAILURE_LIMIT:
                # Hiçbir sınır aşılmış değil: sonraki aşım uyarıyı hemen üretir.
                self._sustained_over = 0
            return max(self._lock_wait(key, now), self._client_wait(key, now))

    def _record_success(self, key: str, generation: int) -> None:
        with self._state_lock:
            self._clients.pop(key, None)
            if key == LOCAL_CLIENT_KEY or generation != self._recognized_generation:
                # Doğrulama sürerken parola değişti: eski parolayla giren adres
                # tanınan (ağ kilidinden muaf) sayılmaz.
                return
            now = self._clock()
            if key not in self._recognized and len(self._recognized) >= MAX_RECOGNIZED_CLIENTS:
                oldest = min(self._recognized, key=lambda name: self._recognized[name])
                del self._recognized[oldest]
            self._recognized[key] = now

    # -- açık arayüz --

    def attempt(self, client: str, check: Callable[[], bool]) -> ThrottleResult:
        """Tek adımda "sınır var mı → sırayı al → doğrula → sonucu kaydet".

        ``check`` yalnız ``"tamam"``/``"hatali"`` sonuçlarında çağrılmıştır.
        ``check`` istisna fırlatırsa deneme hatalı sayılır ve istisna iletilir.
        """
        key = throttle_key(client)
        refused = self._refusal(key)
        if refused is not None:
            return refused
        if not self._gate.acquire(timeout=self._verify_wait):
            return ThrottleResult(False, "mesgul", 1)
        try:
            # Sıra beklenirken başkaları hata yapmış olabilir: yeniden bak.
            refused = self._refusal(key)
            if refused is not None:
                return refused
            with self._state_lock:
                generation = self._recognized_generation
            try:
                verified = bool(check())
            except BaseException:
                self._record_failure(key)
                raise
            if verified:
                self._record_success(key, generation)
                return ThrottleResult(True, "tamam", 0)
            return ThrottleResult(False, "hatali", self._record_failure(key))
        finally:
            self._gate.release()

    def wait_seconds(self, client: str) -> int:
        """Bu istemcinin beklemesi gereken süre (ona uygulanan kilitler dâhil; 0 = serbest)."""
        key = throttle_key(client)
        with self._state_lock:
            now = self._clock()
            return max(self._lock_wait(key, now), self._client_wait(key, now))

    def is_recognized(self, client: str) -> bool:
        """Adres bu süreçte doğru parolayla giriş yapmış mı (ağ kilidinden muaf)."""
        key = throttle_key(client)
        with self._state_lock:
            return key != LOCAL_CLIENT_KEY and self._is_exempt(key, self._clock())

    def forget_recognized(self) -> int:
        """Tanınan adresleri siler (parola değişimi); silinen sayıyı döndürür."""
        with self._state_lock:
            count = len(self._recognized)
            self._recognized.clear()
            self._recognized_generation += 1
            return count

    @property
    def global_lockout_remaining(self) -> int:
        """Ağ kilidinin kalan süresi (tanınmayan, bu bilgisayar dışındaki adresler için)."""
        with self._state_lock:
            return self._global_wait(self._clock())

    @property
    def global_trip_count(self) -> int:
        """Ağ kilidinin kısa penceresinin bu çalışmada kaç kez aşıldığı."""
        with self._state_lock:
            return self._trip_count

    @property
    def sustained_trip_count(self) -> int:
        """24 saatlik sınırlar aşılmışken kaydedilen (kilit kuran) hatalı deneme sayısı."""
        with self._state_lock:
            return self._sustained_trips

    def take_sustained_alarm(self) -> bool:
        """24 saatlik sınır aşıldıysa (ya da aşım sürüyorsa) bir kez ``True`` döner."""
        return self.take_sustained_alarm_kind() is not None

    def take_sustained_alarm_kind(self) -> str | None:
        """Bekleyen 24 saatlik uyarının türünü bir kez döndürür, yoksa ``None``.

        ``SUSTAINED_KIND_NETWORK``: ağ kilidi kuruldu (tanınmayan ağ adreslerinin
        hepsi etkilenir). ``SUSTAINED_KIND_CLIENT``: tek adres kendi sınırını aştı
        (yalnız o adres kilitlenir).
        """
        with self._state_lock:
            if not self._sustained_alarm_pending:
                return None
            self._sustained_alarm_pending = False
            return self._sustained_alarm_kind

    def take_global_alarm(self) -> bool:
        """Ağ kilidinin kısa penceresi son sorgudan beri aşıldıysa bir kez ``True`` döner."""
        with self._state_lock:
            pending = self._alarm_pending
            self._alarm_pending = False
            return pending

    def take_client_alarm(self) -> bool:
        """Bir adres art arda hata eşiğine ulaştıysa bir kez ``True`` döner."""
        with self._state_lock:
            pending = self._client_alarm_pending
            self._client_alarm_pending = False
            return pending

    def reset(self) -> None:
        """Bütün sayaçları ve kilitleri siler (yalnız yerel yönetici eylemi).

        Tanınan adresler korunur: onlar doğru parolayla kazanılmıştır ve yalnız
        parola değişince (``forget_recognized``) silinir.
        """
        with self._state_lock:
            self._clients.clear()
            self._recent_failures.clear()
            self._locked_until = None
            self._key_locks.clear()
            self._history.clear()
            self._alarm_pending = False
            self._client_alarm_pending = False
            self._sustained_over = 0
            self._sustained_alarm_pending = False


# ---------------------------------------------------------------------------
# Oturumlar
# ---------------------------------------------------------------------------

SESSION_IDLE_SECONDS = 15 * 60.0
SESSION_ABSOLUTE_SECONDS = 8 * 3600.0
MAX_SESSIONS = 5
_MAX_TOKEN_INPUT_LENGTH = 128


@dataclass(frozen=True, slots=True)
class Session:
    """Bir panel oturumunun değişmez anlık görüntüsü (saatler tekdüzedir)."""

    session_id: str
    csrf_token: str
    client: str
    role: str
    label: str
    created_at: float
    last_seen: float


def _token_key(token: str) -> str:
    # Tabloda belirtecin kendisi değil özeti tutulur; arama süresi belirtecin
    # doğru öneki hakkında bilgi sızdırmaz.
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


class SessionStore:
    """Yalnız bellekte duran panel oturumları; iş parçacığı güvenlidir.

    Kimlik ve CSRF belirteci ``secrets.token_urlsafe(32)`` ile üretilir.
    Oturum, açıldığı istemci adresine bağlıdır. Boşta 15 dk, toplamda 8 saat
    sonra geçersizdir; süre her aramada denetlenir. En çok 5 oturum tutulur,
    yenisi açılırken en eskisi düşer. Uygulama yeniden başlayınca hepsi biter.

    ``generation`` her ``invalidate_all`` çağrısında artar. Giriş, parolayı
    doğrulamadan ÖNCE kuşağı okur ve oturumu ``create_if_current`` ile açar:
    doğrulama sürerken parola değiştiyse (kuşak ilerlediyse) eski parolayla
    doğrulanmış giriş oturum alamaz.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        idle_seconds: float = SESSION_IDLE_SECONDS,
        absolute_seconds: float = SESSION_ABSOLUTE_SECONDS,
        max_sessions: int = MAX_SESSIONS,
    ) -> None:
        self._clock = clock
        self._idle = float(idle_seconds)
        self._absolute = float(absolute_seconds)
        self._max = max(1, int(max_sessions))
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self._generation = 0

    @property
    def generation(self) -> int:
        """Oturum kuşağı; ``invalidate_all`` her çağrıda bir artırır."""
        with self._lock:
            return self._generation

    def _expired(self, session: Session, now: float) -> bool:
        return (
            now - session.last_seen >= self._idle
            or now - session.created_at >= self._absolute
            # Saat geri gitmişse (olmamalı) oturum güvenli tarafta düşer.
            or now < session.created_at
        )

    def _prune(self, now: float) -> None:
        for key in [key for key, item in self._sessions.items() if self._expired(item, now)]:
            del self._sessions[key]

    def create(self, client: str, *, role: str = "nobetci", label: str = "panel") -> Session:
        with self._lock:
            return self._create_locked(client, role, label)

    def create_if_current(
        self, client: str, generation: int, *, role: str = "nobetci", label: str = "panel"
    ) -> Session | None:
        """Kuşak hâlâ ``generation`` ise oturum açar; değiştiyse ``None`` döner.

        Karşılaştırma ve oturum açma aynı kilit altındadır: ``invalidate_all``
        ya bu çağrıdan önce koşmuştur (oturum açılmaz) ya da sonra koşar
        (açılan oturum silinir).
        """
        with self._lock:
            if generation != self._generation:
                return None
            return self._create_locked(client, role, label)

    def _create_locked(self, client: str, role: str, label: str) -> Session:
        now = self._clock()
        self._prune(now)
        while len(self._sessions) >= self._max:
            oldest = min(self._sessions, key=lambda key: self._sessions[key].created_at)
            del self._sessions[oldest]
        session = Session(
            session_id=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
            client=str(client),
            role=role,
            label=label,
            created_at=now,
            last_seen=now,
        )
        self._sessions[_token_key(session.session_id)] = session
        return session

    def get(self, session_id: object, client: object, *, touch: bool = True) -> Session | None:
        """Geçerli oturumu döndürür; süresi dolmuş, bilinmeyen ya da başka
        adresten gelen kimlik için ``None``.

        ``touch=False`` boşta kalma sayacını ilerletmez: kendiliğinden yenilenen
        durum sorgusu (``/durum.json``) açık unutulmuş sekmeyi canlı tutmasın.
        """
        if (
            not isinstance(session_id, str)
            or not session_id
            or len(session_id) > _MAX_TOKEN_INPUT_LENGTH
            or not isinstance(client, str)
        ):
            return None
        key = _token_key(session_id)
        with self._lock:
            now = self._clock()
            session = self._sessions.get(key)
            if session is None:
                return None
            if self._expired(session, now):
                del self._sessions[key]
                return None
            if not hmac.compare_digest(
                session.client.encode("utf-8", "surrogatepass"),
                client.encode("utf-8", "surrogatepass"),
            ):
                return None
            if touch:
                session = replace(session, last_seen=now)
                self._sessions[key] = session
            return session

    def check_csrf(self, session_id: object, client: object, token: object) -> bool:
        """Oturum geçerli ve CSRF belirteci eşleşiyorsa ``True`` (sabit zamanlı)."""
        session = self.get(session_id, client, touch=False)
        if session is None or not isinstance(token, str) or len(token) > _MAX_TOKEN_INPUT_LENGTH:
            return False
        return hmac.compare_digest(
            session.csrf_token.encode("utf-8"), token.encode("utf-8", "surrogatepass")
        )

    def remove(self, session_id: object) -> bool:
        if not isinstance(session_id, str) or len(session_id) > _MAX_TOKEN_INPUT_LENGTH:
            return False
        with self._lock:
            return self._sessions.pop(_token_key(session_id), None) is not None

    def remove_where(self, predicate: Callable[[Session], bool]) -> int:
        """``predicate`` doğru dönen oturumları kapatır; kapatılan sayıyı döndürür.

        Erişim kapsamı ya da izin listesi daraldığında artık izinli olmayan
        adreslerin oturumlarını düşürmek içindir. Yüklem hata verirse o oturum
        güvenli tarafta kapatılır. Kuşak ilerlemez (öbür girişler etkilenmez).
        """
        with self._lock:
            doomed: list[str] = []
            for key, session in self._sessions.items():
                try:
                    drop = bool(predicate(session))
                except Exception:
                    drop = True
                if drop:
                    doomed.append(key)
            for key in doomed:
                del self._sessions[key]
            return len(doomed)

    def clients(self) -> tuple[str, ...]:
        """Açık oturumların istemci adresleri (süresi dolanlar hariç)."""
        with self._lock:
            self._prune(self._clock())
            return tuple(session.client for session in self._sessions.values())

    def invalidate_all(self) -> int:
        """Bütün oturumları kapatır (parola değişimi, panel kapatma); sayıyı döndürür."""
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            self._generation += 1
            return count

    def count(self) -> int:
        with self._lock:
            self._prune(self._clock())
            return len(self._sessions)


# ---------------------------------------------------------------------------
# İstemci adresi sınıflandırma (saf işlevler)
# ---------------------------------------------------------------------------

_LOOPBACK_NETWORK = ipaddress.ip_network("127.0.0.0/8")
_PRIVATE_NETWORKS = (
    _LOOPBACK_NETWORK,
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
)


def _client_ipv4(address: object) -> ipaddress.IPv4Address | None:
    """Metni IPv4 adresine çevirir (IPv4-eşlemeli IPv6 dâhil); şüphede ``None``."""
    if not isinstance(address, str) or not address or len(address) > 64:
        return None
    # Boşluk, kapsam kimliği, köşeli ayraç ya da ASCII dışı rakam kabul edilmez.
    if not address.isascii() or any(char.isspace() or char in "%[]/" for char in address):
        return None
    dotted = address.rsplit(":", 1)[-1]
    if ":" not in address or "." in dotted:
        # Düz IPv4 ya da IPv6 içine gömülü noktalı bölüm (``::ffff:a.b.c.d``).
        parts = dotted.split(".")
        if len(parts) != 4:
            return None
        for part in parts:
            # "010" gibi baştan sıfırlı biçim sekizli sayılabilir: reddedilir.
            if not part.isdigit() or len(part) > 3 or (len(part) > 1 and part[0] == "0"):
                return None
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address):
        return parsed.ipv4_mapped
    return parsed


def is_private_client(address: object) -> bool:
    """İstemci adresi özel ağdan mı (saf işlev, istisna fırlatmaz).

    Kabul: 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16,
    169.254.0.0/16 ve bunların IPv4-eşlemeli IPv6 biçimi (``::ffff:a.b.c.d``).
    Ret: geri kalan her şey — genel adresler, 100.64.0.0/10 (operatör NAT'ı),
    yerel IPv6 (``::1``, ``fe80::``, ``fc00::``), baştan sıfırlı ya da boşluklu
    yazım, kapsam kimliği, metin olmayan girdi.
    """
    parsed = _client_ipv4(address)
    return parsed is not None and any(parsed in network for network in _PRIVATE_NETWORKS)


def is_loopback_client(address: object) -> bool:
    """İstemci bu bilgisayarın kendisi mi (127.0.0.0/8 ya da eşlemeli biçimi).

    Bu adresler her erişim kapsamında izinlidir; yerel dinleyici yalnız
    bunlardan gelen bağlantıyı kabul eder.
    """
    parsed = _client_ipv4(address)
    return parsed is not None and parsed in _LOOPBACK_NETWORK


# ---------------------------------------------------------------------------
# Yerel ağ: istemci kabul kararı, izin listesi, bağlanma adresi (Faz 11)
# ---------------------------------------------------------------------------

# Panelin ağdan kabul ettiği TEK adres kümesi (RFC 1918). Otomatik adresler
# (169.254.0.0/16) bilinçli olarak DIŞARIDADIR: DHCP'den adres alamayan her
# cihaz bu aralıktan kendine adres uydurur; kalıcı değildir, sahibi belli
# olmaz. Bu yüzden ne istemci, ne izin listesi girdisi, ne de bağlanma adresi
# olarak kabul edilir. ``is_private_client`` (Faz 10) değişmedi; ağ kararı
# bu daha dar kümeyle verilir.
_LAN_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_LINK_LOCAL_NETWORK = ipaddress.ip_network("169.254.0.0/16")
_ALLOWLIST_SEPARATORS = re.compile(r"[\s,;]+")
_ALLOWLIST_EXAMPLE = "Örnek: 192.168.1.25 ya da 192.168.1.0/24."


def is_lan_client(address: object) -> bool:
    """Adres okul içi (özel) ağdan mı: 10/8, 172.16/12, 192.168/16 (saf işlev).

    Geri döngü, otomatik adres (169.254/16), operatör NAT'ı (100.64/10), genel
    adresler ve her tür IPv6 ``False`` döner.
    """
    parsed = _client_ipv4(address)
    return parsed is not None and any(parsed in network for network in _LAN_NETWORKS)


@dataclass(frozen=True, slots=True)
class ClientDecision:
    """``decide_client`` sonucu.

    ``reason`` kısa sabit koddur. İzin: ``"bu_bilgisayar"`` (geri döngü ya da
    panelin kendi ağ adresi) · ``"yerel_ag"`` · ``"liste"``. Ret:
    ``"adres_gecersiz"`` (ayrıştırılamayan / IPv6) · ``"ag_disi"`` (özel ağ
    dışı: genel internet, otomatik adres, operatör NAT'ı) · ``"kapsam"``
    (panel yalnız bu bilgisayara açık) · ``"liste_disi"``.
    ``local`` istemcinin bu bilgisayarın kendisi olduğunu bildirir.
    """

    allowed: bool
    reason: str
    local: bool = False


def decide_client(
    scope: object,
    allowlist: Iterable[object],
    peer: object,
    *,
    own_address: object = "",
) -> ClientDecision:
    """İstemci kabul kararı: ``(etkin kapsam, izin listesi, karşı adres)`` → izin/ret.

    Saf işlevdir ve istisna fırlatmaz. ``peer`` YALNIZ soketin karşı adresidir;
    istek başlıkları (X-Forwarded-For vb.) bu karara hiç girmez. Sıra:

    1. Adres ayrıştırılamıyorsa ret.
    2. Geri döngü (127.0.0.0/8) her kapsamda izinlidir.
    3. Özel ağ dışı adres her kapsamda reddedilir; bunu kapatan ayar yoktur.
    4. ``own_address`` (panelin dinlediği ağ adresi) bu bilgisayarın kendisidir.
    5. Kapsam "yalnız bu bilgisayar" (ya da tanınmayan değer) ise ret.
    6. "Yerel ağ" kapsamında izin; "liste" kapsamında yalnız listedeki adres
       ya da alt ağlar. Ayrıştırılamayan liste girdisi kimseye izin vermez.
    """
    parsed = _client_ipv4(peer)
    if parsed is None:
        return ClientDecision(False, "adres_gecersiz")
    if parsed in _LOOPBACK_NETWORK:
        return ClientDecision(True, "bu_bilgisayar", True)
    if not any(parsed in network for network in _LAN_NETWORKS):
        return ClientDecision(False, "ag_disi")
    own = _client_ipv4(own_address)
    if own is not None and own == parsed:
        return ClientDecision(True, "bu_bilgisayar", True)
    if scope == SCOPE_NETWORK:
        return ClientDecision(True, "yerel_ag")
    if scope == SCOPE_LIST:
        try:
            entries = tuple(allowlist)
        except TypeError:
            entries = ()
        for entry in entries:
            try:
                network = _allowlist_network(entry)
            except ValueError:
                continue
            if parsed in network:
                return ClientDecision(True, "liste")
        return ClientDecision(False, "liste_disi")
    return ClientDecision(False, "kapsam")


def _strict_ipv4(text: str) -> ipaddress.IPv4Address | None:
    """Yalnız düz, baştan sıfırsız noktalı dörtlü (``192.168.1.20``)."""
    if ":" in text:
        return None
    return _client_ipv4(text)


def _shown(entry: object) -> str:
    """Hata iletisinde gösterilecek girdi (yöneticinin kendi yazdığı metin; kısaltılır)."""
    text = str(entry)
    text = "".join(char if char.isprintable() else "?" for char in text)
    return text if len(text) <= 40 else text[:37] + "…"


def _minimum_prefix(address: ipaddress.IPv4Address) -> int | None:
    """Adresin ait olduğu özel aralıkta yazılabilecek en küçük alt ağ uzunluğu."""
    for network in _LAN_NETWORKS:
        if address in network:
            return network.prefixlen
    return None


def _allowlist_network(entry: object, *, strict: bool = False) -> ipaddress.IPv4Network:
    """Tek liste girdisini alt ağa çevirir; kabul edilmiyorsa Türkçe ``ValueError``.

    ``strict=True`` (yöneticinin yazdığı metin için): ``192.168.1.25/24`` gibi
    hem tek adres hem alt ağ gibi yazılmış girdi sessizce bütün alt ağa
    genişletilmez, reddedilir ve iki doğru yazım gösterilir.
    """
    if not isinstance(entry, str):
        raise ValueError("İzin listesi satırı metin olmalıdır.")
    text = entry.strip()
    address_text, separator, prefix_text = text.partition("/")
    address = _strict_ipv4(address_text)
    if address is None:
        raise ValueError(f"'{_shown(text)}' geçerli bir adres değil. {_ALLOWLIST_EXAMPLE}")
    prefix = 32
    if separator:
        if not (prefix_text.isascii() and prefix_text.isdigit() and len(prefix_text) <= 2):
            raise ValueError(
                f"'{_shown(text)}' geçerli bir alt ağ değil; eğik çizgiden sonra 8–32 arası "
                f"bir sayı yazın. {_ALLOWLIST_EXAMPLE}"
            )
        prefix = int(prefix_text)
        if prefix > 32:
            raise ValueError(
                f"'{_shown(text)}' geçerli bir alt ağ değil; eğik çizgiden sonraki sayı en çok "
                f"32 olabilir. {_ALLOWLIST_EXAMPLE}"
            )
    network = ipaddress.ip_network((int(address), prefix), strict=False)
    if network.subnet_of(_LOOPBACK_NETWORK):
        raise ValueError(
            f"'{_shown(text)}' bu bilgisayarın kendi adresidir. Bu bilgisayar her zaman "
            "izinlidir; listeye yazmayın."
        )
    if network.subnet_of(_LINK_LOCAL_NETWORK):
        raise ValueError(
            f"'{_shown(text)}' otomatik adrestir (169.254.x.x): cihaz ağdan adres alamadığında "
            "verilir, kalıcı değildir ve listeye eklenemez."
        )
    if not any(network.subnet_of(private) for private in _LAN_NETWORKS):
        minimum = _minimum_prefix(address)
        if minimum is not None:
            # Adres okul içi aralıkta; sorun eğik çizgiden sonraki sayıda.
            raise ValueError(
                f"'{_shown(text)}' okul içi (özel) ağ aralığından daha geniş: eğik çizgiden sonraki sayı çok küçük. "
                f"Bu adres için en az {minimum} yazılabilir; çoğu okul ağında "
                f"{address.exploded.rsplit('.', 1)[0]}.0/24 yeterlidir."
            )
        raise ValueError(
            f"'{_shown(text)}' okul içi (özel) ağ adresi değil. Yalnız 10.x.x.x, "
            "172.16–31.x.x ve 192.168.x.x adresleri yazılabilir; internet adresleri "
            "hiçbir ayarla kabul edilmez."
        )
    if strict and separator and prefix < 32 and int(address) != int(network.network_address):
        raise ValueError(
            f"'{_shown(text)}' hem tek adres hem alt ağ gibi yazılmış. Tek bilgisayar için "
            f"yalnız {address} yazın; o ağdaki bütün cihazlar ({network.num_addresses} adres) "
            f"için {network} yazın."
        )
    return network


def normalize_allowlist(entries: Iterable[object], *, strict: bool = False) -> tuple[str, ...]:
    """Girdileri doğrular ve tek biçime getirir; sıra korunur, yinelenen atılır.

    Tek adres ``192.168.1.25``, alt ağ ``192.168.1.0/24`` biçiminde yazılır
    (``192.168.1.7/24`` → ``192.168.1.0/24``; ``strict=True`` ise bu karışık
    yazım reddedilir — ayar penceresi böyle çağırır). En çok
    ``MAX_ALLOWLIST_ENTRIES`` girdi. Geçersiz girdide kullanıcıya gösterilecek
    Türkçe ``ValueError``.
    """
    if isinstance(entries, (str, bytes)):
        raise ValueError("İzin listesi satırlardan oluşmalıdır.")
    try:
        items = list(entries)
    except TypeError as exc:
        raise ValueError("İzin listesi satırlardan oluşmalıdır.") from exc
    result: list[str] = []
    for item in items:
        if isinstance(item, str) and not item.strip():
            continue
        network = _allowlist_network(item, strict=strict)
        text = str(network.network_address) if network.prefixlen == 32 else str(network)
        if text not in result:
            result.append(text)
        if len(result) > MAX_ALLOWLIST_ENTRIES:
            raise ValueError(
                f"İzin listesine en çok {MAX_ALLOWLIST_ENTRIES} satır yazılabilir. Tek tek "
                "adres yerine alt ağ yazmayı deneyin (ör. 192.168.1.0/24)."
            )
    return tuple(result)


def parse_allowlist(value: object) -> tuple[str, ...]:
    """Yöneticinin yazdığı metni (ya da girdi dizisini) izin listesine çevirir.

    Metinde girdiler boşluk, virgül, noktalı virgül ya da satır sonuyla
    ayrılabilir. Boş metin boş listedir. Hata iletileri Türkçedir ve hatalı
    girdiyi gösterir.
    """
    if value is None:
        return ()
    if isinstance(value, str):
        if len(value) > 16 * 1024:
            raise ValueError("İzin listesi çok uzun.")
        return normalize_allowlist(part for part in _ALLOWLIST_SEPARATORS.split(value) if part)
    return normalize_allowlist(value)  # type: ignore[arg-type]


def format_allowlist(entries: Iterable[str]) -> str:
    """İzin listesini düzenleme kutusu için satır satır metne çevirir."""
    return "\n".join(str(entry) for entry in entries)


def validate_bind_address(address: object) -> str:
    """Panelin ağda dinleyeceği adresi doğrular; normalleştirilmiş metni döndürür.

    Yalnız tek, özel ağdan (10/8, 172.16/12, 192.168/16) bir IPv4 adresi kabul
    edilir. ``0.0.0.0`` (bütün arayüzler), geri döngü, otomatik adres, genel
    adres ve IPv6 Türkçe ``ValueError`` ile reddedilir.
    """
    if not isinstance(address, str):
        raise ValueError("Bağlanma adresi metin olmalıdır.")
    text = address.strip()
    parsed = _strict_ipv4(text)
    if parsed is None:
        raise ValueError(
            f"'{_shown(text)}' geçerli bir IPv4 adresi değil. Listeden bu bilgisayarın "
            "ağ adresini seçin (ör. 192.168.1.10)."
        )
    if int(parsed) == 0:
        raise ValueError(
            "Panel bütün ağ arayüzlerine (0.0.0.0) açılamaz; bu bilgisayarın tek bir "
            "ağ adresini seçin."
        )
    if parsed in _LOOPBACK_NETWORK:
        raise ValueError(
            "127.x.x.x bu bilgisayarın kendi adresidir ve her zaman dinlenir; ağ için "
            "bu bilgisayarın okul ağındaki adresini seçin."
        )
    if parsed in _LINK_LOCAL_NETWORK:
        raise ValueError(
            "169.254.x.x otomatik adrestir (ağdan adres alınamadığında verilir); panel "
            "bu adreste açılamaz. Ağ bağlantısını ve modemdeki adres ayarını denetleyin."
        )
    if not any(parsed in network for network in _LAN_NETWORKS):
        raise ValueError(
            f"'{_shown(text)}' okul içi (özel) ağ adresi değil; panel yalnız 10.x.x.x, "
            "172.16–31.x.x ya da 192.168.x.x adresinde açılabilir."
        )
    return str(parsed)


# ---------------------------------------------------------------------------
# Bu bilgisayarın IPv4 adresleri (soket açmadan, ağa hiçbir şey göndermeden)
# ---------------------------------------------------------------------------
#
# Yaygın "UDP soketi aç, dış adrese bağlan, kendi adresini oku" yöntemi bilinçli
# olarak KULLANILMAZ: bu modül ağ modülü içe aktarmaz ve uygulama giden bağlantı
# açmaz. Windows'ta işletim sisteminin adres tablosu (iphlpapi ``GetIpAddrTable``),
# Linux'ta ``ip -o -4 addr show`` çıktısı, o da yoksa ``/proc/net/fib_trie``
# okunur. Hepsi yereldir.


@dataclass(frozen=True, slots=True)
class LocalInterface:
    """Bu bilgisayarın bir IPv4 adresi ve (biliniyorsa) alt ağ uzunluğu."""

    address: str
    prefix: int | None = None

    @property
    def network(self) -> str | None:
        """Adresin alt ağı (``192.168.1.0/24``); uzunluk bilinmiyorsa ``None``."""
        if self.prefix is None:
            return None
        try:
            return str(ipaddress.ip_network((self.address, self.prefix), strict=False))
        except ValueError:
            return None


def _lan_interfaces(pairs: Iterable[tuple[str, int | None]]) -> tuple[LocalInterface, ...]:
    """Ham (adres, uzunluk) çiftlerinden yalnız özel ağ adreslerini, sıralı ve tekil döndürür."""
    found: dict[str, int | None] = {}
    for address, prefix in pairs:
        if not is_lan_client(address) or ":" in address:
            continue
        if prefix is not None and not 1 <= prefix <= 32:
            prefix = None
        if found.get(address) is None:
            found[address] = prefix
    ordered = sorted(found, key=lambda item: int(ipaddress.IPv4Address(item)))
    return tuple(LocalInterface(address, found[address]) for address in ordered)


_IPADDR_ROW = struct.Struct("<4sI4sIIHH")
# wType bayrakları: bağlantısı kesilmiş ya da silinmekte olan adres sayılmaz.
_MIB_IPADDR_DISCONNECTED = 0x0008
_MIB_IPADDR_DELETED = 0x0040


def _parse_ipaddr_table(data: bytes) -> list[tuple[str, int | None]]:
    """Windows ``MIB_IPADDRTABLE`` baytlarını (adres, alt ağ uzunluğu) çiftlerine çevirir."""
    if len(data) < 4:
        return []
    (count,) = struct.unpack_from("<I", data, 0)
    pairs: list[tuple[str, int | None]] = []
    for index in range(min(count, 4096)):
        offset = 4 + index * _IPADDR_ROW.size
        if offset + _IPADDR_ROW.size > len(data):
            break
        raw_address, _, raw_mask, _, _, _, kind = _IPADDR_ROW.unpack_from(data, offset)
        if kind & (_MIB_IPADDR_DISCONNECTED | _MIB_IPADDR_DELETED):
            continue
        address = ".".join(str(byte) for byte in raw_address)
        mask = int.from_bytes(raw_mask, "big")
        ones = bin(mask).count("1")
        # Bitişik olmayan maske geçersizdir: uzunluk bilinmiyor sayılır.
        contiguous = mask == ((0xFFFFFFFF << (32 - ones)) & 0xFFFFFFFF) if ones else False
        pairs.append((address, ones if contiguous else None))
    return pairs


_IP_ADDR_LINE = re.compile(r"\binet\s+([0-9]{1,3}(?:\.[0-9]{1,3}){3})/([0-9]{1,2})\b")
_FIB_TRIE_ADDRESS = re.compile(r"^\s*\|--\s+([0-9]{1,3}(?:\.[0-9]{1,3}){3})\s*$")


def _parse_ip_addr_output(text: str) -> list[tuple[str, int | None]]:
    """``ip -o -4 addr show`` çıktısından (adres, alt ağ uzunluğu) çiftleri."""
    return [(match.group(1), int(match.group(2))) for match in _IP_ADDR_LINE.finditer(text)]


def _parse_fib_trie(text: str) -> list[tuple[str, int | None]]:
    """``/proc/net/fib_trie`` içindeki yerel (``host LOCAL``) adresler; uzunluk bilinmez."""
    pairs: list[tuple[str, int | None]] = []
    previous: str | None = None
    for line in text.splitlines():
        match = _FIB_TRIE_ADDRESS.match(line)
        if match:
            previous = match.group(1)
            continue
        if previous is not None and "/32 host LOCAL" in line:
            pairs.append((previous, None))
        previous = None
    return pairs


def _windows_address_table() -> bytes:
    import ctypes

    get_table = ctypes.windll.iphlpapi.GetIpAddrTable  # type: ignore[attr-defined]
    size = ctypes.c_ulong(0)
    get_table(None, ctypes.byref(size), 0)
    for _ in range(3):
        if size.value <= 0 or size.value > 1024 * 1024:
            return b""
        buffer = ctypes.create_string_buffer(size.value)
        result = get_table(buffer, ctypes.byref(size), 0)
        if result == 0:
            return buffer.raw
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER: tablo büyüdü, yeniden dene
            return b""
    return b""


def _linux_address_pairs() -> list[tuple[str, int | None]]:
    import subprocess

    tool = shutil.which("ip") or next(
        (path for path in ("/usr/sbin/ip", "/sbin/ip", "/usr/bin/ip", "/bin/ip") if os.path.exists(path)),
        None,
    )
    if tool:
        try:
            completed = subprocess.run(
                [tool, "-o", "-4", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            pairs = _parse_ip_addr_output(completed.stdout or "")
            if pairs:
                return pairs
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    try:
        with open("/proc/net/fib_trie", "r", encoding="ascii", errors="replace") as handle:
            return _parse_fib_trie(handle.read(1024 * 1024))
    except OSError:
        return []


def _read_address_pairs() -> list[tuple[str, int | None]] | None:
    """İşletim sisteminin adres tablosu; OKUNAMADIYSA ``None`` (istisna fırlatmaz).

    "Okunamadı" ile "okundu ama okul ağı adresi yok" ayrı durumlardır: tabloda
    en az bir satır (her bilgisayarda bulunan geri döngü satırı) görüldüyse okuma
    başarılıdır. Kablosu çekilmiş tek ağ kartlı bilgisayarda tablo okunur ve
    yalnız 127.0.0.1 kalır; bu "adres yok" demektir, "bilinmiyor" değil.
    """
    try:
        if sys.platform == "win32":
            data = _windows_address_table()
            if len(data) < 4 or struct.unpack_from("<I", data, 0)[0] == 0:
                return None
            return _parse_ipaddr_table(data)
        pairs = _linux_address_pairs()
        return pairs if pairs else None
    except Exception:
        return None


def local_ipv4_interfaces() -> tuple[LocalInterface, ...]:
    """Bu bilgisayarın okul ağına bakan (özel) IPv4 adresleri; istisna fırlatmaz.

    Soket açmaz, ağa veri göndermez. Geri döngü, otomatik (169.254) ve genel
    adresler listelenmez. Boş demet iki anlama gelebilir (adres yok ya da tablo
    okunamadı); ikisini ayırmak gerekiyorsa ``read_local_ipv4_addresses`` kullanın.
    """
    try:
        pairs = _read_address_pairs()
        return _lan_interfaces(pairs) if pairs is not None else ()
    except Exception:
        return ()


def read_local_ipv4_addresses() -> tuple[str, ...] | None:
    """Okul ağına bakan IPv4 adresleri; adres tablosu OKUNAMADIYSA ``None``.

    Boş demet "tablo okundu, okul ağı adresi yok" demektir (kablo çekilmiş,
    Wi-Fi kopmuş). Panel sunucusu seçili adresin kaybını bununla anlar.
    İstisna fırlatmaz.
    """
    try:
        pairs = _read_address_pairs()
        if pairs is None:
            return None
        return tuple(item.address for item in _lan_interfaces(pairs))
    except Exception:
        return None


def local_ipv4_addresses() -> tuple[str, ...]:
    """``local_ipv4_interfaces`` sonucunun yalnız adresleri."""
    return tuple(item.address for item in local_ipv4_interfaces())
