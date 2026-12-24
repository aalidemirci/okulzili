"""Tk'siz hizmet katmanı: günlük zil eylemlerinin tek, yetkili giriş noktası.

Yerel pencere, sistem tepsisi ve (Faz 10) yalnız bu bilgisayardaki panel aynı
``BellService`` örneğini çağırır. Katman hiçbir pencere açmaz, Tk'ye dokunmaz
ve ağ modülü içe aktarmaz. Yetki çağıranın pencere rolünden değil, her çağrıda
verilen ``Actor`` kaydından okunur (``auth.is_action_allowed``); arayüzdeki
düğme durumu ve ``_require_permission`` yalnız ilk süzgeçtir, bağlayıcı denetim
buradadır.

Ses politikası (üçüncü denetim, U3): katalogdaki her ses kimliği üç sınıftan
birine yazılıdır. Sınıfı olmayan ya da yapılandırmada yolu bulunmayan kimlik
hiç çalınmaz (yedek bip de ötmez). Tören ve tatbikat sesleri yalnız zil
bilgisayarından ve açık onayla çalınır; başka kaynaktan onay bayrağı gelse de
reddedilir.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
import logging
from pathlib import Path
import threading
from typing import Any, Callable, Iterable, Mapping

from . import __version__
from .audio import PlaybackInfo, PlaybackManager
from .auth import is_action_allowed
from .domain import EventType, SchoolConfig
from .event_log import log_event
from .exams import EXAM_SOUND_END, EXAM_SOUND_PREPARATION, EXAM_SOUND_START
from .scheduler import BellScheduler, DeferralRefused, SchedulerNotice
from .sound_catalog import SOUND_BY_ID, SOUND_DEFINITIONS


LOCAL_ORIGIN = "yerel"

# Oynatma kaynağı etiketleri (``PlaybackManager.play(source=…)``).
SOURCE_SCHEDULED = "zamanli"
SOURCE_LOCAL = "elle"
SOURCE_PANEL = "panel"

# Sonuç kodları (makine tarafından okunur; ileti ayrıca Türkçedir).
CODE_OK = "tamam"
CODE_FORBIDDEN = "yetki_yok"
CODE_BUSY = "mesgul"
CODE_REFUSED = "reddedildi"
CODE_CONFIRM = "onay_gerekli"
CODE_UNKNOWN_SOUND = "bilinmeyen_ses"
CODE_INVALID = "gecersiz"
CODE_NOTHING_PLAYING = "calan_yok"
CODE_NO_EVENT = "olay_yok"
CODE_ERROR = "hata"
# Yayın kapısı (Faz 11, K10): panelden zil çalmanın reddedildiği dört durum.
CODE_GATE_MUTED = "kapi_sessiz"
CODE_GATE_EXAM = "kapi_sinav"
CODE_GATE_PROTECTED = "kapi_korunan_yayin"
CODE_GATE_HOURS = "kapi_saat_disi"

# Okul saati: bugünün ilk olayından bu kadar önce … son olayından bu kadar sonra.
SCHOOL_HOURS_MARGIN_MINUTES = 60

GATE_MESSAGES: dict[str, str] = {
    CODE_GATE_MUTED: (
        "“Bugün zil çalma” açık olduğu için panelden zil çalınamaz. "
        "Sessize alma zil bilgisayarından açıldıysa yalnız oradan kaldırılabilir."
    ),
    CODE_GATE_EXAM: (
        "Şu anda planlı bir sınav sürüyor; sınav bitene kadar panelden zil çalınamaz."
    ),
    CODE_GATE_PROTECTED: (
        "Şu anda tören, tatbikat ya da planlı anons yayını sürüyor; "
        "yayın bitene kadar panelden zil çalınamaz."
    ),
    CODE_GATE_HOURS: (
        "Okul saati dışında panelden zil çalınamaz (bugünün ilk zilinden "
        f"{SCHOOL_HOURS_MARGIN_MINUTES} dakika önce başlar, son zilinden "
        f"{SCHOOL_HOURS_MARGIN_MINUTES} dakika sonra biter). Zil bilgisayarının "
        "kendisinden çalınabilir."
    ),
}

# “Bugün zil çalma”yı zil bilgisayarı açtıysa panel kaldıramaz (K10): aksi hâlde
# yayın kapısının ilk engeli parolayı bilen biri için tek bir fazladan istek olurdu.
UNMUTE_REFUSED_MESSAGE = (
    "Bugünkü ziller zil bilgisayarından sessize alındı; panelden kaldırılamaz. "
    "Kaldırmak için zil bilgisayarını kullanın."
)

NOTICE_HISTORY = 5


class SoundClass(str, Enum):
    """Bir sesin elle/uzaktan çalınma sınıfı."""

    SAFE = "guvenli"
    CONFIRM = "onayli"
    DRILL = "tatbikat"


# Onaysız ve her kaynaktan çalınabilen sesler: olağan ziller ve kayıtlı anons
# öncesi dikkat sesi. Liste bilinçli olarak dardır; yeni bir katalog sesi buraya
# elle eklenmedikçe panelden sunulmaz.
SAFE_SOUNDS: frozenset[str] = frozenset(
    {"ogrenci", "ogretmen", "teneffus", "blok_gecis", "anons"}
)

# Yalnız zil bilgisayarından ve açık onayla çalınanlar: tören kayıtları, tüm
# okula sözlü duyuru yapan sınav anonsları ve teneffüs müziği parçaları.
CONFIRM_SOUNDS: frozenset[str] = frozenset(
    {
        "istiklal_sozlu",
        "istiklal_sozsuz",
        "istiklal_cb_egitimsiz",
        "istiklal_cb_orijinal",
        "saygi_1dk_istiklal",
        "saygi_ti",
        "saygi_2dk",
        "on_kasim_butun",
        "sinav_hazirlik",
        "sinav_basladi",
        "sinav_bitti",
        "muzik_bach_prelud",
        "muzik_ode_to_joy",
    }
)

# Panik riski taşıyan ikaz ve tatbikat sesleri: yalnız zil bilgisayarından,
# tatbikat onayıyla.
DRILL_SOUNDS: frozenset[str] = frozenset(
    {
        "tatbikat_deprem",
        "tatbikat_tahliye",
        "tatbikat_yangin",
        "acil_durum",
        "afad_sari_ikaz",
        "afad_kirmizi_alarm",
        "afad_kbrn_alarm",
    }
)

SOUND_POLICY: dict[str, SoundClass] = {
    **{sound_id: SoundClass.SAFE for sound_id in SAFE_SOUNDS},
    **{sound_id: SoundClass.CONFIRM for sound_id in CONFIRM_SOUNDS},
    **{sound_id: SoundClass.DRILL for sound_id in DRILL_SOUNDS},
}


def classify_sound(sound_id: object) -> SoundClass | None:
    """Ses kimliğinin sınıfı; katalogda ya da politikada yoksa ``None``."""
    if not isinstance(sound_id, str) or sound_id not in SOUND_BY_ID:
        return None
    return SOUND_POLICY.get(sound_id)


def safe_sound_ids() -> tuple[str, ...]:
    """Onaysız çalınabilen ses kimlikleri, katalog sırasıyla."""
    return tuple(
        definition.sound_id
        for definition in SOUND_DEFINITIONS
        if SOUND_POLICY.get(definition.sound_id) is SoundClass.SAFE
    )


@dataclass(frozen=True, slots=True)
class Actor:
    """Eylemi isteyen: rol, günlük etiketi ve kaynak (``"yerel"`` ya da istemci IP'si)."""

    role: str
    label: str
    origin: str

    @property
    def is_local(self) -> bool:
        return self.origin == LOCAL_ORIGIN


@dataclass(frozen=True, slots=True)
class ServiceResult:
    ok: bool
    code: str
    message: str
    detail: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "detail": dict(self.detail) if self.detail is not None else None,
        }


