from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any

from .defaults import default_config, with_default_sounds
from .domain import CURRENT_SCHEMA_VERSION, SchoolConfig


class ConfigError(RuntimeError):
    pass


_LESSON_FLOW_TYPE_VALUES = {"hazirlik", "ders_baslangici", "blok_ici_gecis", "ders_bitisi"}


def _split_extra_events_v7(raw: dict[str, Any]) -> dict[str, Any]:
    """v6 → v7: elle eklenen olayları haftalık listeden extra_events'e ayırır.

    Göç zinciri değil, tek adımlık alan ayrıştırmasıdır: v6'da anons/tören/
    manuel olaylar ders akışıyla aynı listede duruyordu; v7 bunları ayrı
    tutar. Veri kaybı yoktur, olayların kendisi değişmez.
    """
    skeleton: dict[str, list[Any]] = {}
    extras: dict[str, list[Any]] = {}
    for day, events in dict(raw.get("weekly_schedule", {})).items():
        if not all(isinstance(item, dict) for item in events):
            # Elle bozulmuş v6 dosyası: açılışta çökmek yerine karantina
            # zincirine (ConfigError) düşer.
            raise ConfigError(f"{day}. gün olay listesinde nesne olmayan öğe var.")
        skeleton[day] = [
            item for item in events if item.get("event_type") in _LESSON_FLOW_TYPE_VALUES
        ]
        moved = [
            item for item in events if item.get("event_type") not in _LESSON_FLOW_TYPE_VALUES
        ]
        if moved:
            extras[day] = moved
    updated = dict(raw)
    updated["schema_version"] = CURRENT_SCHEMA_VERSION
    updated["weekly_schedule"] = skeleton
    updated["extra_events"] = extras
    return updated


def ensure_current_schema(raw: dict[str, Any]) -> dict[str, Any]:
    """Yalnızca güncel şema sürümünü kabul eder; göç zinciri yoktur.

    Tek istisna v6 → v7 alan ayrıştırmasıdır (bkz. _split_extra_events_v7).
    """
    version = int(raw.get("schema_version", 0))
    if version == 6:
        raw = _split_extra_events_v7(raw)
        version = int(raw["schema_version"])
    if version != CURRENT_SCHEMA_VERSION:
        raise ConfigError(
            f"Desteklenmeyen yapılandırma sürümü: {version} "
            f"(beklenen: {CURRENT_SCHEMA_VERSION})."
        )
    return raw


# Aynı ayar dosyasına yazan her depo örneği aynı kilidi paylaşır: kilit depo
# nesnesine değil dosya yoluna bağlıdır (arayüz, zamanlayıcı ve ileride panel
# ayrı ConfigRepository örnekleri kursa da yazımlar sıraya girer). RLock:
# load() kendi içinden save()/_write_current() çağırır.
_PATH_LOCKS: dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()

# Çökmüş bir çalıştırmadan kalan geçici dosya bu yaştan sonra süpürülür. Süre,
# aynı klasöre o anda yazmakta olan başka bir sürecin dosyasına dokunmamak
# için bilerek uzun tutulur (bir yazım milisaniyeler sürer).
_STALE_TEMP_SECONDS = 3600.0


def _lock_key(path: Path) -> str:
    """Aynı dosyayı gösteren farklı yazımları tek anahtara indirger.

    realpath; göreli yolu, simgesel bağlantıyı, Windows'ta junction'ı ve 8.3
    kısa adı (dosya henüz yokken de, var olan üst klasör üzerinden) çözer.
    Çözülemeyen yolda eski davranışa (abspath) dönülür: kilit anahtarı
    üretilemedi diye depo kurulamaz hâle gelmemelidir.
    """
    text = str(path)
    try:
        resolved = os.path.realpath(text)
    except (OSError, ValueError):
        resolved = os.path.abspath(text)
    return os.path.normcase(resolved)


def _lock_for(path: Path) -> threading.RLock:
    key = _lock_key(path)
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _discard(path: Path) -> None:
    """Geçici dosyayı siler; silinemezse sessizce bırakır.

    Windows'ta başka bir tutamaç (virüs tarayıcı, dizinleyici) açıkken silme
    PermissionError verir. Temizlik asıl hatayı gölgelememelidir; kalan dosya
    sonraki süpürmede (bkz. _sweep_stale_temporaries) kaldırılır.
    """
    try:
        path.unlink()
    except OSError:
        pass


