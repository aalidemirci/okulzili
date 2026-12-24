from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import shutil
import threading
import time as time_module
from typing import Callable, Iterable, Protocol

from .audio import PlaybackManager, PlaybackResult
from .calendar_engine import CalendarEngine
from .domain import BellEvent, EventType, SchoolConfig


# Duvar saatiyle monotonik sayaç arasındaki bu eşiği aşan pozitif kayma,
# saat sıçraması değil uyku/bekleme dönüşü sayılır (bkz. tick içindeki ayrım).
SUSPEND_DRIFT_THRESHOLD_SECONDS = 30.0

# Olay kimliği formülü (domain.BellEvent.create) değiştiğinde artırılır. Eski
# sürümle yazılmış durum dosyası, ilk turda günün geçmiş olaylarını sessizce
# tamamlandı sayarak eşitlenir; böylece yükseltme sonrası ne çift zil ne de
# sahte "kaçırıldı" yağmuru olur.
STATE_IDENTITY_VERSION = 2

# Tamamlanan olay kayıtları bu süreden sonra düşer. Yeniden başlatma
# tekilleştirmesi yalnız dün/bugüne baktığı için fazlası gerekmez; eski
# sözlüksel kırpma (rastgele kayıt düşürme) bununla değiştirildi (D3).
COMPLETED_RETENTION_DAYS = 7

# Tamamlandı kaydı şimdiki saatten bu kadar ilerideyse, saat yanlışlıkla ileri
# alınmışken yazılmıştır; saat düzelince silinir ve o zil günü gelince çalar.
# Pay, birkaç saniyelik ağ saati düzeltmesinde aynı zilin iki kez çalmasını önler.
FUTURE_COMPLETION_TOLERANCE_SECONDS = 300

# Ardışık meşgul aralıkları arasında bu kadar kısa boşluk tek pencere sayılır.
BUSY_WINDOW_MERGE_SECONDS = 5.0

# Meşgul penceresinin üst sınırı (U6). Yayın sürerken vadesi gelen zil en çok
# bu kadar bekletilir; planlanan saati bundan eskiyse "yayın sürdüğü için
# çalınmadı" diye kaydedilir, geç çalınmaz. 10 dakika: paketteki en uzun kayıt
# (10 Kasım siren + İstiklâl Marşı, ~182 sn) üç kez arka arkaya sığar; öte
# yandan bir teneffüs kadar gecikmiş zil artık yanlış bloğun zilidir.
BUSY_WINDOW_MAX_SECONDS = 600

