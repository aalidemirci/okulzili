from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from datetime import datetime
from typing import Callable


ITERATIONS = 310_000
# Dosyadan okunan yineleme sayısı bu sınırı aşıyorsa profil geçersiz sayılır;
# aksi halde elle bozulmuş bir dosya tek doğrulamayı dakikalarca sürdürebilir.
MAX_ITERATIONS = 5_000_000
# Geçerli PIN en çok 12 hanedir; bundan çok uzun girdi özetlenmeden reddedilir
# (megabaytlık girdiyle PBKDF2'yi meşgul etmeyi önler).
MAX_PIN_INPUT_LENGTH = 64
# Tanımsız profilde de gerçek doğrulamayla benzer süre harcansın diye kullanılan
# sabit tuz; gizli değildir, yalnız süre dengelemek içindir.
_DUMMY_SALT = bytes(16)
ROLES = ("yonetici", "nobetci", "goruntuleme")
ROLE_LABELS = {
    "yonetici": "Yönetici",
    "nobetci": "Nöbetçi",
    "goruntuleme": "Salt görüntüleme",
}
ROLE_PERMISSIONS = {
    "yonetici": frozenset(("goruntule", "gunluk_eylem", "yapilandir", "kapat")),
    "nobetci": frozenset(("goruntule", "gunluk_eylem")),
    "goruntuleme": frozenset(("goruntule",)),
}


def is_action_allowed(role: str, action: str) -> bool:
    return action in ROLE_PERMISSIONS.get(role, frozenset())


@dataclass(frozen=True, slots=True)
class Profile:
    role: str
    salt: str
    pin_hash: str
    iterations: int = ITERATIONS

    @property
    def configured(self) -> bool:
        return bool(self.salt and self.pin_hash)