@dataclass(frozen=True, slots=True)
class StatusSnapshot:
    """Panelin ve yerel arayüzün okuyabileceği anlık durum; yalnız düz türler taşır."""

    school_name: str
    server_time: str
    version: str
    next_event_label: str | None
    next_event_time: str | None
    playing_label: str | None
    playing_source: str | None
    playing_since: str | None
    playing_protected: bool
    muted_today: bool
    paused: bool
    deferral_remaining_count: int | None
    deferral_remaining_minutes: int | None
    notices: tuple[Mapping[str, str], ...] = ()
    # Yayın kapısı (K10): PANELDEN (yerel olmayan kaynaktan) zil çalınabilir mi?
    # Zil bilgisayarının kendi penceresi bu alanlardan etkilenmez.
    ring_allowed: bool = True
    ring_blocked_code: str | None = None
    ring_blocked_reason: str | None = None
    # “Bugün zil çalma” açıksa PANELDEN kaldırılabilir mi? Yalnız sessize almayı
    # panelin kendisi açtıysa ``True``; zil bilgisayarı açtıysa ``False``.
    unmute_allowed: bool = True
    # Teneffüs müziği zil değildir; "çalan ses yok" yazmasın diye ayrıca bildirilir.
    music_playing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "school_name": self.school_name,
            "server_time": self.server_time,
            "version": self.version,
            "next_event": (
                {"label": self.next_event_label, "time": self.next_event_time}
                if self.next_event_time is not None
                else None
            ),
            "playing": (
                {
                    "label": self.playing_label,
                    "source": self.playing_source,
                    "since": self.playing_since,
                    "protected": self.playing_protected,
                }
                if self.playing_label is not None
                else None
            ),
            "music_playing": self.music_playing,
            "muted_today": self.muted_today,
            "paused": self.paused,
            "deferral": (
                {
                    "remaining_count": self.deferral_remaining_count,
                    "remaining_minutes": self.deferral_remaining_minutes,
                }
                if self.deferral_remaining_count is not None
                else None
            ),
            "notices": [dict(item) for item in self.notices],
            "ring": {
                "allowed": bool(self.ring_allowed),
                "code": self.ring_blocked_code,
                "reason": self.ring_blocked_reason,
            },
            "unmute_allowed": bool(self.unmute_allowed),
        }


