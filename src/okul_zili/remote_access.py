"""Yerel panelin ayarları, parolası, deneme sınırı ve oturumları (Faz 10.4).

Bu modül bilinçli olarak AĞ MODÜLÜ İÇE AKTARMAZ: dinleyen sunucu yalnız
``remote_panel`` içindedir ve yalnız panel açıkken yüklenir. Buradaki her şey
(dosya, parola özeti, sayaçlar, oturum tablosu) ağsız sınanabilir.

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
import threading
import time
from typing import Callable, Iterable
import unicodedata

from .auth import _atomic_write_text, _lock_for, _remove_stale_temporaries


FILE_NAME = "uzak-erisim.json"
SCHEMA_VERSION = 1
DEFAULT_PORT = 8765
MIN_PORT = 1024
MAX_PORT = 65535
LOOPBACK_HOST = "127.0.0.1"
# Faz 10: panel yalnız bu bilgisayarda dinler. Yerel ağa açma Faz 11'dir.
ALLOWED_BIND_HOSTS = frozenset({LOOPBACK_HOST})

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


def _parse(raw: object) -> tuple[RemoteAccessSettings, str | None]:
    """Ham JSON'u ayara çevirir. Dönüş ``(ayar, yumuşak_not)``.

    Biçimce bozuk dosya ``_InvalidFile`` yükseltir (karantina). Biçimi doğru
    ama bu sürümde kabul edilmeyen içerik (yerel olmayan bağlanma adresi,
    parolasız "açık") yumuşak nottur: parola korunur, panel kapalı yüklenir.
    """
    if not isinstance(raw, dict):
        raise _InvalidFile("kök nesne değil")
    version = _require(raw, "schema_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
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
    note: str | None = None
    if bind_host not in ALLOWED_BIND_HOSTS:
        note = (
            "Panel ayar dosyasındaki bağlanma adresi bu sürümde kabul edilmiyor "
            "(panel yalnız bu bilgisayarda çalışır). Panel kapalı; yeniden açmak için "
            "yönetim merkezinden etkinleştirin."
        )
        enabled = False
        bind_host = LOOPBACK_HOST
    elif enabled and not record.configured:
        note = "Panel ayar dosyasında parola yok; panel kapalı. Önce panel parolası belirleyin."
        enabled = False
    return RemoteAccessSettings(enabled, port, bind_host, record, changed_at), note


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
        """Panel gerçekten açılabilir mi: açık + parola tanımlı + yerel adres."""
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

    def load(self) -> None:
        """Dosyayı okur; her hata yolunda panel kapalı kalır, istisna çıkmaz."""
        with self._lock:
            self._settings = RemoteAccessSettings()
            self.recovery_note = None
            try:
                if not self.path.exists():
                    return
                if self.path.stat().st_size > MAX_FILE_BYTES:
                    raise _InvalidFile("dosya beklenenden büyük")
                text = self.path.read_bytes().decode("utf-8-sig")
                raw = json.loads(text, parse_constant=_reject_constant)
                self._settings, self.recovery_note = _parse(raw)
            except (
                OSError,
                ValueError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as exc:
                self._settings = RemoteAccessSettings()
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
        """Parolayı siler; parolasız panel olamayacağı için paneli de kapatır."""
        self._commit(
            lambda current: replace(
                current, enabled=False, password=PasswordRecord(), password_changed_at=""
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
    """Panel girişleri için bellekte tutulan deneme sınırı.

    * İstemci anahtarı başına (``throttle_key``: 127.0.0.0/8'in tamamı tek
      anahtardır): 5 hatadan sonra üstel bekleme (2, 4, 8 … en çok 300 sn);
      başarılı giriş o anahtarın sayacını sıfırlar. Aynı anahtar art arda
      8 hataya ulaşınca ``take_client_alarm`` bir kez ``True`` döner (hatalar
      sürerse her 12 hatada bir yinelenir).
    * Genel (kısa pencere): 60 sn içinde 10'dan çok hata olursa bütün girişler
      300 sn reddedilir ve ``take_global_alarm`` bir kez ``True`` döner.
    * Süren deneme (uzun pencere): adresten bağımsız ve başarılı girişle
      SIFIRLANMAYAN sayaç. Son 24 saatte 20 hatalı deneme birikince
      ``take_sustained_alarm`` ``True`` döner ve o andan sonra her hatalı
      deneme bütün girişleri 300 sn kapatır (en çok ~12 tahmin/saat); uyarı
      her 12 hatada bir yinelenir. Adres değiştiren, denemeleri seyrek gönderen
      ya da meşru kullanıcının başarılı girişlerinin arasına sıkışan deneme bu
      sınıra takılır. Sınırın altında kalan (günde 20'den az) deneme uyarı
      üretmez; izi yalnız olay günlüğündedir.
    * Aynı anda tek parola doğrulaması koşar; sıra ``verify_wait_seconds``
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
        # adres -> [hata sayısı, son hata anı]
        self._clients: dict[str, list[float]] = {}
        self._recent_failures: deque[float] = deque()
        self._locked_until: float | None = None
        self._alarm_pending = False
        self._client_alarm_pending = False
        self._trip_count = 0
        self._sustained: deque[float] = deque(maxlen=_SUSTAINED_TRACKED)
        self._sustained_over = 0
        self._sustained_alarm_pending = False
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

    def _global_wait(self, now: float) -> int:
        if self._locked_until is None:
            return 0
        if now >= self._locked_until:
            self._locked_until = None
            return 0
        return max(1, math.ceil(self._locked_until - now))

    def _refusal(self, key: str) -> ThrottleResult | None:
        with self._state_lock:
            now = self._clock()
            locked = self._global_wait(now)
            if locked:
                return ThrottleResult(False, "kilitli", locked)
            wait = self._client_wait(key, now)
            if wait:
                return ThrottleResult(False, "bekle", wait)
            return None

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
            self._recent_failures.append(now)
            while self._recent_failures and now - self._recent_failures[0] >= GLOBAL_WINDOW_SECONDS:
                self._recent_failures.popleft()
            if len(self._recent_failures) > GLOBAL_FAILURE_LIMIT:
                self._locked_until = now + GLOBAL_LOCKOUT_SECONDS
                self._recent_failures.clear()
                self._alarm_pending = True
                self._trip_count += 1
            self._sustained.append(now)
            while self._sustained and now - self._sustained[0] >= SUSTAINED_WINDOW_SECONDS:
                self._sustained.popleft()
            if len(self._sustained) >= SUSTAINED_FAILURE_LIMIT:
                if self._sustained_over % SUSTAINED_ALARM_REPEAT == 0:
                    self._sustained_alarm_pending = True
                self._sustained_over += 1
                self._sustained_trips += 1
                self._locked_until = max(self._locked_until or 0.0, now + GLOBAL_LOCKOUT_SECONDS)
            else:
                self._sustained_over = 0
            return max(self._global_wait(now), self._client_wait(key, now))

    def _record_success(self, key: str) -> None:
        with self._state_lock:
            self._clients.pop(key, None)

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
            try:
                verified = bool(check())
            except BaseException:
                self._record_failure(key)
                raise
            if verified:
                self._record_success(key)
                return ThrottleResult(True, "tamam", 0)
            return ThrottleResult(False, "hatali", self._record_failure(key))
        finally:
            self._gate.release()

    def wait_seconds(self, client: str) -> int:
        """Bu istemcinin beklemesi gereken süre (genel kilit dâhil; 0 = serbest)."""
        key = throttle_key(client)
        with self._state_lock:
            now = self._clock()
            return max(self._global_wait(now), self._client_wait(key, now))

    @property
    def global_lockout_remaining(self) -> int:
        with self._state_lock:
            return self._global_wait(self._clock())

    @property
    def global_trip_count(self) -> int:
        """Genel sınırın bu çalışmada kaç kez aşıldığı."""
        with self._state_lock:
            return self._trip_count

    @property
    def sustained_trip_count(self) -> int:
        """Uzun pencere sınırı aşılmışken kaydedilen hatalı deneme (kilit) sayısı."""
        with self._state_lock:
            return self._sustained_trips

    def take_sustained_alarm(self) -> bool:
        """Uzun pencere sınırı aşıldıysa (ya da aşım sürüyorsa) bir kez ``True`` döner."""
        with self._state_lock:
            pending = self._sustained_alarm_pending
            self._sustained_alarm_pending = False
            return pending

    def take_global_alarm(self) -> bool:
        """Genel sınır son sorgudan beri aşıldıysa bir kez ``True`` döner."""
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
        """Bütün sayaçları (uzun pencere dâhil) ve kilidi siler (yalnız yerel yönetici eylemi)."""
        with self._state_lock:
            self._clients.clear()
            self._recent_failures.clear()
            self._locked_until = None
            self._alarm_pending = False
            self._client_alarm_pending = False
            self._sustained.clear()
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

    Faz 10'da panel yalnız bu adreslerden gelen bağlantıyı kabul eder.
    """
    parsed = _client_ipv4(address)
    return parsed is not None and parsed in _LOOPBACK_NETWORK
