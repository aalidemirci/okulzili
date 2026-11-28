"""Yerel panelin yaşam döngüsü denetleyicisi (Faz 10, Tk'siz).

Uygulama ile ``remote_panel`` sunucusu arasındaki tek bağlantı noktasıdır:

* Bu modül ağ modülü içe AKTARMAZ. ``remote_panel`` (ve onunla birlikte
  ``http.server`` / ``socketserver``) yalnız panel gerçekten başlatılırken,
  ``_default_server_factory`` içinde tembel olarak yüklenir; panel kapalıyken
  süreçte sunucu kodu bulunmaz.
* Kapalı-varsayılan: ayar dosyası yoksa, okunamıyorsa, parola tanımsızsa ya
  da ayar kapalıysa sunucu hiç kurulmaz.
* Hiçbir yöntem zil motorunu etkileyemez: başlatma/durdurma yolları istisna
  sızdırmaz; kapı çakışması ya da sunucu hatası yalnız bir durum satırı ve
  bildirimdir. Ayar değiştiren yöntemler (``set_enabled`` / ``set_password``
  / ``set_port``) yalnız doğrulama ve yazım hatasını (``ValueError`` /
  ``RemoteAccessError``) çağırana iletir; onları yalnız yerel yönetici
  penceresi çağırır.
* Tk'ye dokunmaz; her iş parçacığından çağrılabilir (tek kilit).
* Günlüğe parola, belirteç ya da serbest metin yazılmaz.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import threading
from typing import Any, Callable, Iterable

from .event_log import log_event
from .remote_access import (
    LOOPBACK_HOST,
    RemoteAccessRepository,
    generate_password,
)
from .scheduler import SchedulerNotice


CODE_RUNNING = "calisiyor"
CODE_DISABLED = "kapali"
CODE_UNREADABLE = "ayar_okunamadi"
CODE_REJECTED = "ayar_reddedildi"
CODE_NO_PASSWORD = "parola_yok"
CODE_START_FAILED = "baslatilamadi"

# remote_access okunamayan dosya için bu sabit önekle not üretir; biçimi doğru
# ama bu sürümde kabul edilmeyen içerik ("yumuşak" durum) başka cümleyle gelir.
# Eşleşme tests/test_app_panel.py içinde gerçek depoyla sınanır.
_UNREADABLE_PREFIX = "Panel ayar dosyası okunamadı"

GLOBAL_ALARM_MESSAGE = (
    "Yerel panele kısa sürede çok sayıda hatalı giriş denemesi yapıldı; panel "
    "girişleri 5 dakika kilitlendi. Zil motoru etkilenmedi. Denemeler sizden "
    "kaynaklanmıyorsa paneli Yönetim merkezinden kapatın."
)
# Tek adresten (Faz 10'da her zaman bu bilgisayar) süren hatalı denemeler genel
# sınıra ulaşamaz; bu yüzden ayrı eşik ve ayrı ileti vardır.
CLIENT_ALARM_MESSAGE = (
    "Yerel panele art arda hatalı parola giriliyor; her hatada bekleme süresi "
    "uzuyor (en çok 5 dakika). Zil motoru etkilenmedi. Denemeler sizden "
    "kaynaklanmıyorsa paneli Yönetim merkezinden kapatın; kendi girişiniz "
    "engellendiyse Yönetim merkezi › Yerel panel › 'Giriş kilidini sıfırla' "
    "düğmesini kullanın."
)
# Adresten bağımsız uzun pencere (son 24 saatte çok sayıda hatalı deneme):
# adres değiştiren ya da seyrek tempolu deneme öbür iki eşiğe takılmaz.
SUSTAINED_ALARM_MESSAGE = (
    "Yerel panele son 24 saatte çok sayıda hatalı giriş denemesi yapıldı; "
    "bundan sonraki her hatalı deneme panel girişlerini 5 dakika kilitler. "
    "Zil motoru etkilenmedi. Denemeler sizden kaynaklanmıyorsa paneli Yönetim "
    "merkezinden kapatın ve panel parolasını değiştirin; kendi girişiniz "
    "engellendiyse Yönetim merkezi › Yerel panel › 'Giriş kilidini sıfırla' "
    "düğmesini kullanın."
)
ALARM_GLOBAL = "genel"
ALARM_CLIENT = "adres"
ALARM_SUSTAINED = "surekli"


@dataclass(frozen=True, slots=True)
class PanelState:
    """Panelin o anki durumu; arayüz rozeti ve sistem kontrolü bunu okur."""

    code: str
    level: str  # "iyi" | "uyarı" | "kritik"
    running: bool
    enabled: bool
    has_password: bool
    port: int
    url: str | None
    detail: str


ServerFactory = Callable[[Any, RemoteAccessRepository, logging.Logger, int], Any]


def _default_server_factory(
    service: Any, repository: RemoteAccessRepository, logger: logging.Logger, port: int
) -> Any:
    # Tembel içe aktarma: sunucu modülleri yalnız panel açılırken yüklenir.
    from . import remote_panel

    return remote_panel.PanelServer(service, repository, logger, port=port)


class PanelController:
    """Panel ayarını sunucunun çalışma durumuyla eşitler.

    ``service`` hizmet katmanıdır (``BellService``); ``notify`` uygulamanın
    bildirim kuyruğudur (``SchedulerNotice`` alır) ve verilmezse bildirim
    üretilmez. ``server_factory`` sınamalar içindir.
    """

    def __init__(
        self,
        service: Any,
        data_dir: Path,
        logger: logging.Logger,
        *,
        notify: Callable[[SchedulerNotice], None] | None = None,
        repository: RemoteAccessRepository | None = None,
        server_factory: ServerFactory | None = None,
        password_context: Callable[[], Iterable[str]] | None = None,
    ) -> None:
        self._service = service
        self._logger = logger
        self._notify = notify
        # Okul adı gibi, paroladan türetilmesi kolay kuruma özgü sözcükler.
        self._password_context = password_context
        self._factory = server_factory or _default_server_factory
        self._lock = threading.RLock()
        self._server: Any | None = None
        self._last_error: str | None = None
        self.repository = (
            repository if repository is not None else RemoteAccessRepository.for_data_dir(data_dir)
        )

    # --- okuma -------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running_locked()

    def _running_locked(self) -> bool:
        server = self._server
        if server is None:
            return False
        try:
            return bool(server.is_running)
        except Exception:
            return False

    def state(self) -> PanelState:
        """Durumu hesaplar; hiçbir şeyi değiştirmez, istisna fırlatmaz."""
        with self._lock:
            settings = self.repository.settings
            has_password = self.repository.has_password()
            base = dict(enabled=bool(settings.enabled), has_password=has_password, port=int(settings.port))
            if self._running_locked():
                url = None
                try:
                    url = self._server.url  # type: ignore[union-attr]
                except Exception:
                    url = None
                url = url or f"http://{LOOPBACK_HOST}:{settings.port}"
                return PanelState(
                    CODE_RUNNING,
                    "iyi",
                    True,
                    url=url,
                    detail=f"Yerel panel AÇIK: {url} — yalnız bu bilgisayardan erişilir.",
                    **base,
                )
            note = self.repository.recovery_note
            if note:
                unreadable = note.startswith(_UNREADABLE_PREFIX)
                return PanelState(
                    CODE_UNREADABLE if unreadable else CODE_REJECTED,
                    "kritik" if unreadable else "uyarı",
                    False,
                    url=None,
                    detail=f"Yerel panel kapalı. {note}",
                    **base,
                )
            if settings.enabled and not has_password:
                return PanelState(
                    CODE_NO_PASSWORD,
                    "uyarı",
                    False,
                    url=None,
                    detail="Yerel panel kapalı: panel parolası tanımlı değil.",
                    **base,
                )
            if self.repository.panel_enabled:
                reason = self._last_error or "Panel sunucusu çalışmıyor."
                return PanelState(
                    CODE_START_FAILED,
                    "uyarı",
                    False,
                    url=None,
                    detail=(
                        f"Yerel panel başlatılamadı: {reason} Ziller etkilenmez. "
                        "Yönetim merkezi › Yerel panel bölümünden kapı numarasını değiştirin."
                    ),
                    **base,
                )
            return PanelState(
                CODE_DISABLED,
                "iyi",
                False,
                url=None,
                detail="Yerel panel kapalı; uygulama hiçbir gelen bağlantıyı kabul etmiyor.",
                **base,
            )

    # --- yaşam döngüsü -----------------------------------------------------

    def start_if_enabled(self) -> PanelState:
        """Açılışta çağrılır: ayar açıksa sunucuyu başlatır, sorun varsa bildirir."""
        with self._lock:
            state = self._reconcile_locked()
        if state.level != "iyi":
            self._emit(state.level, state.detail)
        return state

    def stop(self) -> None:
        """Sunucuyu durdurur (yinelenebilir, süre sınırlı); istisna fırlatmaz."""
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        try:
            server.stop()
        except Exception as exc:
            log_event(self._logger, "panel_durdurma_hatasi", level="uyarı", hata=type(exc).__name__)

    def _start_locked(self) -> None:
        if self._running_locked():
            return
        # Ölmüş bir sunucu nesnesi kaldıysa önce bırakılır.
        self._stop_locked()
        self._last_error = None
        # Kapalı-varsayılan ikinci katman: ayar açılabilir değilse kurulmaz.
        if not self.repository.panel_enabled:
            return
        port = int(self.repository.settings.port)
        try:
            server = self._factory(self._service, self.repository, self._logger, port)
            started = bool(server.start())
        except Exception as exc:
            self._last_error = f"Panel başlatılamadı ({type(exc).__name__})."
            log_event(self._logger, "panel_baslatma_hatasi", level="uyarı", hata=type(exc).__name__)
            return
        if started:
            self._server = server
            return
        self._last_error = str(getattr(server, "last_error", None) or "Panel başlatılamadı.")
        try:
            server.stop()
        except Exception:
            pass

    def _reconcile_locked(self) -> PanelState:
        if self.repository.panel_enabled:
            self._start_locked()
        else:
            self._stop_locked()
            self._last_error = None
        return self.state()

    # --- ayar (yalnız yerel yönetici penceresi çağırır) ----------------------

    def set_enabled(self, enabled: bool) -> PanelState:
        """Paneli açar/kapatır (açık hedef durum). Parolasız açma ``ValueError`` verir."""
        with self._lock:
            self.repository.set_enabled(enabled)
            log_event(
                self._logger,
                "panel_ayari",
                etkin=bool(enabled),
                kapi=int(self.repository.settings.port),
            )
            return self._reconcile_locked()

    def set_password(
        self, password: str, is_local_pin: Callable[[str], bool] | None = None
    ) -> PanelState:
        """Panel parolasını değiştirir ve açık bütün panel oturumlarını kapatır.

        ``invalidate_all`` oturum kuşağını da ilerletir: o anda eski parolayla
        doğrulanmakta olan giriş oturum alamaz (bkz. ``SessionStore``).
        """
        with self._lock:
            context: tuple[str, ...] = ()
            if self._password_context is not None:
                try:
                    context = tuple(self._password_context())
                except Exception:
                    context = ()
            self.repository.set_password(password, is_local_pin, context_words=context)
            server = self._server
            if server is not None:
                try:
                    server.sessions.invalidate_all()
                except Exception:
                    # Oturumlar kapatılamıyorsa sunucu yeniden kurulur.
                    self._stop_locked()
            log_event(self._logger, "panel_parolasi_degisti")
            return self._reconcile_locked()

    def set_port(self, port: int) -> PanelState:
        """Kapı numarasını değiştirir; panel açıksa yeni kapıda yeniden başlar."""
        with self._lock:
            self.repository.set_port(port)
            log_event(self._logger, "panel_ayari", etkin=bool(self.repository.settings.enabled), kapi=int(port))
            self._stop_locked()
            return self._reconcile_locked()

    @staticmethod
    def suggest_password() -> str:
        return generate_password()

    # --- izleme ------------------------------------------------------------

    def take_alarm_kind(self) -> str | None:
        """Yeni bir giriş uyarısı varsa türünü bir kez döndürür, yoksa ``None``.

        ``ALARM_SUSTAINED``: son 24 saatteki hatalı deneme toplamı sınırı aştı
        (adresten bağımsız, başarılı girişle sıfırlanmaz). ``ALARM_GLOBAL``:
        kısa pencereli genel giriş kilidi tetiklendi. ``ALARM_CLIENT``: tek
        istemci art arda hata eşiğine ulaştı. Birden çoğu beklemedeyse bu
        sırayla ilki bildirilir, öbürleri de tüketilir.
        """
        with self._lock:
            server = self._server
        if server is None:
            return None
        try:
            throttle = server.throttle
            sustained_alarm = bool(throttle.take_sustained_alarm())
            global_alarm = bool(throttle.take_global_alarm())
            client_alarm = bool(throttle.take_client_alarm())
        except Exception:
            return None
        if sustained_alarm:
            return ALARM_SUSTAINED
        if global_alarm:
            return ALARM_GLOBAL
        return ALARM_CLIENT if client_alarm else None

    def take_alarm(self) -> bool:
        """Herhangi bir giriş uyarısı yeni tetiklendiyse bir kez ``True`` döner."""
        return self.take_alarm_kind() is not None

    def reset_login_throttle(self) -> bool:
        """Panel giriş beklemelerini ve genel kilidi siler (yalnız yerel yönetici).

        Bu sürümde bütün istemciler tek deneme anahtarını paylaşır (geri
        döngü): hatalı denemeler doğru parolayı bilen kullanıcıyı da bekletir.
        Bu yöntem beklemeyi, kilidi ve 24 saatlik deneme sayacını siler; panel
        çalışmıyorsa ``False``.
        """
        with self._lock:
            server = self._server
            if server is None or not self._running_locked():
                return False
            try:
                server.throttle.reset()
            except Exception:
                return False
            log_event(self._logger, "panel_giris_kilidi_sifirlandi")
            return True

    def _emit(self, level: str, message: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(SchedulerNotice(level, message))
        except Exception:
            pass