@dataclass(frozen=True, slots=True)
class _ActivePlay:
    label: str
    sound_class: SoundClass


def _audit_token(value: object, limit: int = 64) -> str:
    """Denetim kaydına girecek kısa etiket: yalnız harf, rakam ve ``. : - _`` boşluk."""
    text = value if isinstance(value, str) else ""
    return "".join(ch for ch in text[:limit] if ch.isalnum() or ch in " .:-_")


class BellService:
    """Zil çal, durdur, sustur, duraklat, ertele ve durum; iş parçacığı güvenlidir.

    Her eylem yöntemi önce ``_authorize`` ile rolü doğrular, sonra işi ``_run``
    içinde yapar: ``_run`` beklenmeyen istisnayı ``hata`` sonucuna çevirir ve
    her çağrı için tek bir ``eylem`` denetim kaydı yazar (etiket, rol, kaynak,
    eylem, katalogdaki ses kimliği, sonuç kodu — serbest metin yok).

    Çalma, çağıranı bekletmeyen tek bir işçi iş parçacığında yapılır; aynı anda
    en çok bir elle çalma bekler ya da çalar, ikincisi ``mesgul`` döner. Çalma
    sonucu ``notify`` ile bildirim kuyruğuna gider.
    """

    def __init__(
        self,
        scheduler: BellScheduler,
        playback: PlaybackManager,
        get_config: Callable[[], SchoolConfig],
        data_dir: Path,
        logger: logging.Logger,
        stop_recess_music: Callable[[], object],
        notify: Callable[[SchedulerNotice], None],
        *,
        wake: Callable[[], None] | None = None,
        music_active: Callable[[], bool] | None = None,
    ) -> None:
        self._scheduler = scheduler
        self._playback = playback
        self._get_config = get_config
        self._data_dir = Path(data_dir)
        self._logger = logger
        self._stop_recess_music = stop_recess_music
        self._notify = notify
        self._wake = wake or (lambda: None)
        self._music_active = music_active or (lambda: False)
        # Elle çalma yuvası: işçi bitene kadar tutulur (iş parçacığı seli olmaz).
        self._ring_slot = threading.Lock()
        self._state_lock = threading.Lock()
        self._active: _ActivePlay | None = None
        self._notices: deque[dict[str, str]] = deque(maxlen=NOTICE_HISTORY)
        self._worker: threading.Thread | None = None
        # Bugünkü sessize almayı PANEL açtıysa o günün tarihi; yoksa ``None``.
        # Yalnız bellekte tutulur: yeniden başlatmadan sonra sessize alma zil
        # bilgisayarına ait sayılır (panel kaldıramaz; ihtiyatlı varsayılan).
        self._remote_mute_day: Any = None
        # Sessize alma denetimi + yazımı + işaret güncellemesi tek bir işlemdir:
        # uzak "kaldır" isteği denetimi geçtikten sonra araya giren yerel
        # sessize almayı silemez (K10). ``_state_lock``tan ayrıdır; içinde
        # ``_remote_may_unmute`` (``_state_lock``) çağrılır.
        self._mute_lock = threading.Lock()

    # --- salt okunur ------------------------------------------------------

    def status(self) -> StatusSnapshot:
        """Anlık durum; hiçbir şeyi değiştirmez, her iş parçacığından çağrılabilir."""
        config = self._get_config()
        now = self._scheduler.clock.now()
        allowance = self._scheduler.deferral_allowance(now)
        info = self._playback.current()
        busy_seconds = self._playback.busy_seconds()
        playing_since: str | None = None
        if info is not None:
            started = now - timedelta(seconds=busy_seconds or 0.0)
            playing_since = started.isoformat(timespec="seconds")
        with self._state_lock:
            notices = tuple(dict(item) for item in self._notices)
        gate = self._ring_gate(now)
        muted = self._scheduler.is_muted(now)
        return StatusSnapshot(
            school_name=str(config.school_name),
            server_time=now.isoformat(timespec="seconds"),
            version=__version__,
            next_event_label=(allowance.event.label if allowance is not None else None),
            next_event_time=(
                allowance.event.scheduled_at.isoformat(timespec="seconds")
                if allowance is not None
                else None
            ),
            playing_label=(info.label if info is not None else None),
            playing_source=(info.source if info is not None else None),
            playing_since=playing_since,
            playing_protected=(self._is_protected(info, now) if info is not None else False),
            muted_today=muted,
            paused=bool(self._scheduler.paused),
            deferral_remaining_count=(
                allowance.remaining_count if allowance is not None else None
            ),
            deferral_remaining_minutes=(
                allowance.remaining_minutes if allowance is not None else None
            ),
            notices=notices,
            ring_allowed=gate is None,
            ring_blocked_code=(gate[0] if gate is not None else None),
            ring_blocked_reason=(gate[1] if gate is not None else None),
            unmute_allowed=(not muted) or self._remote_may_unmute(now),
            music_playing=self._music_is_playing(),
        )

    def _music_is_playing(self) -> bool:
        try:
            return bool(self._music_active())
        except Exception:
            return False

    def _remote_may_unmute(self, now: datetime) -> bool:
        """Bugünkü sessize almayı panel mi açtı (yalnız o zaman panel kaldırabilir)?"""
        with self._state_lock:
            return self._remote_mute_day is not None and self._remote_mute_day == now.date()

    def _effective_events(self, day: Any) -> list[Any]:
        """Günün olayları, ETKİN (ertelenmişse yeni) saatleriyle ve saat sırasıyla.

        Yayın kapısı ertelemeyi hesaba katar: bitiş anonsu ertelenen sınav,
        anons gerçekten çalana kadar sürüyor sayılır.
        """
        effective = getattr(self._scheduler, "effective_time", None)
        pairs = []
        for event in self._scheduler.events_for(day):
            moment = effective(event) if callable(effective) else event.scheduled_at
            pairs.append((moment, event))
        pairs.sort(key=lambda pair: pair[0])
        return pairs

    def _ring_gate(self, now: datetime | None = None) -> tuple[str, str] | None:
        """Yayın kapısı (K10): panelden zil çalmayı engelleyen durumun ``(kod, ileti)`` çifti.

        Engel yoksa ``None``. Salt okunurdur; yalnız yerel OLMAYAN kaynak için
        uygulanır (zil bilgisayarının penceresi ve tepsisi etkilenmez). Sıra:
        "bugün zil çalma" açık · planlı sınav sürüyor · korunan (tören /
        tatbikat / planlı anons) yayın çalıyor · okul saati dışı. Bugünün
        programı okunamıyorsa kapı ihtiyaten kapalıdır.
        """
        current = now or self._scheduler.clock.now()
        if self._scheduler.is_muted(current):
            return CODE_GATE_MUTED, GATE_MESSAGES[CODE_GATE_MUTED]
        try:
            events = self._effective_events(current.date())
        except Exception:
            return CODE_GATE_HOURS, GATE_MESSAGES[CODE_GATE_HOURS]
        # Pencereler kural (``source``) başına eşlenir: tek kuralın pencereleri
        # çakışamaz (ExamPlan.validate), ama iki kuralın pencereleri eski bir
        # ayar dosyasında ya da yedekte çakışık olabilir; o zaman birinci
        # sınavın "bitti" anonsu ikinci sınavın penceresini kapatmamalıdır.
        opened: dict[str, datetime] = {}
        for moment, event in events:
            if event.sound_id in (EXAM_SOUND_PREPARATION, EXAM_SOUND_START):
                opened.setdefault(event.source, moment)
            elif event.sound_id == EXAM_SOUND_END:
                start = opened.pop(event.source, moment)
                if start <= current <= moment:
                    return CODE_GATE_EXAM, GATE_MESSAGES[CODE_GATE_EXAM]
        if any(current >= start for start in opened.values()):
            # Bitiş anonsu olmayan sınav penceresi gün sonuna kadar açık sayılır.
            return CODE_GATE_EXAM, GATE_MESSAGES[CODE_GATE_EXAM]
        info = self._playback.current()
        if info is not None and self._is_protected(info, current):
            return CODE_GATE_PROTECTED, GATE_MESSAGES[CODE_GATE_PROTECTED]
        margin = timedelta(minutes=SCHOOL_HOURS_MARGIN_MINUTES)
        if (
            not events
            or current < events[0][0] - margin
            or current > events[-1][0] + margin
        ):
            return CODE_GATE_HOURS, GATE_MESSAGES[CODE_GATE_HOURS]
        return None

    def observe_notice(self, notice: SchedulerNotice) -> None:
        """Zamanlayıcı bildirimini durum özetine ekler; başka yan etkisi yoktur."""
        self._remember(notice)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Elle çalma işçisi bitene kadar bekler (kapanış ve testler için)."""
        worker = self._worker
        if worker is not None:
            worker.join(timeout)
            return not worker.is_alive()
        return True

    # --- eylemler ---------------------------------------------------------

    def ring(self, actor: Actor, sound_id: str, *, confirmed: bool = False) -> ServiceResult:
        """Tek bir sesi çalar; sonuç bildirim kuyruğuna, başlatma durumu çağırana döner."""
        denied = self._authorize(actor, "gunluk_eylem", "zil_cal")
        if denied is not None:
            return denied
        return self._run(
            actor,
            "zil_cal",
            lambda: self._start_playback(actor, (sound_id,), None, confirmed),
            sound=sound_id,
        )

    def ring_sequence(
        self,
        actor: Actor,
        sound_ids: Iterable[str],
        label: str,
        *,
        confirmed: bool = False,
    ) -> ServiceResult:
        """Adlandırılmış ses dizisini (tören provası) sırayla çalar; yalnız yerel kaynak."""
        denied = self._authorize(actor, "gunluk_eylem", "dizi_cal")
        if denied is not None:
            return denied
        ids = tuple(sound_ids)
        return self._run(
            actor,
            "dizi_cal",
            lambda: self._start_sequence(actor, ids, label, confirmed),
            sound=(ids[0] if ids else None),
        )

    def stop_audio(self, actor: Actor, *, confirmed: bool = False) -> ServiceResult:
        """Çalan sesi ve teneffüs müziğini keser; tören/ikaz çalarken onay ister."""
        denied = self._authorize(actor, "gunluk_eylem", "ses_durdur")
        if denied is not None:
            return denied
        return self._run(actor, "ses_durdur", lambda: self._stop_checked(actor, confirmed))

    def set_muted_today(self, actor: Actor, muted: bool) -> ServiceResult:
        """“Bugün zil çalma”yı hedef duruma getirir; yinelenen istek durumu değiştirmez.

        Yerel olmayan kaynak sessize almayı AÇABİLİR; KALDIRMAYI yalnız kendisi
        (panel) açtıysa yapabilir. Zil bilgisayarından açılan sessize alma
        panelden kaldırılamaz (K10; ``reddedildi``).
        """
        denied = self._authorize(actor, "gunluk_eylem", "bugun_sustur")
        if denied is not None:
            return denied
        return self._run(actor, "bugun_sustur", lambda: self._mute_checked(actor, muted))

    def set_paused(self, actor: Actor, paused: bool) -> ServiceResult:
        """Zilleri duraklatır/sürdürür (hedef durumlu); duraklatma yalnız yerel kaynaktan."""
        denied = self._authorize(actor, "gunluk_eylem", "duraklat")
        if denied is not None:
            return denied
        return self._run(actor, "duraklat", lambda: self._pause_checked(actor, paused))

    def defer_next(self, actor: Actor, minutes: int = 5) -> ServiceResult:
        """Sıradaki zili erteler; sınır aşımında zamanlayıcının gerekçesini iletir."""
        denied = self._authorize(actor, "gunluk_eylem", "ertele")
        if denied is not None:
            return denied
        return self._run(actor, "ertele", lambda: self._defer_checked(minutes))

    # --- ortak yardımcılar ------------------------------------------------

    def _authorize(self, actor: Actor, permission: str, action: str) -> ServiceResult | None:
        """Ortak yetki denetimi: izin yoksa ret sonucu, varsa ``None`` döner."""
        role = getattr(actor, "role", None)
        if isinstance(actor, Actor) and isinstance(role, str) and is_action_allowed(role, permission):
            return None
        result = ServiceResult(
            False, CODE_FORBIDDEN, "Bu işlem seçili profil tarafından yapılamaz."
        )
        self._audit(actor, action, None, result.code)
        return result

    def _run(
        self,
        actor: Actor,
        action: str,
        operation: Callable[[], ServiceResult],
        *,
        sound: object = None,
    ) -> ServiceResult:
        try:
            result = operation()
        except Exception as exc:  # panel ve arayüz istisna görmez
            log_event(
                self._logger,
                "eylem_hatasi",
                level="kritik",
                eylem=action,
                hata=type(exc).__name__,
            )
            result = ServiceResult(
                False, CODE_ERROR, "İşlem tamamlanamadı; ayrıntı olay günlüğündedir."
            )
        self._audit(actor, action, sound, result.code)
        return result

    def _audit(self, actor: object, action: str, sound: object, code: str) -> None:
        """Denetim kaydı: kim, hangi rolle, nereden, ne istedi, ne oldu. Serbest metin yok."""
        try:
            log_event(
                self._logger,
                "eylem",
                level="bilgi" if code in (CODE_OK, CODE_NOTHING_PLAYING, CODE_NO_EVENT) else "uyarı",
                aktor=_audit_token(getattr(actor, "label", "")),
                rol=_audit_token(getattr(actor, "role", ""), 32),
                kaynak=_audit_token(getattr(actor, "origin", "")),
                eylem=action,
                # Yalnız katalogdaki kimlik yazılır; tanımsız girdi günlüğe taşınmaz.
                ses=(sound if isinstance(sound, str) and sound in SOUND_BY_ID else None),
                sonuc=code,
            )
        except Exception:
            # Günlük yazılamasa da eylem sonucu çağırana döner.
            pass

    def _remember(self, notice: SchedulerNotice) -> None:
        try:
            entry = {
                "level": str(notice.level),
                "message": str(notice.message),
                "time": self._scheduler.clock.now().strftime("%H:%M:%S"),
            }
        except Exception:
            return
        with self._state_lock:
            self._notices.append(entry)

    def _emit(self, level: str, message: str, result: object = None) -> None:
        notice = SchedulerNotice(level, message, result=result)  # type: ignore[arg-type]
        self._remember(notice)
        try:
            self._notify(notice)
        except Exception:
            pass

    # --- çalma ------------------------------------------------------------

    def _start_sequence(
        self, actor: Actor, sound_ids: tuple[str, ...], label: str, confirmed: bool
    ) -> ServiceResult:
        if not actor.is_local:
            return ServiceResult(
                False, CODE_REFUSED, "Tören akışı yalnız zil bilgisayarından başlatılabilir."
            )
        if not isinstance(label, str) or not label.strip():
            return ServiceResult(False, CODE_INVALID, "Akış adı boş olamaz.")
        return self._start_playback(actor, sound_ids, label.strip(), confirmed)

    def _start_playback(
        self,
        actor: Actor,
        sound_ids: tuple[str, ...],
        label: str | None,
        confirmed: bool,
    ) -> ServiceResult:
        if not sound_ids:
            return ServiceResult(False, CODE_INVALID, "Çalınacak ses belirtilmedi.")
        config = self._get_config()
        # Dizi başlamadan tümü denetlenir; yarım tören akışı çalınmaz.
        classes: list[SoundClass] = []
        unknown = False
        for sound_id in sound_ids:
            sound_class = classify_sound(sound_id)
            configured = (
                isinstance(sound_id, str) and bool(str(config.sounds.get(sound_id, "")).strip())
            )
            if sound_class is None or not configured:
                unknown = True
                log_event(
                    self._logger,
                    "bilinmeyen_ses_reddedildi",
                    level="uyarı",
                    ses=(sound_id if isinstance(sound_id, str) and sound_id in SOUND_BY_ID else None),
                )
                if actor.is_local:
                    self._emit("uyarı", f"Tanımsız ses kimliği çalınmadı: {str(sound_id)[:64]}")
                continue
            classes.append(sound_class)
        if unknown:
            return ServiceResult(False, CODE_UNKNOWN_SOUND, "Tanımsız ses kimliği çalınmadı.")
        if any(item is not SoundClass.SAFE for item in classes):
            # Kaynak denetimi onay bayrağından önce gelir: uzak istemci
            # ``confirmed=True`` gönderse de tören/tatbikat sesi çalamaz.
            if not actor.is_local:
                return ServiceResult(
                    False,
                    CODE_REFUSED,
                    "Tören ve tatbikat sesleri yalnız zil bilgisayarından çalınabilir.",
                )
            if confirmed is not True:
                drill = any(item is SoundClass.DRILL for item in classes)
                return ServiceResult(
                    False,
                    CODE_CONFIRM,
                    "Tatbikat alarmı için açık onay gerekir."
                    if drill
                    else "Bu ses için açık onay gerekir.",
                )
        if not actor.is_local:
            # Yayın kapısı (K10): ses politikasından SONRA, çalmadan ÖNCE. Yerel
            # pencere bu denetime girmez; durum görüntüleme ve "sesi durdur" açıktır.
            gate = self._ring_gate()
            if gate is not None:
                return ServiceResult(False, gate[0], gate[1])
        busy_message = "Başka bir zil çalıyor; çift çalma engellendi."
        if self._playback.busy or not self._ring_slot.acquire(blocking=False):
            if actor.is_local:
                self._emit("uyarı", busy_message)
            return ServiceResult(False, CODE_BUSY, busy_message)
        try:
            self._stop_recess_music()
            source = SOURCE_LOCAL if actor.is_local else SOURCE_PANEL
            worker = threading.Thread(
                target=self._play_worker,
                args=(sound_ids, tuple(classes), label, source),
                name="manuel-zil",
                daemon=True,
            )
            self._worker = worker
            worker.start()
        except BaseException:
            self._ring_slot.release()
            raise
        first = SOUND_BY_ID[sound_ids[0]].label
        return ServiceResult(
            True,
            CODE_OK,
            f"{label or first} çalınıyor.",
            {"sound_ids": list(sound_ids)},
        )

    def _play_worker(
        self,
        sound_ids: tuple[str, ...],
        classes: tuple[SoundClass, ...],
        label: str | None,
        source: str,
    ) -> None:
        try:
            for sound_id, sound_class in zip(sound_ids, classes):
                config = self._get_config()
                relative = str(config.sounds.get(sound_id, "")).strip()
                if not relative:
                    # Ayar bu arada değişti: yedek bip çalmak yerine vazgeçilir.
                    self._emit("uyarı", f"Tanımsız ses kimliği çalınmadı: {sound_id}")
                    break
                play_label = label or SOUND_BY_ID[sound_id].label
                device = (
                    config.announcement_device or config.selected_device
                    if sound_id == "anons"
                    else config.selected_device
                )
                with self._state_lock:
                    self._active = _ActivePlay(play_label, sound_class)
                result = self._playback.play(
                    self._data_dir / relative,
                    device,
                    config.bell_volume,
                    label=play_label,
                    source=source,
                )
                if result.busy:
                    # Zamanlayıcıyla aynı sözleşme: çift çalma engeli kritik arıza
                    # değil uyarıdır ve çalma sonucu taşımaz.
                    self._emit("uyarı", result.message)
                    break
                message = result.message if label is None else f"{label}: {result.message}"
                self._emit(
                    "bilgi" if result.success and not result.used_fallback else "kritik",
                    message,
                    result,
                )
                if not result.success or result.stopped:
                    break
        except Exception as exc:
            log_event(
                self._logger,
                "eylem_hatasi",
                level="kritik",
                eylem="zil_cal",
                hata=type(exc).__name__,
            )
            self._emit("kritik", "Elle çalma beklenmeyen bir hatayla durdu.")
        finally:
            with self._state_lock:
                self._active = None
            self._ring_slot.release()

    # --- durdurma ---------------------------------------------------------

    def _is_protected(self, info: PlaybackInfo, now: datetime) -> bool:
        """Çalan şey tören, ikaz ya da planlı tören/anons mu (kesilmesi onay ister)?"""
        if info.source == SOURCE_SCHEDULED:
            try:
                events = [
                    event
                    for day in (now.date() - timedelta(days=1), now.date())
                    for event in self._scheduler.events_for(day)
                    if event.label == info.label
                ]
            except Exception:
                return True
            if not events:
                # Planı bu arada değişmiş bir yayın: ihtiyatla korunur.
                return True
            return any(
                event.event_type in (EventType.CEREMONY, EventType.ANNOUNCEMENT)
                or classify_sound(event.sound_id) is not SoundClass.SAFE
                for event in events
            )
        with self._state_lock:
            active = self._active
        if active is None or active.label != info.label:
            # Hizmetin başlatmadığı, kimliği bilinmeyen yayın: ihtiyatla korunur.
            return True
        return active.sound_class is not SoundClass.SAFE

    def _stop_checked(self, actor: Actor, confirmed: bool) -> ServiceResult:
        info = self._playback.current()
        if info is not None and self._is_protected(info, self._scheduler.clock.now()):
            if confirmed is not True:
                return ServiceResult(
                    False,
                    CODE_CONFIRM,
                    "Tören ya da ikaz yayını sürüyor; durdurmak için açık onay gerekir."
                    if actor.is_local
                    else "Tören ya da ikaz yayını sürüyor; onay gerektirdiği için yalnız zil bilgisayarından durdurulabilir.",
                )
            if not actor.is_local and actor.role != "yonetici":
                return ServiceResult(
                    False,
                    CODE_REFUSED,
                    "Tören ya da ikaz yayınını yalnız yönetici durdurabilir.",
                )
        # Yalnız değerlendirilen oynatma kesilir: araya giren başka bir yayın
        # (ör. tam o anda başlayan tören) bu istekle durmaz.
        stopped = self._playback.stop_with_info(token=info.token) if info is not None else None
        stopped_bell = bool(stopped)
        stopped_music = bool(self._stop_recess_music())
        if not (stopped_bell or stopped_music):
            message = "Şu anda çalan bir ses yok."
            self._emit("bilgi", message)
            return ServiceResult(True, CODE_NOTHING_PLAYING, message)
        interrupted = stopped.playback if stopped is not None and stopped_bell else None
        log_event(
            self._logger,
            "ses_durduruldu",
            kaynak="kullanici" if actor.is_local else "panel",
            kesilen=(interrupted.label if interrupted else None),
            kesilen_kaynak=(interrupted.source if interrupted else None),
        )
        message = (
            "Çalan ses kullanıcı tarafından durduruldu."
            if actor.is_local
            else "Çalan ses panelden durduruldu."
        )
        self._emit("bilgi", message)
        return ServiceResult(
            True,
            CODE_OK,
            message,
            {
                "stopped_label": interrupted.label if interrupted else None,
                "stopped_source": interrupted.source if interrupted else None,
                "stopped_music": stopped_music,
            },
        )

    # --- sustur / duraklat / ertele ---------------------------------------

    def _mute_checked(self, actor: Actor, muted: bool) -> ServiceResult:
        if not isinstance(muted, bool):
            return ServiceResult(False, CODE_INVALID, "Hedef durum açık ya da kapalı olmalıdır.")
        with self._mute_lock:
            now = self._scheduler.clock.now()
            if not actor.is_local and not muted:
                if self._scheduler.is_muted(now) and not self._remote_may_unmute(now):
                    return ServiceResult(False, CODE_REFUSED, UNMUTE_REFUSED_MESSAGE)
            changed = self._scheduler.set_muted_today(muted, now)
            if changed:
                with self._state_lock:
                    # Paneli kullanan açtıysa aynı gün yine panelden geri alınabilir;
                    # zil bilgisayarı açtıysa ya da sessize alma kalktıysa işaret silinir.
                    self._remote_mute_day = now.date() if (muted and not actor.is_local) else None
        if changed:
            log_event(self._logger, "gunluk_sessize_alma", etkin=muted)
            self._wake()
        if muted:
            message = (
                "Bugün gün sonuna kadar zil çalınmayacak."
                if changed
                else "Bugünkü ziller zaten sessize alınmış."
            )
        else:
            message = (
                "Bugünkü sessize alma kaldırıldı."
                if changed
                else "Bugünkü ziller zaten sessize alınmamış."
            )
        return ServiceResult(True, CODE_OK, message, {"changed": changed, "muted": muted})

    def _pause_checked(self, actor: Actor, paused: bool) -> ServiceResult:
        if not isinstance(paused, bool):
            return ServiceResult(False, CODE_INVALID, "Hedef durum açık ya da kapalı olmalıdır.")
        if paused and not actor.is_local:
            # Unutulan duraklatma ertesi gün zilsiz okuldur; uzaktan sunulmaz.
            return ServiceResult(
                False, CODE_REFUSED, "Ziller yalnız zil bilgisayarından duraklatılabilir."
            )
        changed = self._scheduler.set_paused(paused)
        if changed:
            log_event(self._logger, "zamanlayici_durumu", etkin=not paused)
        self._wake()
        if paused:
            message = "Ziller duraklatıldı." if changed else "Ziller zaten duraklatılmış."
        else:
            message = "Ziller sürdürülüyor." if changed else "Ziller zaten etkin."
        return ServiceResult(True, CODE_OK, message, {"changed": changed, "paused": paused})

    def _defer_checked(self, minutes: int) -> ServiceResult:
        if isinstance(minutes, bool) or not isinstance(minutes, int):
            return ServiceResult(False, CODE_INVALID, "Erteleme süresi tam sayı dakika olmalıdır.")
        try:
            event = self._scheduler.defer_next(minutes)
        except DeferralRefused as exc:
            # Erteleme sınırı (kez / toplam dakika / gün sonu) aşıldı.
            log_event(self._logger, "zil_erteleme_reddedildi", level="uyarı", gerekce=str(exc))
            return ServiceResult(False, CODE_REFUSED, str(exc))
        except ValueError as exc:
            log_event(self._logger, "zil_erteleme_reddedildi", level="uyarı", gerekce=str(exc))
            return ServiceResult(False, CODE_INVALID, str(exc))
        if event is None:
            return ServiceResult(False, CODE_NO_EVENT, "Ertelenecek yaklaşan zil bulunamadı.")
        log_event(
            self._logger,
            "zil_ertelendi",
            olay_adi=event.label,
            yeni_saat=event.scheduled_at.isoformat(timespec="seconds"),
        )
        self._wake()
        return ServiceResult(
            True,
            CODE_OK,
            f"{event.label} yeni saat: {event.scheduled_at.strftime('%H:%M')}",
            {
                "label": event.label,
                "scheduled_at": event.scheduled_at.isoformat(timespec="seconds"),
            },
        )