class ConfigRepository:
    """ayarlar.json deposu.

    Okuma sırası: ana dosya → .bak yedeği → varsayılanlar. Okunamayan dosya
    silinmez; incelenebilmesi için zaman damgalı bir kopya kenara alınır ve
    `recovery_note` alanına Türkçe bir açıklama yazılır.

    Yazım ve okuma, dosya yoluna bağlı süreç içi bir kilitle sıraya girer;
    save() hangi nedenle başarısız olursa olsun yalnız ConfigError yükseltir.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.recovery_note: str | None = None
        self._lock = _lock_for(path)

    def load(self) -> SchoolConfig:
        with self._lock:
            self._sweep_stale_temporaries()
            return self._load_locked()

    def _load_locked(self) -> SchoolConfig:
        self.recovery_note = None
        if not self.path.exists():
            recovered = self._recover_missing()
            if recovered is not None:
                return recovered
            config = default_config()
            self.save(config)
            return config
        try:
            return self._read_validated(self.path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError, ConfigError) as primary_error:
            backup = self.path.with_suffix(self.path.suffix + ".bak")
            if backup.exists():
                try:
                    recovered = self._read_validated(backup)
                    self._quarantine(self.path)
                    self._write_current(recovered)
                    self.recovery_note = (
                        "Ayar dosyası okunamadı; son sağlam yedekten geri dönüldü. "
                        f"Neden: {primary_error}"
                    )
                    return recovered
                except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError, ConfigError):
                    pass
            quarantined = self._quarantine(self.path)
            self._quarantine(backup)
            config = default_config()
            # save() yerine _write_current: save() mevcut (bozuk) ana dosyayı
            # .bak üzerine kopyalayacağı için son yedeği yok ederdi. Burada
            # yalnızca ana dosya yenilenir; .bak incelenmek üzere olduğu gibi kalır.
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._write_current(config)
            except OSError:
                pass
            saved_as = f"Eski dosya '{quarantined}' adıyla saklandı. " if quarantined else ""
            self.recovery_note = (
                "Ayar dosyası ve yedeği okunamadı; varsayılan ayarlarla başlandı. "
                f"{saved_as}Neden: {primary_error}"
            )
            return config

    def _recover_missing(self) -> SchoolConfig | None:
        """Ayar dosyası silinmiş ama yedeği duruyorsa okulun programı yedekten döner."""
        backup = self.path.with_suffix(self.path.suffix + ".bak")
        if not backup.exists():
            return None
        try:
            recovered = self._read_validated(backup)
            self._write_current(recovered)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError, ConfigError):
            return None
        self.recovery_note = "Ayar dosyası bulunamadı; son sağlam yedekten geri dönüldü."
        return recovered

    @staticmethod
    def _quarantine(source: Path) -> str | None:
        """Sorunlu dosyayı silmeden, incelenebilir bir kopya olarak kenara alır.

        Oluşturulan dosyanın adını döndürür; kopya alınamazsa None.
        """
        try:
            if source.exists():
                target = source.with_name(
                    f"{source.name}.bozuk-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
                )
                shutil.copy2(source, target)
                return target.name
        except OSError:
            pass
        return None

    @staticmethod
    def _decode(path: Path) -> dict[str, Any]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ConfigError("Yapılandırmanın kökü nesne olmalıdır.")
        return raw

    def _read_validated(self, path: Path) -> SchoolConfig:
        config = with_default_sounds(SchoolConfig.from_dict(ensure_current_schema(self._decode(path))))
        errors = config.validate()
        if errors:
            raise ConfigError("; ".join(errors))
        return config

    def _new_temporary(self) -> Path:
        """Aynı klasörde, her yazım için benzersiz bir geçici dosya adı üretir.

        Aynı klasör şarttır: os.replace yalnız aynı dosya sisteminde atomiktir.
        """
        token = f"{os.getpid()}-{os.urandom(6).hex()}"
        return self.path.with_name(f"{self.path.name}.{token}.tmp")

    def _sweep_stale_temporaries(self) -> None:
        """Çökmüş çalıştırmalardan kalan eski geçici dosyaları siler.

        Yalnız bu deponun kendi desenine (`<ad>.<belirteç>.tmp` ve eski
        sürümlerin sabit `<ad>.tmp` adı) uyan ve yeterince eski dosyalara
        dokunur; .bak ve .bozuk-* kopyaları desenin dışındadır. Tümüyle
        "elinden geleni yap" işidir: hiçbir hata dışarı çıkmaz.
        """
        prefix = self.path.name + "."
        try:
            names = os.listdir(self.path.parent)
        except OSError:
            return
        now = time.time()
        for name in names:
            if not (name.startswith(prefix) and name.endswith(".tmp")):
                continue
            candidate = self.path.with_name(name)
            try:
                if now - candidate.stat().st_mtime < _STALE_TEMP_SECONDS:
                    continue
            except OSError:
                continue
            _discard(candidate)

    def _write_current(self, config: SchoolConfig) -> None:
        data = json.dumps(config.to_dict(), ensure_ascii=False, indent=2) + "\n"
        with self._lock:
            temporary = self._new_temporary()
            # "x": ad çakışırsa başkasının dosyasını ezmek yerine hata verir
            # (bu durumda dosya bizim değildir, temizliğe de girmez).
            handle = temporary.open("x", encoding="utf-8", newline="\n")
            try:
                with handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            except BaseException:
                _discard(temporary)
                raise

    def save(self, config: SchoolConfig) -> None:
        errors = config.validate()
        if errors:
            raise ConfigError("; ".join(errors))
        backup = self.path.with_suffix(self.path.suffix + ".bak")
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._sweep_stale_temporaries()
                if self.path.exists():
                    shutil.copy2(self.path, backup)
                self._write_current(config)
            except (OSError, TypeError, ValueError) as exc:
                # app.py::_apply_config yalnız ConfigError yakalar; ham
                # OSError/PermissionError arayüze sızmamalıdır.
                raise ConfigError(f"Yapılandırma kaydedilemedi: {exc}") from exc