class AuthRepository:
    def __init__(self, path: Path) -> None:
        self.path = path
        # Eşzamanlı PIN kaydı: Windows'ta aynı hedefe eşzamanlı os.replace
        # PermissionError verir; yazımlar süreç içinde sıraya alınır.
        self._lock = _lock_for(path)
        _remove_stale_temporaries(path)
        self.profiles = {role: Profile(role, "", "") for role in ROLES}
        self.recovery_note: str | None = None
        self.load()

    def load(self) -> None:
        """Profil dosyasını okur; okunamıyorsa silmez, karantinaya alıp not düşer.

        Eskiden okunamayan/eski sürümlü dosya sessizce boş profil sayılıyor ve
        ilk PIN kaydında üzerine yazılıyordu; nöbetçi/görüntüleme PIN'leri fark
        edilmeden kayboluyordu (D7). Şimdi eski dosya ``.bozuk-<tarih>`` adıyla
        korunur ve ``recovery_note`` arayüzde kritik uyarı olarak gösterilir.
        """
        self.recovery_note = None
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("kök nesne değil")
            if int(raw.get("schema_version", 0)) != 1:
                raise ValueError(f"desteklenmeyen profil dosyası sürümü: {raw.get('schema_version')}")
            loaded = {role: Profile(role, "", "") for role in ROLES}
            for role, item in dict(raw.get("profiles", {})).items():
                if role in ROLES:
                    loaded[role] = Profile(
                        role,
                        str(item.get("salt", "")),
                        str(item.get("pin_hash", "")),
                        int(item.get("iterations", ITERATIONS)),
                    )
            self.profiles = loaded
        except (OSError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            # OverflowError: JSON'daki Infinity/1e999 float('inf') okunur ve
            # int() çevirisi taşar; bu da bozuk dosyadır, açılışı düşürmemeli.
            quarantined = self._quarantine()
            saved_as = f" Eski dosya '{quarantined}' adıyla saklandı." if quarantined else ""
            self.recovery_note = (
                f"Profil (PIN) dosyası okunamadı: {exc}. Yeni yönetici PIN'i istenecek; "
                f"nöbetçi ve görüntüleme PIN'leri yeniden tanımlanmalıdır.{saved_as}"
            )

    def _quarantine(self) -> str | None:
        try:
            target = self.path.with_name(
                f"{self.path.name}.bozuk-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
            )
            shutil.copy2(self.path, target)
            return target.name
        except OSError:
            return None

    def has_admin_pin(self) -> bool:
        return self.profiles["yonetici"].configured

    def configured_roles(self) -> tuple[str, ...]:
        return tuple(role for role in ROLES if self.profiles[role].configured)

    def set_pin(self, role: str, pin: str) -> None:
        if role not in ROLES:
            raise ValueError("Bilinmeyen profil.")
        self._validate_pin(pin, minimum=6 if role == "yonetici" else 4)
        salt = os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, ITERATIONS)
        with self._lock:
            previous = self.profiles[role]
            self.profiles[role] = Profile(role, salt.hex(), digest.hex(), ITERATIONS)
            try:
                self._save()
            except BaseException:
                # Diske yazılamayan PIN bellekte kalırsa bu oturumda çalışır,
                # yeniden başlatınca çalışmaz; yönetici dışarıda kalırdı.
                self.profiles[role] = previous
                raise

    def verify(self, role: str, pin: str) -> bool:
        """PIN'i doğrular; hiçbir girdide istisna fırlatmaz, şüphede reddeder.

        Tanımsız/bilinmeyen profilde de sahte bir PBKDF2 koşulur; böylece yanıt
        süresi hangi profilin tanımlı olduğunu ele vermez (U14).
        """
        if not isinstance(pin, str) or len(pin) > MAX_PIN_INPUT_LENGTH:
            return False
        try:
            secret = pin.encode("utf-8")
        except UnicodeError:
            return False
        profile = self.profiles.get(role) if isinstance(role, str) else None
        if (
            profile is None
            or not profile.configured
            or not 1 <= profile.iterations <= MAX_ITERATIONS
        ):
            hashlib.pbkdf2_hmac("sha256", secret, _DUMMY_SALT, ITERATIONS)
            return False
        try:
            # Onaltılık olmayan (ör. ASCII dışı) tuz ya da özet burada ValueError
            # verir; eskiden ASCII dışı özet compare_digest'te TypeError'la
            # arayüze kadar çıkıyordu.
            salt = bytes.fromhex(profile.salt)
            expected = bytes.fromhex(profile.pin_hash)
            digest = hashlib.pbkdf2_hmac("sha256", secret, salt, profile.iterations)
            return hmac.compare_digest(digest, expected)
        except (ValueError, TypeError, OverflowError):
            return False

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = {
            "schema_version": 1,
            "profiles": {
                role: {
                    "salt": profile.salt,
                    "pin_hash": profile.pin_hash,
                    "iterations": profile.iterations,
                }
                for role, profile in self.profiles.items()
            },
        }
        _atomic_write_text(self.path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        try:
            # POSIX'te grup/diğer erişimini kapatır; Windows'ta veri dizini
            # zaten kullanıcı profili ACL'siyle sınırlı olduğundan etkisizdir.
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _validate_pin(pin: str, minimum: int = 4) -> None:
        if not pin.isdigit() or not minimum <= len(pin) <= 12:
            raise ValueError(f"PIN yalnızca {minimum}–12 rakamdan oluşmalıdır.")


def _atomic_write_text(path: Path, text: str) -> None:
    """Metni aynı dizinde benzersiz adlı geçici dosyaya yazıp yerine koyar.

    Sabit ``.tmp`` adı eşzamanlı iki yazımda çakışıyordu (U1/U4). Hata olursa
    geçici dosya temizlenir ve istisna çağırana iletilir.
    """
    descriptor, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=f"{path.name}.", suffix=".tmp"
    )
    try:
        try:
            handle = os.fdopen(descriptor, "w", encoding="utf-8")
        except BaseException:
            # Tanıtıcı açık kalırsa Windows'ta aşağıdaki silme de başarısız olur.
            os.close(descriptor)
            raise
        with handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


# Yazım sürerken öldürülen süreçten kalan geçici dosyalar bu yaştan sonra
# artık sayılır; süren bir yazım milisaniyeler içinde biter.
STALE_TEMPORARY_SECONDS = 60.0


def _remove_stale_temporaries(path: Path) -> None:
    """``path`` için yarım kalmış yazımlardan artan geçici dosyaları siler.

    Benzersiz adlı geçici dosya, süreç yazım ortasında sonlanırsa (elektrik
    kesintisi, zorla kapatma) kendiliğinden ezilmez; PIN dosyasının artığı tuz
    ve özet içerir. Yalnız ``<ad>.….tmp`` kalıbına uyan ve yeterince eski
    dosyalar silinir; hiçbir hata çağırana çıkmaz.
    """
    prefix = f"{path.name}."
    try:
        current = time.time()
        with os.scandir(path.parent) as entries:
            for entry in entries:
                name = entry.name
                if not (name.startswith(prefix) and name.endswith(".tmp")):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    # Saat geri alınmışsa "gelecekte" kalan artık da eskidir.
                    age = abs(current - entry.stat(follow_symlinks=False).st_mtime)
                    if age > STALE_TEMPORARY_SECONDS:
                        os.unlink(entry.path)
                except OSError:
                    continue
    except OSError:
        return


