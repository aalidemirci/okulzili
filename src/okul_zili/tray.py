from __future__ import annotations

from collections.abc import Callable
import logging
import threading
from typing import Any

from .event_log import log_event


def _report(problem: str, exc: BaseException | None = None) -> None:
    """Tepsi sorununu olay günlüğünün kendi biçiminde yazar.

    Düz metin yazılsaydı Olay günlüğü sayfası satırı "okunamayan satır" gösterirdi.
    """
    log_event(
        logging.getLogger("okul_zili"),
        "sistem_tepsisi_hatasi",
        level="uyarı",
        neden=problem,
        hata=f"{type(exc).__name__}: {exc}" if exc is not None else None,
    )


# Tepsi hazır olma beklemesi (sn). packaging/windows/entrypoint.py'deki 8 sn'lik
# --tepsi-kontrol bekçisinden kısa kalmalıdır.
READY_TIMEOUT_S = 5.0
# GTK/AppIndicator arka uçlarında GLib varsayılan bağlamının Tk ana iş
# parçacığında pompalanma aralığı (ms) ve tur başına en çok olay sayısı.
PUMP_INTERVAL_MS = 50
_PUMP_MAX_EVENTS = 50
# GLib döngüsüne muhtaç pystray arka uçları (modül adının son parçası).
_GLIB_BACKENDS = frozenset({"_appindicator", "_gtk"})

# Çarpı düğmesi kararları (bkz. close_button_action).
CLOSE_HIDE = "gizle"
CLOSE_ASK = "sor"

Scheduler = Callable[[int, Callable[[], None]], object]


def close_button_action(platform: str, tray_ready: bool) -> str:
    """Ana pencerenin çarpı düğmesinin ne yapacağını belirler.

    Pencere yalnız Windows'ta ve tepsi simgesi gerçekten hazırsa tepsiye
    gizlenir (``CLOSE_HIDE``). Linux'ta tepsi olsa da olmasa da kullanıcıya
    sorulur (``CLOSE_ASK``): eklentisiz GNOME gibi masaüstlerinde AppIndicator
    simgesi görünmeyebilir; gizlenen pencere geri çağrılamaz ve kapatma yolu
    kalmaz.
    """
    return CLOSE_HIDE if platform == "win32" and tray_ready else CLOSE_ASK


def _is_glib_backend(icon_class: type) -> bool:
    return icon_class.__module__.rsplit(".", 1)[-1] in _GLIB_BACKENDS


_ICON_CLASSES: dict[type, type] = {}


def _ready_aware_icon_class(base: type) -> type:
    """pystray.Icon'dan hazır olmayı bildiren bir alt sınıf üretir.

    Gömülü pystray'e dokunulmaz. Değişen iki davranış:

    * ``_start_setup``: pystray, daemon olmayan ve zaman aşımsız bekleyen bir
      kurulum iş parçacığı açar; simge hiç hazır olmazsa süreç asılı kalır
      (xorg'da ``run()`` üzerinden iki kez açılır). Yerine hemen biten daemon
      bir iş parçacığı kurulur; kurulum işini (``visible = True``) hazır
      olduktan sonra ``TrayController.start`` yapar.
    * ``_mark_ready``: hazır olma bir Event ile bildirilir. ``start`` beklemeyi
      zaman aşımıyla bırakmışsa (terk edilmiş simge) geç hazır olan simge
      kendini hemen kapatır; böylece görünmeyen ama çalışan bir olay döngüsü
      (Windows'ta daemon olmayan ``_run`` iş parçacığı) kalmaz.
    """
    cached = _ICON_CLASSES.get(base)
    if cached is not None:
        return cached

    class _ReadyAwareIcon(base):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._okul_ready = threading.Event()
            self._okul_abandoned = False
            self._okul_lock = threading.Lock()
            super().__init__(*args, **kwargs)

        def _start_setup(self, setup: object) -> None:
            thread = threading.Thread(target=lambda: None, name="okul-zili-tepsi-kurulum", daemon=True)
            self._setup_thread = thread
            thread.start()

        def _mark_ready(self) -> None:
            super()._mark_ready()
            with self._okul_lock:
                abandoned = self._okul_abandoned
                if not abandoned:
                    self._okul_ready.set()
            if abandoned:
                try:
                    self._stop()
                except Exception:
                    logging.getLogger("okul_zili").debug(
                        "Terk edilmiş tepsi simgesi kapatılamadı.", exc_info=True
                    )
                self._running = False

        def okul_wait_ready(self, timeout: float) -> bool:
            """Hazır olmayı bekler; zaman aşımında simgeyi terk edilmiş sayar."""
            if self._okul_ready.wait(timeout):
                return True
            with self._okul_lock:
                if self._okul_ready.is_set():
                    return True
                self._okul_abandoned = True
            return False

    _ReadyAwareIcon.__name__ = f"OkulZili{base.__name__}"
    _ReadyAwareIcon.__qualname__ = _ReadyAwareIcon.__name__
    _ICON_CLASSES[base] = _ReadyAwareIcon
    return _ReadyAwareIcon