# Erteleme sınırları (U10): bir olay en çok bu kadar kez ve toplamda en çok bu
# kadar dakika ertelenebilir; hiçbir olay kendi gününün dışına ertelenemez.
DEFER_MAX_COUNT = 3
DEFER_MAX_TOTAL_MINUTES = 30


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now()

    def monotonic(self) -> float:
        # Linux'ta time.monotonic() (CLOCK_MONOTONIC) askıda geçen süreyi
        # saymaz; uyanma "saat sıçraması" sanılır. CLOCK_BOOTTIME askıyı sayar.
        if hasattr(time_module, "CLOCK_BOOTTIME"):
            try:
                return time_module.clock_gettime(time_module.CLOCK_BOOTTIME)
            except OSError:
                pass
        return time_module.monotonic()


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current
        self.monotonic_seconds = 0.0

    def now(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current += delta
        self.monotonic_seconds += max(0.0, delta.total_seconds())

    def set(self, value: datetime) -> None:
        self.current = value

    def monotonic(self) -> float:
        return self.monotonic_seconds


class RunState:
    """Kalıcı çalışma durumu: tamamlanan olaylar, ertelemeler, sessize alma.

    Dayanıklılık kuralları (D3):

    * Yazma hatası (disk dolu, antivirüs kilidi) istisna FIRLATMAZ; bellek
      içi durum sürer, hata ``take_unreported_save_error`` ile bir kez
      raporlanır ve sonraki her yazımda yeniden denenir.
    * Okunamayan dosya silinmez, ``.bozuk-<tarih>`` kopyasıyla kenara alınır
      ve ``needs_resync`` işaretlenir.
    * ``completed`` zaman damgalıdır; yedi günden eski kayıtlar düşer.
    * Dosya yazımı (fsync) durum kilidi DIŞINDA yapılır (U14): anlık görüntü
      kilit altında alınır, sıra numarasıyla ayrı bir yazım kilidinde diske
      geçer. Yavaş disk, o sırada durumu okuyan zamanlayıcı turunu ya da
      arayüzü bekletmez; eski anlık görüntü yenisinin üzerine yazamaz.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.RLock()
        # Yazım sırası: _io_lock alınırken _lock TUTULMAZ (kilit sırası hep
        # _io_lock -> _lock).
        self._io_lock = threading.Lock()
        self._save_sequence = 0
        self._attempted_sequence = 0
        self.completed: dict[str, datetime] = {}
        self.deferred: dict[str, datetime] = {}
        # Olay başına kaç kez ertelendiği (U10); yeniden başlatmada korunur.
        self.defer_counts: dict[str, int] = {}
        self.muted_until: datetime | None = None
        self.needs_resync = False
        self.recovery_note: str | None = None
        self.recovery_level = "bilgi"
        self.save_error: str | None = None
        self._save_error_reported = False
        # Yedi günlük budama zamanlayıcının saatine göre yapılır; BellScheduler
        # kendi saatini buraya bağlar. Duvar saati kullanılsaydı sahte saatli
        # testlerde (ve saat sıçramasında) yeni tamamlanan kayıtlar budanırdı.
        self.now: Callable[[], datetime] = datetime.now
        if path is None:
            return
        if path.exists():
            self._load(path)
        else:
            # İlk çalıştırma: uygulama kurulmadan önceki ziller "kaçırılan"
            # değil, hiç var olmamış olaylardır; ilk turda sessizce eşitlenir.
            self.needs_resync = True
            self.recovery_note = (
                "Çalışma durumu ilk kez oluşturuldu; günün geçmiş olayları "
                "yeniden çalınmadan tamamlandı sayıldı."
            )

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("kök nesne değil")
            loaded_at = datetime.now()
            completed_raw = raw.get("completed", {})
            if isinstance(completed_raw, list):
                # Eski biçim (zaman damgasız liste): yükleme anıyla damgalanır.
                self.completed = {str(item): loaded_at for item in completed_raw}
            else:
                self.completed = {
                    str(event_id): datetime.fromisoformat(str(value))
                    for event_id, value in dict(completed_raw).items()
                }
            self.deferred = {
                str(event_id): datetime.fromisoformat(str(value))
                for event_id, value in dict(raw.get("deferred", {})).items()
            }
            # Eski sürüm dosyasında sayaç yoktur: ertelenmiş her olay bir kez
            # ertelenmiş sayılır.
            counts_raw = dict(raw.get("defer_counts", {}))
            self.defer_counts = {
                event_id: max(1, int(counts_raw.get(event_id, 1)))
                for event_id in self.deferred
            }
            if raw.get("muted_until"):
                self.muted_until = datetime.fromisoformat(str(raw["muted_until"]))
            version = int(raw.get("identity_version", 1))
            if version != STATE_IDENTITY_VERSION:
                self.needs_resync = True
                self.recovery_level = "uyarı"
                self.recovery_note = (
                    "Çalışma durumu dosyası eski sürümden kaldı; günün geçmiş "
                    "olayları yeniden çalınmadan tamamlandı sayıldı."
                )
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.completed = {}
            self.deferred = {}
            self.defer_counts = {}
            self.muted_until = None
            self.needs_resync = True
            self.recovery_level = "uyarı"
            quarantined = self._quarantine(path)
            saved_as = f" Eski dosya '{quarantined}' adıyla saklandı." if quarantined else ""
            self.recovery_note = (
                f"Çalışma durumu dosyası okunamadı ({exc}); günün geçmiş olayları "
                f"yeniden çalınmadan tamamlandı sayıldı.{saved_as}"
            )

    @staticmethod
    def _quarantine(source: Path) -> str | None:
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

    def contains(self, event_id: str) -> bool:
        with self._lock:
            return event_id in self.completed

    def mark(self, event_id: str, scheduled_at: datetime | None = None) -> None:
        with self._lock:
            self.completed[event_id] = scheduled_at or self.now()
            self.deferred.pop(event_id, None)
            self.defer_counts.pop(event_id, None)
            pending = self._snapshot()
        self._write(pending)

    def mark_many(self, events: Iterable[BellEvent]) -> int:
        """Birden çok olayı tek yazımla tamamlandı sayar; sayısını döndürür."""
        with self._lock:
            count = 0
            for event in events:
                self.completed[event.event_id] = event.scheduled_at
                self.deferred.pop(event.event_id, None)
                self.defer_counts.pop(event.event_id, None)
                count += 1
            pending = self._snapshot()
        self._write(pending)
        return count

    def forget_future(self, now: datetime, tolerance_seconds: float) -> int:
        """Saati henüz gelmemiş olayların "tamamlandı" kaydını siler; sayısını döndürür."""
        limit = now + timedelta(seconds=tolerance_seconds)
        with self._lock:
            future = [event_id for event_id, value in self.completed.items() if value > limit]
            if not future:
                return 0
            for event_id in future:
                del self.completed[event_id]
            pending = self._snapshot()
        self._write(pending)
        return len(future)

    def finish_resync(self) -> None:
        with self._lock:
            self.needs_resync = False
            pending = self._snapshot()
        self._write(pending)

    def defer(self, event_id: str, scheduled_at: datetime) -> None:
        with self._lock:
            self.deferred[event_id] = scheduled_at
            self.defer_counts[event_id] = self.defer_counts.get(event_id, 0) + 1
            pending = self._snapshot()
        self._write(pending)

    def defer_count(self, event_id: str) -> int:
        """Olayın bugüne dek kaç kez ertelendiği."""
        with self._lock:
            return self.defer_counts.get(event_id, 0)

    def effective_time(self, event: BellEvent) -> datetime:
        with self._lock:
            return self.deferred.get(event.event_id, event.scheduled_at)

    def set_muted_until(self, value: datetime | None) -> None:
        with self._lock:
            self.muted_until = value
            pending = self._snapshot()
        self._write(pending)

    def is_muted(self, now: datetime) -> bool:
        with self._lock:
            return self.muted_until is not None and now <= self.muted_until

    def take_unreported_save_error(self) -> str | None:
        """Henüz bildirilmemiş yazma hatasını bir kez döndürür."""
        with self._lock:
            if self.save_error is not None and not self._save_error_reported:
                self._save_error_reported = True
                return self.save_error
            return None

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(days=COMPLETED_RETENTION_DAYS)
        self.completed = {
            event_id: value for event_id, value in self.completed.items() if value >= cutoff
        }
        self.deferred = {
            event_id: value for event_id, value in self.deferred.items() if value >= cutoff
        }
        self.defer_counts = {
            event_id: value
            for event_id, value in self.defer_counts.items()
            if event_id in self.deferred
        }

    def _snapshot(self) -> tuple[int, str] | None:
        """Kilit altında çağrılır: yazılacak içeriği ve sıra numarasını üretir."""
        if not self.path:
            return None
        self._prune(self.now())
        payload = json.dumps(
            {
                "identity_version": STATE_IDENTITY_VERSION,
                "completed": {
                    event_id: value.isoformat()
                    for event_id, value in sorted(self.completed.items())
                },
                "deferred": {
                    event_id: value.isoformat()
                    for event_id, value in sorted(self.deferred.items())
                },
                "defer_counts": dict(sorted(self.defer_counts.items())),
                "muted_until": self.muted_until.isoformat() if self.muted_until else None,
            },
            indent=2,
        )
        self._save_sequence += 1
        return self._save_sequence, payload

    def _save(self) -> None:
        """Geriye uyumluluk: anlık görüntüyü alıp yazar."""
        with self._lock:
            pending = self._snapshot()
        self._write(pending)

    def _write(self, pending: tuple[int, str] | None) -> None:
        """Anlık görüntüyü diske geçirir; durum kilidi TUTULMADAN çağrılır."""
        if pending is None or self.path is None:
            return
        sequence, payload = pending
        with self._io_lock:
            if sequence < self._attempted_sequence:
                # Daha yeni bir anlık görüntü zaten yazıldı (ya da denendi);
                # eskisi onun üzerine yazılmaz.
                return
            self._attempted_sequence = sequence
            temporary = self.path.with_suffix(".tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            except OSError as exc:
                # Yazma hatası zil motorunu durdurmaz: bellek içi durum geçerli
                # kalır, hata bir kez raporlanır, sonraki yazımda yeniden denenir.
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                with self._lock:
                    self.save_error = str(exc)
                return
            with self._lock:
                if self.save_error is not None:
                    self.save_error = None
                    self._save_error_reported = False


class DeferralRefused(ValueError):
    """Erteleme sınırı aşıldığı için reddedildi; ileti kullanıcıya gösterilir."""


@dataclass(frozen=True, slots=True)
class DeferralAllowance:
    """Sıradaki olayın kalan erteleme hakkı (U10)."""

    event: BellEvent
    used_count: int
    used_minutes: int
    remaining_count: int
    remaining_minutes: int

    @property
    def can_defer(self) -> bool:
        return self.remaining_count > 0 and self.remaining_minutes > 0


@dataclass(frozen=True, slots=True)
class SchedulerNotice:
    level: str
    message: str
    event: BellEvent | None = None
    result: PlaybackResult | None = None


class BellScheduler:
    def __init__(
        self,
        config: SchoolConfig,
        engine: CalendarEngine,
        playback: PlaybackManager,
        base_dir: Path,
        state: RunState,
        clock: Clock | None = None,
        notify: Callable[[SchedulerNotice], None] | None = None,
        before_play: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.engine = engine
        self.playback = playback
        self.base_dir = base_dir
        self.state = state
        self.clock = clock or SystemClock()
        self.state.now = self.clock.now
        self.notify = notify or (lambda notice: None)
        self.before_play = before_play or (lambda: None)
        self._last_now: datetime | None = None
        self._last_monotonic: float | None = None
        self._lock = threading.RLock()
        self._tick_lock = threading.Lock()
        # Erteleme/sessize alma/duraklatma komutlarını birbirine göre sıraya
        # koyar. Durum dosyası yazımı bu kilit altında, ama ``_lock`` DIŞINDA
        # yapılır; yavaş disk tur başlangıcını ve pano sorgularını bekletmez.
        self._command_lock = threading.Lock()
        self._paused = False
        self._busy_notified: set[str] = set()
        # Meşgul penceresi (D4): oynatma kilidinin ALINDIĞI an (U5; yönetici
        # bildirmiyorsa dolu görüldüğü ilk an) ve bilinen son meşgul aralık. Aralık içinde vadesi gelen olayın gecikmesi
        # aralığın bitişinden ölçülür; uzun tören/AFAD kaydı ya da elle yayın
        # sırasında vadesi gelen zil toleransı aşıp kaçırılmaz.
        self._busy_since: datetime | None = None
        self._busy_window: tuple[datetime, datetime] | None = None
        # Pencereye zamanlayıcının kendi çalması DIŞINDA bir yayın (elle yayın,
        # anons, araya giren başka çalma) karıştı mı? "Bekleyen ziller topluca
        # çalmaz" kuralı (U6) yalnız böyle pencerelere uygulanır.
        self._busy_window_external = False
        self._recovery_reported = False

    def update_config(self, config: SchoolConfig, engine: CalendarEngine) -> None:
        """Çalışan zamanlayıcının yapılandırmasını atomik olarak değiştirir."""
        with self._lock:
            self.config = config
            self.engine = engine

    def events_for(self, day: date) -> tuple[BellEvent, ...]:
        return self.engine.resolve(day).events

    def effective_time(self, event: BellEvent) -> datetime:
        """Olayın etkin saati: ertelendiyse yeni saati, değilse planlanan saati (salt okunur)."""
        return self.state.effective_time(event)

    def _next_pair(self, now: datetime | None = None) -> tuple[BellEvent, BellEvent] | None:
        """Sıradaki olayın (özgün, ertelenmiş saatli) çifti."""
        with self._lock:
            current = now or self.clock.now()
            candidates: list[tuple[BellEvent, BellEvent]] = []
            for offset in range(-1, 8):
                day = current.date() + timedelta(days=offset)
                for event in self.events_for(day):
                    effective = replace(event, scheduled_at=self.state.effective_time(event))
                    if effective.scheduled_at > current and not self.state.contains(event.event_id):
                        candidates.append((event, effective))
            return min(
                candidates,
                key=lambda pair: (pair[1].scheduled_at, pair[1].sequence),
                default=None,
            )

    def next_event(self, now: datetime | None = None) -> BellEvent | None:
        pair = self._next_pair(now)
        return pair[1] if pair is not None else None

    def _allowance(self, original: BellEvent, effective: BellEvent) -> DeferralAllowance:
        used_count = self.state.defer_count(original.event_id)
        used_minutes = max(
            0, int((effective.scheduled_at - original.scheduled_at).total_seconds() // 60)
        )
        end_of_day = datetime.combine(original.scheduled_at.date(), time.max)
        until_midnight = max(0, int((end_of_day - effective.scheduled_at).total_seconds() // 60))
        remaining_count = max(0, DEFER_MAX_COUNT - used_count)
        remaining_minutes = max(0, min(DEFER_MAX_TOTAL_MINUTES - used_minutes, until_midnight))
        if remaining_count == 0:
            remaining_minutes = 0
        return DeferralAllowance(effective, used_count, used_minutes, remaining_count, remaining_minutes)

    def deferral_allowance(self, now: datetime | None = None) -> DeferralAllowance | None:
        """Sıradaki olayın kalan erteleme hakkı; yaklaşan olay yoksa ``None``."""
        with self._lock:
            pair = self._next_pair(now)
            return self._allowance(*pair) if pair is not None else None

    def defer_next(self, minutes: int = 5) -> BellEvent | None:
        """Sıradaki olayı erteler; yaklaşan olay yoksa ``None`` döner.

        Sınır aşılırsa (olay başına ``DEFER_MAX_COUNT`` kez, toplam
        ``DEFER_MAX_TOTAL_MINUTES`` dakika, olayın kendi günü) Türkçe
        gerekçeli ``DeferralRefused`` (bir ``ValueError``) fırlatır.
        """
        with self._command_lock:
            with self._lock:
                if not 1 <= minutes <= 120:
                    raise ValueError("Erteleme süresi 1–120 dakika olmalıdır.")
                pair = self._next_pair()
                if pair is None:
                    return None
                original, event = pair
                allowance = self._allowance(original, event)
                if allowance.remaining_count <= 0:
                    raise DeferralRefused(
                        f"“{event.label}” zaten {allowance.used_count} kez ertelendi; bir zil en çok "
                        f"{DEFER_MAX_COUNT} kez ertelenebilir."
                    )
                deferred_time = event.scheduled_at + timedelta(minutes=minutes)
                if deferred_time.date() != original.scheduled_at.date():
                    raise DeferralRefused(
                        f"“{event.label}” kendi gününün dışına ertelenemez."
                    )
                if allowance.used_minutes + minutes > DEFER_MAX_TOTAL_MINUTES:
                    raise DeferralRefused(
                        f"“{event.label}” toplamda en çok {DEFER_MAX_TOTAL_MINUTES} dakika "
                        f"ertelenebilir; kalan erteleme hakkı "
                        f"{max(0, DEFER_MAX_TOTAL_MINUTES - allowance.used_minutes)} dakika."
                    )
            # Yazım (fsync) zamanlayıcı kilidi dışında.
            self.state.defer(event.event_id, deferred_time)
            return replace(event, scheduled_at=deferred_time)

    def mute_until(self, value: datetime | None) -> None:
        with self._command_lock:
            self.state.set_muted_until(value)

    def is_muted(self, now: datetime | None = None) -> bool:
        return self.state.is_muted(now or self.clock.now())

    def set_muted_today(self, muted: bool, now: datetime | None = None) -> bool:
        """Hedef durumlu sessize alma (U10): aynı istek yinelenince durum değişmez.

        ``True``: gün sonuna kadar sessiz; ``False``: sessize alma kalkar.
        Durum gerçekten değiştiyse True, zaten istenen durumdaysa False döner.
        """
        with self._command_lock:
            current = now or self.clock.now()
            if self.state.is_muted(current) == bool(muted):
                return False
            self.state.set_muted_until(
                datetime.combine(current.date(), time.max) if muted else None
            )
            return True

    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> bool:
        """Hedef durumlu duraklatma (U10); durum değiştiyse True döner.

        Duraklatma kalıcı değildir (uygulama yeniden başlayınca ziller
        etkindir); ``tick()`` ``paused`` verilmeden çağrılırsa bu durumu kullanır.
        """
        with self._command_lock:
            changed = self._paused != bool(paused)
            self._paused = bool(paused)
            return changed

    # --- meşgul penceresi -------------------------------------------------

    def _playback_busy_started(self, now: datetime) -> datetime:
        """Çalma kilidinin alındığı an, zamanlayıcının kendi saatinde (U5).

        Yönetici "kaç saniyedir meşgul" bilgisini kendi tekdüze saatiyle verir;
        burada duvar saatine çevrilir. Bilgi yoksa (eski/sahte yönetici ya da
        kilit ``play()`` dışında tutuluyorsa) eski davranış: görüldüğü an.
        """
        getter = getattr(self.playback, "busy_seconds", None)
        if not callable(getter):
            return now
        try:
            age = getter()
        except Exception:
            return now
        if age is None:
            return now
        return now - timedelta(seconds=max(0.0, float(age)))

    def _observe_playback_lock(self, now: datetime) -> None:
        if self.playback.busy:
            started = self._playback_busy_started(now)
            if self._busy_since is None or started < self._busy_since:
                self._busy_since = started
        elif self._busy_since is not None:
            # Tur kilidi başkasının elinde gördü: zamanlayıcının kendi çalması
            # tur içinde eşzamanlı bittiği için burada görülen her yayın dıştır.
            self._note_busy_window(self._busy_since, now, external=True)
            self._busy_since = None

    def _note_busy_window(
        self, started: datetime, finished: datetime, *, external: bool = True
    ) -> None:
        """Kapanan meşgul aralığını kaydeder; öncekine bitişikse birleştirir.

        ``external=False`` zamanlayıcının kendi planlı çalmasıdır. Birleşen
        pencere, parçalarından biri dış yayınsa dış yayın penceresi sayılır.
        """
        if finished < started:
            finished = started
        window = self._busy_window
        if (
            window is not None
            and (started - window[1]).total_seconds() <= BUSY_WINDOW_MERGE_SECONDS
        ):
            self._busy_window = (min(window[0], started), max(window[1], finished))
            self._busy_window_external = self._busy_window_external or external
        else:
            self._busy_window = (started, finished)
            self._busy_window_external = external

    def _lateness_reference(self, scheduled_at: datetime, now: datetime) -> datetime:
        # Açık pencere: kilit hâlâ doluyken vadesi gelen olay "bekletilen"
        # olaydır, gecikmesi işlemez; yayın bitince kapanan pencereden ölçülür.
        if self._busy_since is not None and self._busy_since <= scheduled_at <= now:
            return now
        window = self._busy_window
        if window is not None and window[0] <= scheduled_at <= window[1]:
            return window[1]
        return scheduled_at

    def _superseded_by_window(
        self, due: list[BellEvent], now: datetime, config: SchoolConfig
    ) -> dict[str, BellEvent]:
        """Pencere kapanınca çalmayacak bekleyen olaylar: kimlik -> yerine çalan olay.

        Kural (U6): meşgul penceresinde bekleyen birden çok olay varsa yalnız
        EN SON vadesi gelen çalar; aynı saatteki olaylar (tören dizisi) birlikte
        sayılır. Bekleyenler arasında tören (``EventType.CEREMONY``) varsa en
        son tören öne geçer: okul törene dizilmiş beklerken İstiklâl Marşı'nın
        atlanıp yerine sıradan zilin çalması, zilin atlanmasından daha kötüdür.

        Kural yalnız DIŞ yayın (elle yayın, anons zinciri) içeren pencerelere
        uygulanır. Zamanlayıcının kendi çaldığı uzun planlı sesin (tören marşı,
        10 Kasım kaydı) ardından bekleyen ziller eskisi gibi sırayla çalar.
        """
        if self.playback.busy:
            return {}
        if self._busy_since is None and not self._busy_window_external:
            return {}
        held: list[BellEvent] = []
        for event in due:
            if self.state.contains(event.event_id):
                continue
            reference = self._lateness_reference(event.scheduled_at, now)
            if reference == event.scheduled_at:
                continue
            if (now - event.scheduled_at).total_seconds() > BUSY_WINDOW_MAX_SECONDS:
                continue
            grace_seconds = config.grace_seconds_by_type.get(
                event.event_type.value, config.grace_seconds
            )
            if (now - reference).total_seconds() > grace_seconds:
                continue
            held.append(event)
        if len(held) < 2:
            return {}
        ceremonies = [event for event in held if event.event_type is EventType.CEREMONY]
        winner = max(ceremonies or held, key=lambda item: (item.scheduled_at, -item.sequence))
        return {
            event.event_id: winner
            for event in held
            if event.scheduled_at != winner.scheduled_at
        }

    # --- ana döngü --------------------------------------------------------

    def tick(self, *, paused: bool | None = None) -> list[SchedulerNotice]:
        with self._tick_lock:
            with self._lock:
                config = self.config
                engine = self.engine
            if paused is None:
                paused = self._paused
            now = self.clock.now()
            monotonic_now = self.clock.monotonic()
            notices: list[SchedulerNotice] = []
            # İlk tur (kayıtlı durum saat ileriyken yazılmış olabilir) ya da saat geri alındı.
            clock_went_back = self._last_now is None
            if self._last_now is not None and self._last_monotonic is not None:
                wall_elapsed = (now - self._last_now).total_seconds()
                monotonic_elapsed = max(0.0, monotonic_now - self._last_monotonic)
                clock_drift = wall_elapsed - monotonic_elapsed
                clock_went_back = clock_drift < -2
                if clock_drift > SUSPEND_DRIFT_THRESHOLD_SECONDS:
                    # Monotonik sayacın askıyı saymadığı platformlarda uyanma
                    # büyük pozitif kayma olarak görünür; sonuçları ileri saat
                    # düzeltmesiyle aynıdır (kaçırılanlar denetlenir), bu
                    # yüzden kritik değil uyarıdır.
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            "Uyku, bekleme veya saatin ileri alınması algılandı "
                            f"(+{clock_drift:.0f} sn); kaçırılan ziller denetleniyor.",
                        )
                    )
                elif abs(clock_drift) > 2:
                    notices.append(
                        SchedulerNotice(
                            "kritik",
                            "Sistem saatinde olağan dışı sıçrama algılandı: "
                            f"{clock_drift:+.1f} saniye.",
                        )
                    )
                elif monotonic_elapsed > 300:
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            "Uyku veya uzun çalışma arası algılandı; kaçırılan ziller denetleniyor.",
                        )
                    )
            self._last_now = now
            self._last_monotonic = monotonic_now
            if clock_went_back and not self.state.needs_resync:
                tolerance = max(
                    FUTURE_COMPLETION_TOLERANCE_SECONDS,
                    config.grace_seconds,
                    *config.grace_seconds_by_type.values(),
                )
                revived = self.state.forget_future(now, tolerance)
                if revived:
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            f"Saat geri alındığı için, saati henüz gelmemiş {revived} zil yeniden çalınacaklar arasına alındı.",
                        )
                    )
            self._observe_playback_lock(now)

            if self.state.recovery_note and not self._recovery_reported:
                self._recovery_reported = True
                notices.append(SchedulerNotice(self.state.recovery_level, self.state.recovery_note))

            days = {now.date() - timedelta(days=1), now.date()}
            due = sorted(
                (
                    replace(event, scheduled_at=self.state.effective_time(event))
                    for day in days
                    for event in engine.resolve(day).events
                    if self.state.effective_time(event) <= now
                    and not self.state.contains(event.event_id)
                ),
                key=lambda item: (item.scheduled_at, item.sequence),
            )
            if self.state.needs_resync:
                # Eski/okunamayan/yeni durum dosyası: geçmiş olaylar tek
                # yazımla tamamlandı sayılır, tek bilgi kaydı düşülür.
                count = self.state.mark_many(due)
                self.state.finish_resync()
                if count:
                    notices.append(
                        SchedulerNotice(
                            "bilgi",
                            f"Çalışma durumu eşitlendi; {count} geçmiş olay yeniden çalınmadan "
                            "tamamlandı sayıldı.",
                        )
                    )
                due = []
            muted = self.state.is_muted(now)
            superseded = (
                {} if paused or muted else self._superseded_by_window(due, now, config)
            )
            for event in due:
                if self.state.contains(event.event_id):
                    # Aynı tur içinde özdeş kimlikli ikinci olay (aynı saat/tür/
                    # ses/oturum/sıra) ikinci kez çalmaz.
                    continue
                reference = self._lateness_reference(event.scheduled_at, now)
                late_by = (now - reference).total_seconds()
                if paused:
                    # Duraklatma sessize almayla aynı sözleşmededir: vadesi gelen
                    # olay gerekçesiyle tamamlandı sayılır; sürdürünce eski
                    # ziller topluca çalmaz, sahte uyku uyarısı üretilmez (6.5).
                    self.state.mark(event.event_id, event.scheduled_at)
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            f"Ziller duraklatıldığı için çalınmadı: {event.label}",
                            event,
                        )
                    )
                    continue
                if muted:
                    self.state.mark(event.event_id, event.scheduled_at)
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            f"Sessize alma nedeniyle zil çalınmadı: {event.label}",
                            event,
                        )
                    )
                    continue
                waited_seconds = (now - event.scheduled_at).total_seconds()
                if reference != event.scheduled_at and waited_seconds > BUSY_WINDOW_MAX_SECONDS:
                    # Meşgul penceresinin üst sınırı (U6): ardışık yayınlar zili
                    # süresiz bekletemez; çok eskiyen zil geç çalınmaz.
                    self.state.mark(event.event_id, event.scheduled_at)
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            "Yayın sürdüğü için çalınmadı "
                            f"({int(waited_seconds // 60)} dk bekledi): {event.label}",
                            event,
                        )
                    )
                    continue
                grace_seconds = config.grace_seconds_by_type.get(
                    event.event_type.value,
                    config.grace_seconds,
                )
                if late_by > grace_seconds:
                    self.state.mark(event.event_id, event.scheduled_at)
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            f"Kaçırılan zil topluca çalınmadı ({int(late_by)} sn gecikme): {event.label}",
                            event,
                        )
                    )
                    continue
                winner = superseded.get(event.event_id)
                if winner is not None:
                    # Pencere kapandı: bekleyen ziller topluca çalmaz (U6).
                    self.state.mark(event.event_id, event.scheduled_at)
                    notices.append(
                        SchedulerNotice(
                            "uyarı",
                            "Yayın sürdüğü için çalınmadı; bekleyen ziller topluca "
                            f"çalınmaz, yalnız “{winner.label}” çalınır: {event.label}",
                            event,
                        )
                    )
                    continue
                path_text = config.sounds.get(event.sound_id, "")
                path = self.base_dir / path_text
                # Teneffüs müziği gibi düşük öncelikli yayınlar, zil ses cihazı
                # açılmadan hemen önce kesilir.
                self.before_play()
                started = self.clock.now()
                result = self.playback.play(
                    path,
                    config.device_for(event.event_type),
                    config.bell_volume,
                    label=event.label,
                    source="zamanli",
                )
                if result.busy:
                    # Kilit doluyken olay tamamlanmış sayılmaz; tolerans süresi
                    # dolana kadar sonraki turlarda yeniden denenir. Bildirime
                    # result KONMAZ: kaçırılan/sessize alınan uyarılarla aynı
                    # sözleşme — aksi halde pilot günlüğü bu turu başarısız bir
                    # çalma sayıp aynı zili çift kayıt olarak raporlar.
                    # Tur kilidi boş görmüş, ama play() anında başka bir yayın
                    # araya girmiş olabilir (D3 yarışı). Olay bu noktada vadesi
                    # gelmiş ve tolerans içindeydi; penceresi en geç kendi
                    # saatinde başlamış sayılır ki yayın bitince "kaçırıldı"
                    # diye düşmesin.
                    window_start = min(started, event.scheduled_at)
                    if self._busy_since is None or window_start < self._busy_since:
                        self._busy_since = window_start
                    if event.event_id not in self._busy_notified:
                        if len(self._busy_notified) > 512:
                            self._busy_notified.clear()
                        self._busy_notified.add(event.event_id)
                        notices.append(
                            SchedulerNotice(
                                "uyarı",
                                "Başka bir ses çaldığı için zil bekletildi; "
                                f"tolerans içinde yeniden denenecek: {event.label}",
                                event,
                            )
                        )
                    continue
                self._note_busy_window(started, self.clock.now(), external=False)
                self.state.mark(event.event_id, event.scheduled_at)
                level = "bilgi" if result.success and not result.used_fallback else "kritik"
                notice = SchedulerNotice(level, result.message, event, result)
                notices.append(notice)
            save_error = self.state.take_unreported_save_error()
            if save_error:
                notices.append(
                    SchedulerNotice(
                        "kritik",
                        "Çalışma durumu dosyası yazılamadı; ziller çalmaya devam ediyor ancak "
                        "uygulama yeniden başlatılırsa bugünkü ziller tekrar çalabilir. "
                        f"Disk alanını ve klasör iznini denetleyin. Ayrıntı: {save_error}",
                    )
                )
            for notice in notices:
                self.notify(notice)
            return notices