LOGIN_FREE_ATTEMPTS = 4
LOGIN_DELAY_CAP_SECONDS = 300

# Aynı sayaç dosyasını kullanan bütün LoginThrottle örnekleri tek kilidi
# paylaşır: app.py her giriş penceresi için yeni örnek kurar, kilit örneğe
# özel olsaydı örnekler birbirini dışlamazdı.
_PATH_LOCKS: dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(str(path)))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = _PATH_LOCKS[key] = threading.RLock()
        return lock


class LoginThrottle:
    """Profil bazlı kalıcı hatalı giriş sayacı; artan bekleme süresi uygular.

    PIN bir güvenlik sınırı değil caydırıcılıktır; bu katman kaba kuvvet
    denemelerini pratikte anlamsız kılacak kadar yavaşlatır. Sayaç dosyası
    yazılamazsa giriş engellenmez (zil cihazının açılabilir kalması önce gelir).

    Eşzamanlılık (U1, U4): bütün işlemler dosya yoluna bağlı ortak kilit
    altında yürür. Doğrulama için ``attempt`` kullanılmalıdır; bekleme
    denetimi, doğrulama ve sonucun kaydı tek kilitte yapıldığından eşzamanlı
    çağıranlar aynı serbest hakkı paylaşamaz. Her işlemden önce dosya yeniden
    okunur; böylece aynı dosyayı kullanan ikinci bir örnek bayat durumuyla
    başka bir rolün sayacını silemez. Yazılamayan değişiklik bellekte kalır
    ve sonraki yazımda yeniden denenir; ancak bu arada diskteki kayıt başka
    bir örnekçe değiştirilmişse disk esas alınır (bekleyen sıfırlama düşer,
    bekleyen hatalar diskteki sayacın üstüne eklenir). Kilit süreç içidir:
    ayrı süreçler arasında yalnız "yazmadan önce yeniden oku" koruması vardır.

    Saat: son hata anı şimdiki zamandan ilerideyse (saat ilerideyken hata
    yapılmış, sonra düzeltilmiş) o an şimdiye çekilir ve kalıcılaştırılır;
    böylece bekleme saat farkı kadar değil, en çok bir gecikme süresi sürer.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _lock_for(path)
        self._state: dict[str, dict[str, float]] = {}
        # Değişip de diske yazılamamış roller (hata kaydı ya da sıfırlama).
        self._unsaved: set[str] = set()
        # Son başarılı okuma/yazımda diskte görülen ham kayıtlar; yazılamamış
        # değişikliğin hangi disk durumuna göre yapıldığını bilmek içindir.
        self._disk_seen: dict[str, tuple[int, float]] = {}
        _remove_stale_temporaries(path)
        self._load()

    def _load(self) -> None:
        with self._lock:
            self._sync()

    def _read_disk(self) -> dict[str, dict[str, float]] | None:
        """Diskteki sayaçlar; dosya yok/bozuksa boş, okunamıyorsa ``None``."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        except ValueError:
            return {}
        state: dict[str, dict[str, float]] = {}
        try:
            profiles = json.loads(text).get("profiles", {})
            for role, item in dict(profiles).items():
                failures = max(0, int(item.get("failures", 0)))
                last_failure = float(item.get("last_failure", 0.0))
                if not math.isfinite(last_failure):
                    last_failure = 0.0
                state[str(role)] = {"failures": failures, "last_failure": last_failure}
        except (ValueError, TypeError, AttributeError, OverflowError):
            return {}
        return state

    @staticmethod
    def _snapshot(state: dict[str, dict[str, float]]) -> dict[str, tuple[int, float]]:
        return {
            role: (int(item["failures"]), float(item["last_failure"]))
            for role, item in state.items()
        }

    def _sync(self, current: float | None = None) -> None:
        """Belleği diskle eşitler; yazılamamış yerel değişiklikler korunur.

        Yazılamamış değişiklik, yapıldığı andaki disk kaydına bağlıdır: disk o
        zamandan beri değişmediyse yerel değişiklik geçerlidir; değiştiyse
        başka bir örnek yazmıştır ve disk esas alınır. ``current`` verilirse
        ileride kalmış hata anları şimdiye çekilir ve yazılmaya çalışılır.
        """
        disk = self._read_disk()
        if disk is not None:
            seen = self._snapshot(disk)
            for role in tuple(self._unsaved):
                mine = self._state.get(role)
                other = disk.get(role)
                base = self._disk_seen.get(role)
                if seen.get(role) == base:
                    # Disk aynı: bekleyen sıfırlama ya da hata kaydı uygulanır.
                    if mine is None:
                        disk.pop(role, None)
                    else:
                        disk[role] = mine
                    continue
                if mine is None or other is None:
                    # Bekleyen sıfırlamadan sonra başkası yeni hata yazmış ya da
                    # bekleyen hatadan sonra başkası başarıyla sıfırlamış.
                    self._unsaved.discard(role)
                    continue
                # İki taraf da hata eklemiş: yalnız yazılamamış fark eklenir.
                extra = max(0, int(mine["failures"]) - (base[0] if base else 0))
                other["failures"] = int(other["failures"]) + extra
                other["last_failure"] = max(other["last_failure"], mine["last_failure"])
            self._state = disk
            self._disk_seen = seen
        if current is None:
            return
        clamped = False
        for role, item in self._state.items():
            if item["last_failure"] > current:
                item["last_failure"] = current
                self._unsaved.add(role)
                clamped = True
        if clamped:
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(
                self.path,
                json.dumps({"profiles": self._state}, ensure_ascii=False, indent=2) + "\n",
            )
        except OSError:
            # Arayüze hata çıkmaz; durum bellekte kalır, sonraki yazımda denenir.
            return
        self._unsaved.clear()
        self._disk_seen = self._snapshot(self._state)

    def _wait_locked(self, role: str, current: float) -> int:
        item = self._state.get(role)
        if item is None or item["failures"] <= LOGIN_FREE_ATTEMPTS:
            return 0
        # Üs sınırlanır: dosyadan okunan dev bir sayaç 2**n hesabını kilitlemesin.
        exponent = min(int(item["failures"]) - LOGIN_FREE_ATTEMPTS, 16)
        delay = min(2 ** exponent, LOGIN_DELAY_CAP_SECONDS)
        # İleride kalmış hata anı _sync'te şimdiye çekilmiştir; buradaki sınır
        # yalnız ek güvencedir.
        return max(0, min(delay, math.ceil(item["last_failure"] + delay - current)))

    def wait_seconds(self, role: str, now: float | None = None) -> int:
        """Bir sonraki denemeye kadar beklenmesi gereken saniye (0 = serbest)."""
        current = time.time() if now is None else now
        with self._lock:
            self._sync(current)
            return self._wait_locked(role, current)

    def _fail_locked(self, role: str, current: float) -> None:
        item = self._state.setdefault(role, {"failures": 0, "last_failure": 0.0})
        item["failures"] += 1
        item["last_failure"] = current
        self._unsaved.add(role)
        self._save()

    def _succeed_locked(self, role: str) -> None:
        if self._state.pop(role, None) is not None or role in self._unsaved:
            self._unsaved.add(role)
            self._save()

    def register_failure(self, role: str, now: float | None = None) -> None:
        current = time.time() if now is None else now
        with self._lock:
            self._sync(current)
            self._fail_locked(role, current)

    def register_success(self, role: str) -> None:
        with self._lock:
            self._sync()
            self._succeed_locked(role)

    def attempt(
        self,
        role: str,
        check: Callable[[], bool],
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Tek atomik adımda "bekleme var mı → doğrula → sonucu kaydet".

        Dönüş ``(başarılı, bekleme_saniyesi)``:
        ``(True, 0)`` giriş doğrulandı ve sayaç sıfırlandı;
        ``(False, n > 0)`` bekleme süresi dolmadı, ``check`` hiç çağrılmadı;
        ``(False, 0)`` ``check`` çağrıldı, reddetti ve hata kaydedildi.

        ``check`` kilit altında koşar: PBKDF2 (~150 ms) süresince diğer
        denemeler sırada bekler; bu kasıtlıdır, tahminleri seri hale getirir.
        ``check`` istisna fırlatırsa deneme hatalı sayılır ve istisna iletilir.
        """
        with self._lock:
            current = time.time() if now is None else now
            self._sync(current)
            wait = self._wait_locked(role, current)
            if wait > 0:
                return False, wait
            try:
                verified = bool(check())
            except BaseException:
                self._fail_locked(role, time.time() if now is None else now)
                raise
            if verified:
                self._succeed_locked(role)
                return True, 0
            # Hata anı doğrulama bittikten sonra ölçülür; bekleme oradan başlar.
            self._fail_locked(role, time.time() if now is None else now)
            return False, 0