class TrayController:
    """Pystray varsa gerçek sistem tepsisini, yoksa güvenli geri dönüşü yönetir."""

    def __init__(
        self,
        on_show: Callable[[], None],
        on_lesson_bell: Callable[[], None],
        on_stop_audio: Callable[[], None],
        on_defer: Callable[[], None],
        on_toggle_scheduler: Callable[[], None],
        on_toggle_mute: Callable[[], None],
        on_exit: Callable[[], None],
    ) -> None:
        self.on_show = on_show
        self.on_lesson_bell = on_lesson_bell
        self.on_stop_audio = on_stop_audio
        self.on_defer = on_defer
        self.on_toggle_scheduler = on_toggle_scheduler
        self.on_toggle_mute = on_toggle_mute
        self.on_exit = on_exit
        self.available = False
        self.paused = False
        self.muted = False
        self.critical = False
        self._icon: Any | None = None
        self._last_status: tuple[str, bool, bool, bool] | None = None
        self._glib_context: Any | None = None
        self._schedule: Scheduler | None = None
        self._pump_active = False
        self._pump_error_logged = False
        self._update_error_logged = False

    def start(
        self,
        *,
        ready_timeout: float = READY_TIMEOUT_S,
        schedule: Scheduler | None = None,
    ) -> bool:
        """Tepsi simgesini kurar; yalnız simge gerçekten hazırsa True döner.

        ``schedule`` (uygulamada ``root.after``) verilirse GTK/AppIndicator
        arka uçlarında GLib varsayılan bağlamı Tk ana iş parçacığında
        ``PUMP_INTERVAL_MS`` aralıkla pompalanır; GTK nesneleri ana iş
        parçacığında kalır. Verilmezse (öz-test) çağıran ``pump()``'ı kendisi
        çağırır. GLib arka ucunda ``gi`` içe aktarılamazsa tepsi kullanılmaz.
        """
        icon: Any | None = None
        glib: Any | None = None
        try:
            import pystray

            if _is_glib_backend(pystray.Icon):
                # GLib döngüsü olmadan AppIndicator/GTK simgesi kaydolmaz;
                # "kullanılabilir" görünen ama görünmeyen bir tepsi yerine
                # tepsisiz yol seçilir.
                from gi.repository import GLib

                glib = GLib

            menu = pystray.Menu(
                pystray.MenuItem("Pencereyi aç", self._show, default=True),
                pystray.MenuItem("Ders zilini çal", self._lesson),
                pystray.MenuItem("Çalan sesi durdur", self._stop_audio),
                pystray.MenuItem("Sonraki zili 5 dk ertele", self._defer),
                pystray.MenuItem(self._toggle_text, self._toggle),
                pystray.MenuItem(self._mute_text, self._toggle_mute),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Uygulamayı kapat", self._exit),
            )
            icon = _ready_aware_icon_class(pystray.Icon)(
                "okul-zili",
                self._render_icon(),
                "Okul Zili başlatılıyor…",
                menu,
            )
            icon.run_detached()
            if not icon.okul_wait_ready(ready_timeout):
                _report(f"{ready_timeout:.0f} sn içinde hazır olmadı; tepsi kullanılmıyor")
                self._discard_icon(icon)
                return False
            # pystray'in kurulum iş parçacığının yaptığı iş (bkz. _start_setup).
            icon.visible = True
        except Exception as exc:
            _report("başlatılamadı", exc)
            self._discard_icon(icon)
            return False
        self._icon = icon
        self.available = True
        if glib is not None:
            try:
                self._glib_context = glib.MainContext.default()
            except Exception as exc:
                _report("GLib bağlamı alınamadı", exc)
                self.stop()
                return False
            # Simgeyi gösteren kuyruk girdileri hemen işlensin.
            self.pump()
            if schedule is not None:
                self._schedule = schedule
                self._pump_active = True
                self._schedule_pump()
        return True

    def pump(self) -> None:
        """GLib varsayılan bağlamındaki bekleyen olayları bloklamadan işler.

        Yalnız GTK/AppIndicator arka uçlarında etkilidir; diğerlerinde ve tepsi
        kapalıyken hiçbir şey yapmaz. Hatalar yutulur, bir kez günlüğe yazılır.
        """
        context = self._glib_context
        if context is None:
            return
        try:
            for _ in range(_PUMP_MAX_EVENTS):
                if not context.iteration(False):
                    break
        except Exception as exc:
            if not self._pump_error_logged:
                self._pump_error_logged = True
                _report("GLib döngüsü işletilemedi", exc)

    def _pump_tick(self) -> None:
        if not self._pump_active:
            return
        self.pump()
        self._schedule_pump()

    def _schedule_pump(self) -> None:
        schedule = self._schedule
        if not self._pump_active or schedule is None:
            return
        try:
            schedule(PUMP_INTERVAL_MS, self._pump_tick)
        except Exception:
            # Pencere kapatılırken (Tk yok edilmiş) pompa uygulamayla biter.
            self._pump_active = False

    def _discard_icon(self, icon: Any | None) -> None:
        self._icon = None
        self.available = False
        if icon is None:
            return
        try:
            # Hazır olmamış simgede etkisizdir; geç hazır olursa simge
            # _mark_ready içinde kendini kapatır.
            icon.stop()
        except Exception:
            logging.getLogger("okul_zili").debug(
                "Hazır olmayan tepsi simgesi durdurulamadı.", exc_info=True
            )

    def update_status(
        self, title: str, *, critical: bool, paused: bool, muted: bool = False
    ) -> None:
        self.critical = critical
        self.paused = paused
        self.muted = muted
        if not self.available or self._icon is None:
            return
        status = (title[:127], critical, paused, muted)
        if status == self._last_status:
            return
        try:
            self._icon.title = status[0]
            self._icon.icon = self._render_icon()
            self._icon.update_menu()
            self._last_status = status
            self._update_error_logged = False
        except Exception as exc:
            # Durum saniyede bir yenilenir; süren arızanın yalnız ilki yazılır.
            if not self._update_error_logged:
                self._update_error_logged = True
                _report("durumu güncellenemedi", exc)

    def notify(self, message: str, title: str = "Okul Zili") -> None:
        if not self.available or self._icon is None:
            return
        try:
            self._icon.notify(message, title)
        except Exception as exc:
            _report("bildirimi gösterilemedi", exc)

    def stop(self) -> None:
        icon, self._icon = self._icon, None
        self.available = False
        self._last_status = None
        self._pump_active = False
        self._schedule = None
        if icon is not None:
            try:
                icon.stop()
            except Exception as exc:
                _report("kapatılamadı", exc)
        # GTK'da durdurma da GLib kuyruğundan geçer; son bir tur işlenir.
        self.pump()
        self._glib_context = None

    def _toggle_text(self, item: object) -> str:
        return "Zilleri sürdür" if self.paused else "Zilleri duraklat"

    def _mute_text(self, item: object) -> str:
        return "Bugünkü sessize almayı kaldır" if self.muted else "Bugün zil çalma"

    def _show(self, icon: object, item: object) -> None:
        self.on_show()

    def _lesson(self, icon: object, item: object) -> None:
        self.on_lesson_bell()

    def _stop_audio(self, icon: object, item: object) -> None:
        self.on_stop_audio()

    def _defer(self, icon: object, item: object) -> None:
        self.on_defer()

    def _toggle(self, icon: object, item: object) -> None:
        self.on_toggle_scheduler()

    def _toggle_mute(self, icon: object, item: object) -> None:
        self.on_toggle_mute()

    def _exit(self, icon: object, item: object) -> None:
        self.on_exit()

    def _render_icon(self) -> Any:
        from PIL import ImageDraw

        from .branding import load_brand_image

        background = "#b91c1c" if self.critical else ("#64748b" if self.paused else "#0e7490")
        image = load_brand_image(64)
        draw = ImageDraw.Draw(image)
        draw.ellipse((43, 43, 62, 62), fill="#F4FAFA")
        draw.ellipse((46, 46, 59, 59), fill=background)
        if self.critical:
            draw.rectangle((51, 48, 54, 54), fill="#fde047")
            draw.ellipse((51, 56, 54, 59), fill="#fde047")
        return image
