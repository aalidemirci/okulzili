from __future__ import annotations

from collections import deque
from dataclasses import replace
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import tkinter as tk
import traceback
import webbrowser
import customtkinter as ctk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from . import __version__, autostart, firewall
from .alerts import READY_TEXT, AlertLedger
from .audit_trail import AuditExportError, AuditTrail, attach_audit_trail
from .auth import AuthRepository, LoginThrottle, ROLE_LABELS, is_action_allowed
from .academic_defaults import academic_calendar_template
from .audio import MAX_MUSIC_DURATION_SECONDS, PlatformAudioBackend, PlaybackManager
from .backup import BackupError, export_bundle, import_bundle
from .branding import apply_process_identity, apply_window_icon, load_brand_image
from .calendar_engine import CalendarEngine
from .ceremonies import CEREMONY_SCENARIOS, ceremony_events
from .config import ConfigError, ConfigRepository
from .defaults import (
    apply_general_settings,
    build_dual_sessions,
    build_school_config,
    copy_schedule_to_days,
    generate_from_day_schedule,
    repair_session_overlap,
    reset_weekly_schedule,
)
from .domain import AcademicCalendar, DateRange, DateRule, DaySchedule, EventSpec, EventType, ExceptionKind, SchoolConfig, SessionSchedule, sort_specs
from .event_log import configure_logging, export_masked_log, log_event
from .instance import SingleInstanceLock
from .panel_control import (
    ALARM_GLOBAL,
    ALARM_MESSAGES,
    ALARM_SUSTAINED,
    ALARM_SUSTAINED_CLIENT,
    CLIENT_ALARM_MESSAGE,
    PanelController,
    badge_text,
    panel_address,
    remote_login_message,
)
from .paths import user_data_dir
from .pilot_log import analyze_files, format_report
from .preflight import CheckResult, PreflightService, firewall_check, panel_check
from .recess_music import RecessMusicManager
from .scheduler import BellScheduler, RunState, SchedulerNotice
from .services import LOCAL_ORIGIN, Actor, BellService
from .sound_assets import ensure_generated_sounds, restore_bundled_sound, restore_generated_sound
from .time_check import check_time
from .update_check import DOWNLOAD_PAGE, ReleaseInfo, UpdateCheckError, UpdateState, fetch_latest
from .sound_catalog import SOUND_BY_ID, SOUND_DEFINITIONS, download_official_sound, import_audio_file
from .tray import CLOSE_HIDE, TrayController, close_button_action
from .ui_theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_INK,
    ACCENT_STRONG,
    BORDER,
    CANVAS,
    CRITICAL,
    CRITICAL_BG,
    CRITICAL_TEXT,
    DANGER,
    DANGER_HOVER,
    DISPLAY_FONT_FAMILY,
    HOVER,
    INFO_BG,
    INFO_TEXT,
    INK,
    INK_SUBTLE,
    INPUT,
    MONO_FONT_FAMILY,
    MUTED,
    NAV_BG,
    NAV_HOVER,
    NAV_MUTED,
    NAV_TEXT,
    ROW_ALT,
    SUCCESS,
    SUCCESS_BG,
    SURFACE,
    SURFACE_ALT,
    UI_FONT_FAMILY,
    WARNING,
    WARNING_BG,
    WARNING_TEXT,
    display_font,
    filter_log_records,
    format_countdown,
    load_appearance,
    mono_font,
    operational_banner,
    resolve,
    save_appearance,
    ui_font,
)



from .dialogs import (
    DUAL_SESSION_NAMES,
    EDUCATION_MODES,
    EVENT_LABELS,
    EVENT_TYPES_BY_LABEL,
    MODE_DUAL,
    MODE_FULL_DAY,
    MONTHS,
    RULE_LABELS,
    RULES_BY_LABEL,
    SESSION_ID_BY_NAME,
    SESSION_LABELS,
    SESSION_NAME_AFTERNOON,
    SESSION_NAME_FULL_DAY,
    SESSION_NAME_MORNING,
    SESSIONS_BY_LABEL,
    TEAL,
    TEAL_HOVER,
    WEEKDAY_SHORT,
    WEEKDAYS,
    AcademicCalendarDialog,
    CeremonyDialog,
    CopyScheduleDialog,
    ExamDialog,
    EventEditor,
    ExtraEventsDialog,
    InitialSetupDialog,
    LessonTimesDialog,
    LoginDialog,
    PanelSettingsDialog,
    PinDialog,
    ProfileManager,
    RuleEditor,
    SafeModalToplevel,
    ScheduleResetDialog,
    SettingsDialog,
    SoundTestDialog,
    _dialog_card,
    _dialog_title,
    _parse_turkish_date,
    _primary_button,
    _secondary_button,
)

# Ön kontrol arka planda bu aralıkla yenilenir (7.5).
PREFLIGHT_REFRESH_MS = 5 * 60 * 1000

# İşçi iş parçacıklarının arayüze bıraktığı çağrılar bu aralıkla boşaltılır (9.7).
UI_CALL_POLL_MS = 50


class UiCallQueue:
    """İşçi iş parçacıklarından arayüz iş parçacığına çağrı aktarır (U9).

    Tk, ana döngü dönmezken (açılıştaki giriş penceresi ``wait_window`` ile
    beklenirken) başka iş parçacığından yapılan ``root.after`` çağrısına
    ``RuntimeError('main thread is not in main loop')`` verir; çağrı kaybolur.
    İşçiler bu yüzden Tk'ye hiç dokunmaz: ``post`` çağrıyı iş parçacığı
    güvenli kuyruğa koyar ve asla istisna fırlatmaz; arayüz iş parçacığı
    ``drain`` ile kuyruğu kendi döngüsünden boşaltır. Tk'den bağımsızdır.
    """

    def __init__(self) -> None:
        self._calls: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()

    def post(self, callback: Callable[[], None]) -> None:
        self._calls.put(callback)

    def pending(self) -> int:
        return self._calls.qsize()

    def drain(self, dispatch: Callable[[Callable[[], None]], object]) -> int:
        """Bekleyen çağrıları sırayla ``dispatch``'e verir; verilen sayıyı döndürür.

        ``dispatch`` hatası (ör. pencere kapanırken ``TclError``) yalnız o
        çağrıyı düşürür; kalanlar yine aktarılır.
        """
        count = 0
        while True:
            try:
                callback = self._calls.get_nowait()
            except queue.Empty:
                return count
            try:
                dispatch(callback)
                count += 1
            except Exception:
                continue

DEVELOPER_NAME = "Ahmet Ali DEMİRCİ"
DEVELOPER_EMAIL = "aalidemirci@gmail.com"
LICENSE_NAME = "PolyForm Noncommercial License 1.0.0"
LICENSE_URL = "https://polyformproject.org/licenses/noncommercial/1.0.0"

def _weekday_summary(weekdays: tuple[int, ...]) -> str:
    """Hafta günlerini kısa yazar: (0..4) → "Pzt–Cum", (0, 2) → "Pzt, Çar"."""
    days = sorted(set(weekdays))
    if len(days) > 2 and days == list(range(days[0], days[-1] + 1)):
        return f"{WEEKDAY_SHORT[days[0]]}–{WEEKDAY_SHORT[days[-1]]}"
    return ", ".join(WEEKDAY_SHORT[day] for day in days) or "—"


LOG_LEVEL_LABELS = {"bilgi": "Bilgi", "uyarı": "Uyarı", "kritik": "KRİTİK"}
# Olay günlüğü ekranı personel içindir: kayıt dosyası (ve dışa aktarım) teknik
# kodları korur, ekranda Türkçe adları gösterilir.
LOG_EVENT_LABELS = {
    "zil_sonucu": "Zil",
    "uygulama_acildi": "Uygulama açıldı",
    "uygulama_kapatildi": "Uygulama kapatıldı",
    "sistem_tepsisi": "Sistem tepsisi",
    "pencere_tepsiye_alindi": "Pencere tepsiye alındı",
    "profil_degisti": "Profil değişti",
    "oturum_kilitlendi": "Oturum kilitlendi",
    "yetkisiz_eylem_engellendi": "Yetkisiz işlem engellendi",
    "yapilandirma_kaydedildi": "Ayarlar kaydedildi",
    "yapilandirma_kurtarildi": "Ayarlar yedekten kurtarıldı",
    "profil_dosyasi_kurtarildi": "Profil dosyası kurtarıldı",
    "yedek_olusturuldu": "Yedek oluşturuldu",
    "yedek_geri_yuklendi": "Yedek geri yüklendi",
    "ses_degistirildi": "Ses değiştirildi",
    "ses_durduruldu": "Ses durduruldu",
    "ses_uretim_hatasi": "Ses üretim hatası",
    "ses_duzeyi_onbellegi": "Ses düzeyi önbelleği",
    "uretilen_ses_geri_yuklendi": "Ses varsayılana döndürüldü",
    "meb_paket_sesi_geri_yuklendi": "Paket sesi geri yüklendi",
    "meb_sesi_indirilemedi": "MEB sesi indirilemedi",
    "zamanlayici_durumu": "Zamanlayıcı durumu",
    "gunluk_sessize_alma": "Bugün zil çalma",
    "saat_dogrulama": "Saat doğrulama",
    "on_kontrol_hatasi": "Sistem kontrolü hatası",
    "arayuz_temasi": "Arayüz teması",
    "arayuz_hatasi": "Arayüz hatası",
    "otomatik_baslatma_onarimi": "Otomatik başlatma onarımı",
    "guncelleme_denetimi": "Güncelleme denetimi",
    "eylem": "Eylem kaydı",
    "panel_ayari": "Yerel panel ayarı",
    "panel_risk_onayi": "Ağ erişimi risk bilgilendirmesi onaylandı",
    "panel_parolasi_degisti": "Panel parolası değişti",
    "panel_baslatildi": "Yerel panel başlatıldı",
    "panel_durduruldu": "Yerel panel durduruldu",
    "panel_baslatilamadi": "Yerel panel başlatılamadı",
    "panel_giris": "Panel girişi",
    "panel_cikis": "Panel çıkışı",
    "panel_giris_kilidi": "Panel giriş kilidi",
    "panel_giris_uyarisi": "Panelde art arda hatalı giriş",
    "panel_giris_kilidi_sifirlandi": "Panel giriş kilidi sıfırlandı",
    "panel_istek_reddi": "Panel isteği reddedildi",
    "panel_baglanti_reddi": "Panel bağlantısı reddedildi",
    "panel_ses_reddi": "Panelden çalınamayan ses istendi",
    "panel_isleyici_hatasi": "Panel işleyici hatası",
    "panel_durum_hatasi": "Panel durum hatası",
    "panel_eylem_hatasi": "Panel eylem hatası",
    "panel_gunluk_bastirildi": "Panel günlük kayıtları seyreltildi",
    "panel_baslatma_hatasi": "Yerel panel başlatma hatası",
    "panel_durdurma_hatasi": "Yerel panel durdurma hatası",
    "panel_guvenlik_duvari": "Panel güvenlik duvarı kuralı",
    "guvenlik_duvari_komutu": "Güvenlik duvarı komutu",
    "panel_denetim_izi_aktarildi": "Denetim izi dışa aktarıldı",
    "eylem_hatasi": "Eylem hatası",
    "bilinmeyen_ses_reddedildi": "Tanımsız ses reddedildi",
    "zil_ertelendi": "Zil ertelendi",
    "zil_erteleme_reddedildi": "Zil erteleme reddedildi",
    "zil_programi_sifirlandi": "Zil programı sıfırlandı",
    "zamanlayici_hatasi": "Zamanlayıcı hatası",
    "zamanlayici_toparlandi": "Zamanlayıcı toparlandı",
    "teneffus_muzigi_basladi": "Teneffüs müziği başladı",
    "teneffus_muzigi_baslatilamadi": "Teneffüs müziği başlatılamadı",
    "kritik_uyarilar_onaylandi": "Kritik uyarılar onaylandı",
    "bildirim_kuyrugu_doldu": "Bildirim kuyruğu doldu",
}

# Denetim izi (``eylem`` kaydı) ve panel kayıtlarındaki kısa kodların ekrandaki
# Türkçe karşılıkları. Kayıt dosyası kodları korur; ekranda bunlar gösterilir.
LOG_ACTION_LABELS = {
    "zil_cal": "Zil çal",
    "dizi_cal": "Ses dizisi çal",
    "ses_durdur": "Sesi durdur",
    "bugun_sustur": "Bugün zil çalma",
    "duraklat": "Zilleri duraklat/sürdür",
    "ertele": "Sonraki zili ertele",
}
LOG_RESULT_LABELS = {
    "tamam": "tamam",
    "yetki_yok": "yetki yok",
    "mesgul": "meşgul",
    "reddedildi": "reddedildi",
    "onay_gerekli": "onay gerekli",
    "bilinmeyen_ses": "tanımsız ses",
    "gecersiz": "geçersiz istek",
    "calan_yok": "çalan ses yok",
    "olay_yok": "yaklaşan zil yok",
    "hata": "hata",
    "hatali": "parola hatalı",
    "bekle": "bekleme süresinde (parola denenmedi)",
    "kilitli": "giriş kilitli (parola denenmedi)",
    "degisti": "parola/ayar değişti, oturum açılmadı",
    # Yayın kapısı (K10): panelden zil çalma reddedildi.
    "kapi_sessiz": "reddedildi: bugün zil çalma açık",
    "kapi_sinav": "reddedildi: sınav sürüyor",
    "kapi_korunan_yayin": "reddedildi: tören/tatbikat/anons yayını sürüyor",
    "kapi_saat_disi": "reddedildi: okul saati dışı",
}
LOG_SCOPE_LABELS = {
    "bu_bilgisayar": "yalnız bu bilgisayar",
    "liste": "yalnız listedeki adresler",
    "yerel_ag": "yerel ağdaki tüm cihazlar",
}
# Bağlantı retlerinin ``ayrinti`` kodları (panel sunucusu yazar).
LOG_DETAIL_LABELS = {
    "ag_disi": "okul ağı dışından",
    "liste_disi": "izin listesinde yok",
    "kapsam": "panel ağa açık değil",
    "dinleyici": "yanlış dinleyici",
    "adres_gecersiz": "geçersiz adres",
    "adres_basi": "adres başına bağlantı sınırı",
    "ag_toplami": "ağ bağlantı sınırı",
    "toplam": "toplam bağlantı sınırı",
    # Ağ dinleyicisinin açılamama kodları (``remote_panel.NETWORK_*``). Metinler
    # bağlamdan bağımsızdır: satırda "ağ dinleyicisi" zaten ayrıca yazılır.
    "adres_yok": "seçili ağ adresi bu bilgisayarda yok",
    "kapi_kullanimda": "kapı kullanımda",
    "hata": "beklenmeyen hata",
}
LOG_FIREWALL_ACTION_LABELS = {"kur": "kuralı kur", "kaldir": "kuralı kaldır"}
LOG_FIREWALL_STATE_LABELS = {
    "istendi": "yönetici izni istendi",
    "yapilamadi": "yapılamadı",
    "var": "kural yazıldı",
    "yok": "kural kaldırıldı",
}
LOG_ROLE_LABELS = {"yonetici": "yönetici", "nobetci": "nöbetçi", "goruntuleme": "görüntüleme"}
LOG_REASON_LABELS = {
    "adres": "izinsiz adres",
    "sinir": "bağlantı sınırı",
    "host": "geçersiz Host başlığı",
    "yontem": "desteklenmeyen yöntem",
    "yol": "bilinmeyen adres",
    "kaynak": "başka kaynaktan istek",
    "belirtec": "geçersiz belirteç",
    "icerik_turu": "geçersiz içerik türü",
    "kapali": "panel kapalı",
    "satir": "bozuk istek satırı",
    "baslik": "bozuk başlık",
    "baslik_sayisi": "çok fazla başlık",
    "baslik_boyutu": "başlıklar çok büyük",
    "govde": "bozuk gövde",
    "govde_boyutu": "gövde çok büyük",
    "uzunluk": "geçersiz uzunluk",
    "uzunluk_yok": "uzunluk belirtilmemiş",
    "aktarim_kodlamasi": "desteklenmeyen aktarım kodlaması",
    "hedef": "geçersiz hedef",
    "kapi": "geçersiz kapı",
    "kapi_kullanimda": "kapı kullanımda",
    "dosya": "panel dosyaları okunamadı",
    "soket": "soket hatası",
    "adres_yok": "seçili ağ adresi bu bilgisayarda yok",
    "is_parcacigi": "iş parçacığı başlatılamadı",
    "guvenlik_duvari": "güvenlik duvarı kuralı yok ya da uygun değil",
    "bilinmiyor": "bilinmeyen neden",
}


def _log_text(table: dict[str, str], value: object) -> str:
    text = str(value)
    return table.get(text, text.replace("_", " "))


def _sound_label(value: object) -> str:
    sound = SOUND_BY_ID.get(str(value))
    return sound.label if sound is not None else ""


def _audit_detail(item: dict[str, object]) -> str:
    """``eylem`` kaydı: kim (rol, nereden) — ne — hangi ses — sonuç."""
    who = str(item.get("aktor") or "bilinmiyor")
    origin = [
        _log_text(LOG_ROLE_LABELS, value) if key == "rol" else str(value)
        for key, value in (("rol", item.get("rol")), ("kaynak", item.get("kaynak")))
        if value
    ]
    if origin:
        who += f" ({', '.join(origin)})"
    parts = [_log_text(LOG_ACTION_LABELS, item.get("eylem") or "bilinmeyen eylem")]
    sound = _sound_label(item.get("ses"))
    if sound:
        parts.append(sound)
    parts.append(_log_text(LOG_RESULT_LABELS, item.get("sonuc") or "bilinmiyor"))
    return f"{who}: " + " — ".join(parts)


def _panel_detail(code: str, item: dict[str, object]) -> str:
    """Panel kayıtlarının (giriş, çıkış, retler, ayar) ekrandaki ayrıntısı."""
    parts: list[str] = []
    if code == "panel_giris" and item.get("sonuc"):
        parts.append(_log_text(LOG_RESULT_LABELS, item["sonuc"]))
    if code == "panel_ses_reddi":
        parts.append(_sound_label(item.get("ses")) or "tanımsız ses")
    if code == "panel_ayari":
        if isinstance(item.get("etkin"), bool):
            parts.append("açık" if item["etkin"] else "kapalı")
        if item.get("kapi"):
            parts.append(f"kapı {item['kapi']}")
        # Faz 11: erişim kapsamı, ağ adresi, izin listesi, risk onayı, oturumlar.
        if item.get("kapsam"):
            parts.append(f"kapsam: {_log_text(LOG_SCOPE_LABELS, item['kapsam'])}")
        if item.get("etkin_kapsam") and item.get("etkin_kapsam") != item.get("kapsam"):
            parts.append(f"uygulanan: {_log_text(LOG_SCOPE_LABELS, item['etkin_kapsam'])}")
        if item.get("adres"):
            parts.append(f"ağ adresi {item['adres']}")
        if item.get("liste_sayisi"):
            parts.append(f"izin listesi {item['liste_sayisi']} satır")
        if "kapatilan_oturum" in item:
            parts.append(f"{item['kapatilan_oturum']} oturum kapatıldı")
    elif code == "panel_risk_onayi":
        if item.get("surum"):
            parts.append(f"metin sürümü {item['surum']}")
        if item.get("kapsam"):
            parts.append(f"kapsam: {_log_text(LOG_SCOPE_LABELS, item['kapsam'])}")
    elif code == "panel_guvenlik_duvari":
        parts.append(_log_text(LOG_FIREWALL_ACTION_LABELS, item.get("eylem") or "bilinmeyen işlem"))
        if item.get("kapi"):
            parts.append(f"kapı {item['kapi']}")
        if item.get("durum"):
            parts.append(_log_text(LOG_FIREWALL_STATE_LABELS, item["durum"]))
    elif item.get("kapi"):
        parts.append(f"kapı {item['kapi']}")
    if item.get("dinleyici") == "ag":
        parts.append("ağ dinleyicisi")
    if item.get("neden"):
        parts.append(_log_text(LOG_REASON_LABELS, item["neden"]))
    if item.get("ayrinti") and item.get("ayrinti") != item.get("neden"):
        # ``neden`` ile aynı kod (ör. kapi_kullanimda) ikinci kez yazılmaz.
        parts.append(_log_text(LOG_DETAIL_LABELS, item["ayrinti"]))
    if code == "panel_giris_kilidi" and item.get("tur"):
        parts.append(_log_text(_AUDIT_DETAIL_VALUE_LABELS["tur"], item["tur"]))
    if code == "panel_istek_reddi" and item.get("durum"):
        parts.append(f"HTTP {item['durum']}")
    if item.get("adet"):
        parts.append(f"{item['adet']} kayıt yazılmadı")
    if item.get("hata"):
        parts.append(str(item["hata"]))
    if item.get("kaynak"):
        parts.append(str(item["kaynak"]))
    return " — ".join(parts)


def format_log_line(item: dict[str, object]) -> str:
    """Bir JSONL günlük kaydını ekranda okunur tek satıra çevirir."""
    stamp = str(item.get("zaman", ""))
    try:
        stamp = datetime.fromisoformat(stamp).strftime("%d.%m.%Y %H:%M:%S")
    except ValueError:
        pass
    level = str(item.get("seviye", ""))
    code = str(item.get("olay", ""))
    title = LOG_EVENT_LABELS.get(code, code.replace("_", " ").capitalize())
    if code == "eylem":
        detail = _audit_detail(item)
    elif code.startswith("panel_"):
        detail = _panel_detail(code, item)
    else:
        parts = [str(value) for value in (item.get("olay_adi"), item.get("mesaj") or item.get("hata")) if value]
        if code == "eylem_hatasi" and item.get("eylem"):
            parts.insert(0, _log_text(LOG_ACTION_LABELS, item["eylem"]))
        if not parts and item.get("durum"):
            parts.append(str(item["durum"]).replace("_", " "))
        detail = " — ".join(parts)
    line = f"{stamp}  ·  {LOG_LEVEL_LABELS.get(level, level.capitalize())}  ·  {title}"
    return f"{line}: {detail}" if detail else line


# Denetim izinin ``ayrinti`` alanındaki ``anahtar=değer`` parçalarının Türkçe adları.
AUDIT_DETAIL_KEY_LABELS = {
    "neden": "neden",
    "tur": "tür",
    "durum": "durum",
    "etkin": "panel",
    "kapi": "kapı",
    "kapsam": "kapsam",
    "etkin_kapsam": "uygulanan kapsam",
    "liste_sayisi": "izin listesi satırı",
    "adres": "ağ adresi",
    "surum": "metin sürümü",
    "kapatilan_oturum": "kapatılan oturum",
    "dinleyici": "dinleyici",
    "adet": "yazılmayan kayıt",
    "kova": "kayıt türü",
    "hata": "hata",
    "tekrar": "aynı kayıt bu kadar kez daha yinelendi (ayrıca yazılmadı)",
}
_AUDIT_DETAIL_VALUE_LABELS: dict[str, dict[str, str]] = {
    "neden": LOG_REASON_LABELS,
    "kapsam": LOG_SCOPE_LABELS,
    "etkin_kapsam": LOG_SCOPE_LABELS,
    "etkin": {"evet": "açık", "hayir": "kapalı"},
    "dinleyici": {"ag": "ağ", "yerel": "bu bilgisayar"},
    "kova": {"gurultu": "reddedilen istekler", "guvenlik": "reddedilen girişler", "oturum": "oturum retleri"},
    # ``panel_giris_kilidi`` türü (panel_control.ALARM_SUSTAINED*; iletileri ALARM_MESSAGES'ta).
    "tur": {
        "surekli": "24 saatlik deneme sınırı aşıldı (ağ kilidi: birden çok ağ cihazı)",
        "surekli_adres": "24 saatlik deneme sınırı aşıldı (tek cihazın kendi kilidi)",
    },
    # Güvenlik duvarı işleminin durumu; HTTP durum kodları (421…) olduğu gibi geçer.
    "durum": LOG_FIREWALL_STATE_LABELS,
}


def _audit_detail_text(value: object) -> str:
    """``neden=host,durum=421`` gibi ayrıntı kodunu okunur Türkçe metne çevirir."""
    text = str(value or "")
    if not text:
        return ""
    if "=" not in text:
        return _log_text(LOG_DETAIL_LABELS, text)
    parts: list[str] = []
    for chunk in text.split(","):
        key, separator, item = chunk.partition("=")
        if not separator:
            parts.append(_log_text(LOG_DETAIL_LABELS, chunk))
            continue
        label = AUDIT_DETAIL_KEY_LABELS.get(key, key.replace("_", " "))
        shown = _AUDIT_DETAIL_VALUE_LABELS.get(key, {}).get(item, item)
        parts.append(f"{label}: {shown}")
    return "; ".join(parts)


def audit_export_row(entry: object) -> dict[str, str]:
    """Denetim izi dışa aktarım satırındaki iç kodları Türkçe karşılıklarına çevirir.

    Dosya kodları korur (``zil_cal``, ``kapi_saat_disi``…); yöneticinin Excel'de
    açtığı dışa aktarımda olay, rol, eylem, ses, sonuç ve ayrıntı sütunları
    ekrandaki olay günlüğüyle aynı sözlüklerden Türkçe yazılır. Saf işlevdir;
    zaman ve adres alanlarına dokunmaz (adresler zaten maskelenmiştir).
    """
    if not isinstance(entry, dict):
        return {}
    shown = {str(key): str(value) for key, value in entry.items()}
    code = shown.get("olay", "")
    if code:
        shown["olay"] = LOG_EVENT_LABELS.get(code, code.replace("_", " ").capitalize())
    if shown.get("rol"):
        shown["rol"] = _log_text(LOG_ROLE_LABELS, shown["rol"])
    if shown.get("kaynak") == "yerel":
        shown["kaynak"] = "zil bilgisayarının penceresi"
    if shown.get("eylem"):
        # Güvenlik duvarı kaydının eylemi (kur/kaldir) kendi sözlüğünden çevrilir.
        actions = LOG_FIREWALL_ACTION_LABELS if code == "panel_guvenlik_duvari" else LOG_ACTION_LABELS
        shown["eylem"] = _log_text(actions, shown["eylem"])
    if shown.get("ses"):
        shown["ses"] = _sound_label(shown["ses"]) or shown["ses"]
    if shown.get("sonuc"):
        shown["sonuc"] = _log_text(LOG_RESULT_LABELS, shown["sonuc"])
    if shown.get("ayrinti"):
        shown["ayrinti"] = _audit_detail_text(shown["ayrinti"])
    return shown


def format_remote_action(entry: object) -> str:
    """Ana penceredeki "son uzak eylem" satırı (K8): SONUÇ, ne, kim, nereden, ne zaman.

    ``entry`` denetim izinin ``last_remote_action()`` kaydıdır; yoksa (``None``)
    panelden henüz işlem yapılmadığı yazılır. Sonuç ve eylem başa yazılır: dar
    pencerede satırın sonu sığmasa da en önemli bilgi görünür. Saf işlevdir.
    """
    if not isinstance(entry, dict) or not entry:
        return "Son uzak eylem: panelden henüz işlem yapılmadı."
    stamp = str(entry.get("zaman", ""))
    try:
        stamp = datetime.fromisoformat(stamp).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        stamp = stamp or "zamanı bilinmiyor"
    origin = str(entry.get("kaynak") or "bilinmeyen adres")
    if origin.startswith("127.") or origin in ("::1", "localhost"):
        origin = "bu bilgisayarın tarayıcısı"
    who = str(entry.get("aktor") or "panel")
    role = entry.get("rol")
    who += f" ({_log_text(LOG_ROLE_LABELS, role)}, {origin})" if role else f" ({origin})"
    parts = [_log_text(LOG_ACTION_LABELS, entry.get("eylem") or "bilinmeyen eylem")]
    sound = _sound_label(entry.get("ses"))
    if sound:
        parts.append(sound)
    parts.append(_log_text(LOG_RESULT_LABELS, entry.get("sonuc") or "bilinmiyor"))
    return "Son uzak eylem: " + " — ".join(parts) + f" · {who} · {stamp}"


def firewall_cli(argv: list[str]) -> int | None:
    """``--guvenlik-duvari-kur <kapı>`` / ``--guvenlik-duvari-kaldir`` bayraklarını işler.

    Bayrak yoksa ``None`` döner (uygulama olağan açılır). Varsa pencere
    açılmadan kural yazılır/silinir ve çıkış kodu döner (``firewall.EXIT_*``:
    0 başarılı, 15 başarısız, 16 geçersiz kapı, 17 bu işletim sisteminde
    desteklenmiyor). İki bayrak birlikte verilirse komut satırında ÖNCE geleni
    geçerlidir. Arayüz bu komutu yükseltilmiş (UAC) alt süreç olarak başlatır.
    """
    positions = {
        flag: argv.index(flag)
        for flag in (firewall.INSTALL_FLAG, firewall.REMOVE_FLAG)
        if flag in argv
    }
    if not positions:
        return None
    flag = min(positions, key=positions.__getitem__)
    if flag == firewall.REMOVE_FLAG:
        return firewall.cli_remove()
    return firewall.cli_install(argv[positions[flag] + 1 :][:1])


def _read_primary_license() -> str:
    candidates = (
        Path(__file__).resolve().parents[2] / "LICENSE",
        Path(__file__).resolve().parents[1] / "LICENSE",
        Path(sys.executable).resolve().parent / "_internal" / "LICENSE",
        Path("/usr/share/doc/okul-zili/LICENSE"),
    )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        except OSError:
            continue
    return f"{LICENSE_NAME}\n\n{LICENSE_URL}"

class OkulZiliApp:
    def __init__(self, root: tk.Tk, data_dir: Path | None = None, role: str = "yonetici", auth: AuthRepository | None = None) -> None:
        self.root = root
        self.role = role
        self.data_dir = data_dir or user_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            ensure_generated_sounds(self.data_dir)
            generated_sound_error: str | None = None
        except Exception as exc:
            # Türetilmiş sesler üretilemese de zil motoru açılmalı; eksik
            # dosya çalma anında yedek biple telafi edilir.
            generated_sound_error = str(exc)
        self.repo = ConfigRepository(self.data_dir / "ayarlar.json")
        self.auth = auth or AuthRepository(self.data_dir / "profiller.json")
        self.logger = configure_logging(self.data_dir / "gunlukler" / "okul-zili.jsonl")
        # Ayrı denetim izi (K9): hizmet katmanının ``eylem`` kayıtları ile panelin
        # ``panel_*`` kayıtları (giriş, çıkış, ret, ayar, onay, güvenlik duvarı)
        # olay günlüğüne ek olarak bu dosyaya da düşer. configure_logging'den
        # SONRA bağlanır (o işlev tanımadığı işleyicileri söker).
        self.audit = AuditTrail(self.data_dir, on_warning=self._audit_trail_warning)
        attach_audit_trail(self.logger, self.audit)
        try:
            self.config = self.repo.load()
        except ConfigError as exc:
            messagebox.showerror("Yapılandırma hatası", f"{exc}\nVarsayılan ayarlar açılıyor.")
            from .defaults import default_config

            self.config = default_config()
        self.backend = PlatformAudioBackend()
        self.playback = PlaybackManager(self.backend, cache_dir=self.data_dir / "onbellek" / "zil-seviye")
        self.recess_music = RecessMusicManager(self.data_dir / "onbellek" / "teneffus-muzigi")
        self.engine = CalendarEngine(self.config)
        self.notice_queue: queue.Queue[SchedulerNotice] = queue.Queue(maxsize=500)
        self._ui_calls = UiCallQueue()
        self._dropped_notice_count = 0
        self.alerts = AlertLedger()
        self._last_alerts: list[CheckResult] = []
        self._last_ui_error_at: datetime | None = None
        self._preflight_after_id: str | None = None
        self._preflight_refresh_running = False
        if self.repo.recovery_note:
            log_event(self.logger, "yapilandirma_kurtarildi", level="kritik", mesaj=self.repo.recovery_note)
            self._enqueue_notice(SchedulerNotice("kritik", self.repo.recovery_note))
        if self.auth.recovery_note:
            log_event(self.logger, "profil_dosyasi_kurtarildi", level="kritik", mesaj=self.auth.recovery_note)
            self._enqueue_notice(SchedulerNotice("kritik", self.auth.recovery_note))
        if generated_sound_error:
            log_event(self.logger, "ses_uretim_hatasi", level="kritik", mesaj=generated_sound_error)
            self._enqueue_notice(
                SchedulerNotice(
                    "kritik",
                    f"Yerleşik sesler hazırlanamadı: {generated_sound_error} "
                    "Ziller gerekirse yedek biple çalınacak.",
                )
            )
        self.scheduler = BellScheduler(
            self.config,
            self.engine,
            self.playback,
            self.data_dir,
            RunState(self.data_dir / "calisma-durumu.json"),
            notify=self._notify_from_scheduler,
            before_play=self._stop_recess_music_silently,
        )
        self._has_critical_alert = False
        self._shutdown_event = threading.Event()
        self._scheduler_wake_event = threading.Event()
        # Günlük eylemlerin (çal, durdur, sustur, duraklat, ertele) tek yetkili
        # giriş noktası; pencere, tepsi ve yerel panel aynı katmanı çağırır.
        self.service = BellService(
            self.scheduler,
            self.playback,
            lambda: self.config,
            self.data_dir,
            self.logger,
            self._stop_recess_music_silently,
            self._enqueue_notice,
            wake=self._scheduler_wake_event.set,
        )
        # Yerel panel (Faz 10): varsayılan kapalı. Denetleyici Tk'siz ve ağ
        # modülsüzdür; sunucu modülü yalnız panel açılırken tembel yüklenir.
        self.panel = PanelController(
            self.service,
            self.data_dir,
            self.logger,
            notify=self._enqueue_notice,
            # Okul adından türeyen panel parolası reddedilir.
            password_context=lambda: (self.config.school_name,),
        )
        # Güvenlik duvarı kuralı arka planda okununca (ya da değişince) rozet ve
        # sistem kontrolü yenilenir; çağrı başka iş parçacığından gelir.
        self.panel.on_firewall_change = lambda: self._post_to_ui(self._panel_firewall_changed)
        self._scheduler_thread: threading.Thread | None = None
        self._time_check_thread: threading.Thread | None = None
        self._time_check_wake = threading.Event()
        self._time_check_alerted = False
        self._update_state = UpdateState.load(self.data_dir / "guncelleme-denetimi.json")
        self._update_thread: threading.Thread | None = None
        self._update_check_running = False
        self._scheduler_failure_count = 0
        self._scheduler_last_success_at: datetime | None = None
        self._dashboard_after_id: str | None = None
        # Duraklat/sessiz düğmelerine son uygulanan (paused, muted) biçimi.
        self._action_buttons_key: tuple[bool, bool] | None = None
        self._dashboard_layout_after_id: str | None = None
        self._window_restore_state = "normal"
        self.appearance_path = self.data_dir / "arayuz.json"
        self.appearance = load_appearance(self.appearance_path)
        ctk.set_appearance_mode(self.appearance)
        self._build_ui()
        self.root.report_callback_exception = self._report_ui_exception
        self._apply_permissions()
        self.tray = TrayController(
            on_show=lambda: self._post_to_ui(self._show_window),
            on_lesson_bell=lambda: self._post_to_ui(lambda: self._manual_play("ogretmen")),
            on_stop_audio=lambda: self._post_to_ui(self._stop_audio),
            on_defer=lambda: self._post_to_ui(self._defer_next),
            on_toggle_scheduler=lambda: self._post_to_ui(self._toggle_scheduler),
            on_toggle_mute=lambda: self._post_to_ui(self._toggle_mute_today),
            on_exit=lambda: self._post_to_ui(self._request_exit),
        )
        # root.after: GTK/AppIndicator tepsisinde GLib bağlamı Tk ana iş
        # parçacığında pompalanır (diğer arka uçlarda kullanılmaz).
        tray_started = self.tray.start(schedule=self.root.after)
        log_event(self.logger, "sistem_tepsisi", etkin=tray_started)
        self._start_scheduler_worker()
        self._start_time_check_worker()
        self._start_update_check_worker()
        self._prewarm_volume_cache()
        self._start_panel()
        self._refresh_all()
        self.root.after(UI_CALL_POLL_MS, self._drain_ui_calls)
        self.root.after(100, self._drain_notices)
        self.root.after(350, self._open_first_run_sound_test)
        self._preflight_after_id = self.root.after(PREFLIGHT_REFRESH_MS, self._refresh_preflight_in_background)
        log_event(self.logger, "uygulama_acildi", surum=__version__)

    @property
    def scheduler_running(self) -> bool:
        """Ziller etkin mi; duraklatma durumunun tek kaynağı zamanlayıcıdır."""
        return not self.scheduler.paused

    def _local_actor(self) -> Actor:
        """Yerel pencere/tepsi kullanıcısı: etkin profilin rolüyle hizmet katmanına gider."""
        return Actor(role=self.role, label=ROLE_LABELS.get(self.role, self.role), origin=LOCAL_ORIGIN)

    def _notify_from_scheduler(self, notice: SchedulerNotice) -> None:
        # Zamanlayıcı bildirimi hizmet katmanının durum özetine de düşer;
        # hizmet henüz kurulmadıysa (açılış sırası) yalnız kuyruğa girer.
        service = getattr(self, "service", None)
        if service is not None:
            service.observe_notice(notice)
        self._enqueue_notice(notice)

    def _start_panel(self) -> None:
        """Ayar açıksa yerel paneli başlatır; hiçbir hata zil motorunu etkilemez."""
        try:
            self.panel.start_if_enabled()
        except Exception as exc:
            log_event(self.logger, "panel_baslatma_hatasi", level="uyarı", hata=type(exc).__name__)

    def _stop_panel(self) -> None:
        """Her çıkış yolunda çağrılır; yinelenebilir ve süre sınırlıdır."""
        try:
            self.panel.stop()
        except Exception as exc:
            log_event(self.logger, "panel_durdurma_hatasi", level="uyarı", hata=type(exc).__name__)

    def _is_local_pin(self, candidate: str) -> bool:
        """Panel parolası yerel bir PIN ile aynı olamaz (U2: PIN ağdan hiç kabul edilmez)."""
        # PIN yalnız rakamdır; rakam olmayan aday için PBKDF2 koşmaya gerek yok.
        if not candidate.isdigit():
            return False
        return any(self.auth.verify(role, candidate) for role in self.auth.configured_roles())

    def _open_panel_settings(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        PanelSettingsDialog(self.root, self.panel, self._is_local_pin, self._panel_settings_changed)

    def _panel_settings_changed(self) -> None:
        self._render_panel_badge()
        self._refresh_preflight()

    def _panel_firewall_changed(self) -> None:
        try:
            self._panel_settings_changed()
        except Exception:
            # Pencere henüz kurulmamış ya da kapanıyor olabilir.
            pass

    def _audit_trail_warning(self, message: str) -> None:
        """Denetim izi yazılamadığında bir kez uyarır; her iş parçacığından çağrılabilir."""
        if getattr(self, "notice_queue", None) is None:
            return
        self._enqueue_notice(SchedulerNotice("uyarı", str(message)))

    def _render_panel_badge(self) -> None:
        """Panel çalışırken kalıcı rozet ve panel şeridi görünür (K8).

        Rozet kapsama göre "Ağ paneli AÇIK" ya da "Yerel panel AÇIK" yazar;
        şeritte panel adresi (kopyalanabilir), son uzak eylem satırı ve tek
        tıkla "Oturumları kapat" / "Paneli kapat" düğmeleri bulunur.
        """
        state = self.panel.state()
        text = badge_text(state)
        if text is None:
            if self.panel_badge.winfo_manager():
                self.panel_badge.pack_forget()
            if self.panel_strip.winfo_manager():
                self.panel_strip.pack_forget()
            self._panel_badge_key = None
            return
        address = str(panel_address(state) or "")
        try:
            remote_line = format_remote_action(self.audit.last_remote_action())
        except Exception:
            remote_line = ""
        if len(remote_line) > 180:
            remote_line = remote_line[:179] + "…"
        key = (text, address, remote_line, bool(state.network_open))
        if key != getattr(self, "_panel_badge_key", None):
            self._panel_badge_key = key
            # Ağa açık panel daha belirgin (kırmızı zeminli) rozetle gösterilir.
            if state.network_open:
                self.panel_badge.configure(text=text, fg_color=DANGER, text_color="#FFFFFF")
            else:
                self.panel_badge.configure(text=text, fg_color=WARNING_BG, text_color=WARNING_TEXT)
            self.panel_address_label.configure(text=address)
            self.panel_remote_label.configure(text=remote_line)
        if not self.panel_badge.winfo_manager():
            self.panel_badge.pack(side="left", padx=(14, 0))
        if not self.panel_strip.winfo_manager():
            self.panel_strip.pack(fill="x", padx=28, pady=(0, 8), before=self.page_host)

    def _fit_panel_remote_label(self, event: object = None) -> None:
        """Son uzak eylem satırını şeridin genişliğine göre alt satıra kaydırır (kesilmez)."""
        try:
            width = int(self.panel_strip.winfo_width())
            if width > 80:
                self.panel_remote_label.configure(wraplength=max(200, width - 40))
        except Exception:
            pass

    def _copy_panel_address(self) -> None:
        address = panel_address(self.panel.state())
        if not address:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(str(address))
        self.panel_copy_button.configure(text="Kopyalandı")
        self.root.after(1500, lambda: self.panel_copy_button.configure(text="Adresi kopyala"))

    def _close_panel_now(self) -> None:
        """Tek tıkla paneli kapatır (K8); ayar değişikliği olduğundan yalnız yerel yönetici."""
        if not self._require_permission("yapilandir"):
            return
        try:
            self.panel.set_enabled(False)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("Yerel panel", str(exc), parent=self.root)
            return
        self._panel_settings_changed()
        # Panel ağdan kapandı: güvenlik duvarı kuralı duruyorsa kaldırma önerilir.
        # Yalnız önbellekteki sonuç kullanılır (arayüz alt süreç beklemez).
        try:
            stale = (
                self.panel.firewall_relevant()
                and self.panel.firewall_view(cached_only=True).code == "kural_gereksiz"
            )
        except Exception:
            stale = False
        if stale:
            messagebox.showinfo(
                "Yerel panel kapatıldı",
                "Panel kapatıldı; uygulama artık hiçbir bağlantı kabul etmiyor.\n\n"
                "Windows Güvenlik Duvarı'ndaki panel kuralı duruyor. Paneli ağdan "
                "kullanmayacaksanız Yönetim › Yerel panel › “Kuralı kaldır” ile silin.",
                parent=self.root,
            )

    def _close_panel_sessions(self) -> None:
        """Açık bütün panel oturumlarını kapatır (K8); panel açık kalır."""
        if not self._require_permission("yapilandir"):
            return
        closed = self.panel.close_all_sessions()
        self._refresh_logs()
        messagebox.showinfo(
            "Yerel panel",
            f"{closed} panel oturumu kapatıldı. Panel açık kalır; herkes yeniden parola girer."
            if closed
            else "Açık panel oturumu yok.",
            parent=self.root,
        )

    def _poll_panel_visibility(self) -> None:
        """İlk uzak girişi ve ağ dinleyicisi arızasını bir kez bildirir (K8)."""
        for _ in range(4):
            event = self.panel.take_remote_login()
            if event is None:
                break
            message = remote_login_message(event)
            if self.alerts.add("uyarı", message):
                self.tray.notify(message, "Panele ağdan giriş yapıldı")
            self._render_critical_banner()
        failure = self.panel.take_network_failure()
        if failure:
            # Yerel panel çalışmaya devam eder; ağ paneli açılamadı ya da düştü.
            self._enqueue_notice(SchedulerNotice("kritik", failure))

    def _poll_panel_alarm(self) -> None:
        """Panel olaylarını izler: ilk uzak giriş, ağ dinleyicisi arızası ve giriş uyarısı (24 saatlik deneme sınırı, genel kilit ya da art arda hatalı deneme); her biri için bir kez bildirim üretir."""
        self._poll_panel_visibility()
        kind = self.panel.take_alarm_kind()
        if kind is None:
            return
        # İleti türe göre seçilir: ağ kilidi (tanınmayan ağ cihazları) ile tek
        # cihazın kendi kilidi ayrı metinlerdir (K6).
        if kind in (ALARM_SUSTAINED, ALARM_SUSTAINED_CLIENT):
            log_event(self.logger, "panel_giris_kilidi", level="kritik", tur=kind)
        elif kind == ALARM_GLOBAL:
            log_event(self.logger, "panel_giris_kilidi", level="kritik")
        else:
            log_event(self.logger, "panel_giris_uyarisi", level="kritik")
        self._enqueue_notice(
            SchedulerNotice("kritik", ALARM_MESSAGES.get(kind, CLIENT_ALARM_MESSAGE))
        )

    def _post_to_ui(self, callback: Callable[[], None]) -> None:
        """Bir çağrıyı arayüz iş parçacığına bırakır; her iş parçacığından güvenlidir (9.7).

        İşçi, tepsi ve denetim iş parçacıkları ``root.after`` yerine bunu
        kullanır: Tk'ye dokunmaz, istisna fırlatmaz; ana döngü henüz dönmüyor
        olsa da çağrı kaybolmaz, ``_drain_ui_calls`` sıradaki turda çalıştırır.
        """
        self._ui_calls.post(callback)

    def _drain_ui_calls(self) -> None:
        # Çağrılar burada doğrudan çalıştırılmaz, arayüz iş parçacığından
        # after(0) ile sıraya konur: içlerinden biri kipli pencere açsa da
        # pompa durmaz, hataları Tk'nin olağan hata bildirimine düşer.
        try:
            self._ui_calls.drain(lambda callback: self.root.after(0, callback))
        finally:
            try:
                self.root.after(UI_CALL_POLL_MS, self._drain_ui_calls)
            except tk.TclError:
                # Pencere kapatılırken bekleyen çağrı: pompa uygulamayla biter.
                pass

    def _build_ui(self) -> None:
        ctk.set_default_color_theme("blue")
        self.root.title(f"Okul Zili — {self.config.school_name}")
        apply_window_icon(self.root)
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(1440, max(1040, int(screen_width * 0.88)))
        height = min(900, max(680, int(screen_height * 0.84)))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(900, 600)
        self.root.resizable(True, True)
        if sys.platform == "win32":
            self.root.after(120, self._maximize_window)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_taskbar)
        self.root.bind("<F11>", self._toggle_fullscreen)
        self.root.bind("<Escape>", self._leave_fullscreen)
        self._ttk_style = ttk.Style(self.root)
        self._apply_ttk_theme()
        self.root.configure(background=resolve(NAV_BG))

        shell = ctk.CTkFrame(self.root, fg_color=NAV_BG, corner_radius=0)
        shell.pack(fill="both", expand=True)
        sidebar = ctk.CTkFrame(shell, fg_color=NAV_BG, corner_radius=0, width=232)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=22, pady=(28, 26))
        self._sidebar_brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(48, 48))
        ctk.CTkLabel(brand, text="", image=self._sidebar_brand_image, width=48, height=48).pack(side="left")
        brand_text = ctk.CTkFrame(brand, fg_color="transparent")
        brand_text.pack(side="left", padx=(12, 0))
        ctk.CTkLabel(brand_text, text="Okul Zili", text_color=NAV_TEXT, font=ctk.CTkFont("Segoe UI Variable Display", 18, "bold"), anchor="w").pack(anchor="w")
        ctk.CTkLabel(brand_text, text="Akıllı zamanlama", text_color=NAV_MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12), anchor="w").pack(anchor="w")

        content = ctk.CTkFrame(shell, fg_color=CANVAS, corner_radius=0)
        content.pack(side="left", fill="both", expand=True)
        top = ctk.CTkFrame(content, fg_color="transparent", height=78)
        top.pack(fill="x", padx=28, pady=(14, 4))
        top.pack_propagate(False)
        heading = ctk.CTkFrame(top, fg_color="transparent")
        heading.pack(side="left", fill="y")
        self.school_label = ctk.CTkLabel(heading, text=self.config.school_name, text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 24, "bold"), anchor="w")
        self.school_label.pack(side="left")
        self.role_label = ctk.CTkLabel(heading, text=f"  •  {ROLE_LABELS.get(self.role, self.role)} profili", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12))
        self.role_label.pack(side="left")
        # Yalnız panel çalışırken görünür (bkz. _render_panel_badge).
        self.panel_badge = ctk.CTkLabel(heading, text="", fg_color=WARNING_BG, text_color=WARNING_TEXT, corner_radius=8, padx=10, pady=4, font=ui_font(12, "bold"))
        # Duraklatma / sessize alma / canlı yayın rozeti: zilleri durdurduğunu unutmamak için üst çubukta da görünür.
        self.status_badge = ctk.CTkLabel(heading, text="", fg_color=DANGER, text_color="#FFFFFF", corner_radius=8, padx=10, pady=4, font=ui_font(12, "bold"))
        self.clock_label = ctk.CTkLabel(top, text="", text_color=INK_SUBTLE, font=ui_font(13, "bold"))
        self.clock_label.pack(side="right", padx=(16, 0))
        self.header_stop_button = ctk.CTkButton(top, text="■  Sesi durdur", width=118, height=40, corner_radius=10, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=self._stop_audio, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))
        self.header_stop_button.pack(side="right", padx=(8, 0))
        self.management_button = ctk.CTkButton(top, text="Yönetim", width=104, height=40, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._open_management_center, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))
        self.management_button.pack(side="right", padx=(8, 18))
        self.profile_button = self.management_button
        # Gözetimsiz açılışta uygulama salt görüntülemeyle kurulur; bu düğme
        # çalışırken PIN ile yetki yükseltmenin tek yoludur.
        self.login_button = ctk.CTkButton(top, text="Giriş", width=84, height=40, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._open_login, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))
        self.login_button.pack(side="right", padx=(8, 0))
        # Yetkili oturumu kiosk bilgisayarda açık bırakmamak için tek tıkla
        # salt görüntülemeye dönüş (7.4).
        self.lock_button = ctk.CTkButton(top, text="Kilitle", width=84, height=40, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._lock_session, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))
        self.lock_button.pack(side="right", padx=(8, 0))
        self.backup_button = self.management_button
        self.settings_button = self.management_button

        self.page_host = ctk.CTkFrame(content, fg_color="transparent", corner_radius=0)
        self.page_host.pack(fill="both", expand=True, padx=28, pady=(0, 22))
        # Kalıcı durum şeridi: ziller duraklatıldığında, bugün sessize alındığında
        # veya bir yayın sürerken hangi sayfada olunursa olunsun üstte görünür ve
        # tek tıkla "Zilleri sürdür" / "Sessize almayı kaldır" / "Durdur" sunar.
        self.status_strip = ctk.CTkFrame(content, fg_color=CRITICAL_BG, corner_radius=12, border_width=1, border_color=DANGER)
        self.status_strip_label = ctk.CTkLabel(self.status_strip, text="", anchor="w", justify="left", text_color=CRITICAL_TEXT, font=ui_font(12, "bold"))
        self.status_strip_label.pack(side="left", fill="x", expand=True, padx=(14, 10), pady=9)
        self.status_resume_button = ctk.CTkButton(self.status_strip, text="▶  Zilleri sürdür", width=136, height=32, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=lambda: self._set_scheduler_paused(False), font=ui_font(12, "bold"))
        self.status_unmute_button = ctk.CTkButton(self.status_strip, text="Sessize almayı kaldır", width=156, height=32, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=WARNING_TEXT, border_width=1, border_color=WARNING, command=lambda: self._set_muted_today(False), font=ui_font(12, "bold"))
        self.status_stop_button = ctk.CTkButton(self.status_strip, text="■  Durdur", width=102, height=32, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=self._stop_audio, font=ui_font(12, "bold"))
        self._status_banner_key: object = None
        # Panel şeridi (K8): yalnız panel çalışırken, sayfaların üstünde görünür
        # (bkz. _render_panel_badge). Adres, son uzak eylem ve tek tık kapatma.
        strip_font = ctk.CTkFont("Segoe UI Variable Text", 11, "bold")
        self.panel_strip = ctk.CTkFrame(content, fg_color=WARNING_BG, corner_radius=10)
        # Üst satır: adres ve düğmeler. Alt satır: son uzak eylem (tam genişlik,
        # dar pencerede alt satıra kayar; satırın sonu — eylemin sonucu — kesilmez).
        strip_top = ctk.CTkFrame(self.panel_strip, fg_color="transparent")
        strip_top.pack(fill="x")
        ctk.CTkLabel(strip_top, text="Panel adresi", text_color=WARNING_TEXT, font=strip_font).pack(side="left", padx=(12, 6), pady=(6, 2))
        self.panel_address_label = ctk.CTkLabel(strip_top, text="", text_color=WARNING_TEXT, font=ctk.CTkFont("Consolas", 12, "bold"))
        self.panel_address_label.pack(side="left", pady=(6, 2))
        self.panel_copy_button = ctk.CTkButton(strip_top, text="Adresi kopyala", width=104, height=28, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._copy_panel_address, font=strip_font)
        self.panel_copy_button.pack(side="left", padx=(8, 12), pady=(6, 2))
        self.panel_close_button = ctk.CTkButton(strip_top, text="Paneli kapat", width=100, height=28, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=self._close_panel_now, font=strip_font)
        self.panel_close_button.pack(side="right", padx=(6, 12), pady=(6, 2))
        self.panel_sessions_button = ctk.CTkButton(strip_top, text="Oturumları kapat", width=120, height=28, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._close_panel_sessions, font=strip_font)
        self.panel_sessions_button.pack(side="right", pady=(6, 2))
        self.panel_remote_label = ctk.CTkLabel(self.panel_strip, text="", anchor="w", justify="left", wraplength=820, text_color=WARNING_TEXT, font=ctk.CTkFont("Segoe UI Variable Text", 11))
        self.panel_remote_label.pack(fill="x", padx=12, pady=(0, 6))
        self.panel_strip.bind("<Configure>", self._fit_panel_remote_label)
        self.page_host.rowconfigure(0, weight=1)
        self.page_host.columnconfigure(0, weight=1)
        dashboard_page = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
        self.dashboard = ctk.CTkScrollableFrame(dashboard_page, fg_color="transparent", corner_radius=0)
        self.dashboard.pack(fill="both", expand=True)
        schedule_host = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
        self.schedule_page = ctk.CTkScrollableFrame(
            schedule_host,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=MUTED,
        )
        self.schedule_page.pack(fill="both", expand=True)
        self.calendar_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.rules_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.sounds_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.preflight_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.logs_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        about_host = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
        self.about_page = ctk.CTkScrollableFrame(about_host, fg_color="transparent", corner_radius=0)
        self.about_page.pack(fill="both", expand=True)
        self.pages = {
            "durum": dashboard_page,
            "program": schedule_host,
            "takvim": self.calendar_page,
            "istisnalar": self.rules_page,
            "sesler": self.sounds_page,
            "kontrol": self.preflight_page,
            "gunluk": self.logs_page,
            "hakkinda": about_host,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        for key, label in (
            ("durum", "◉   Genel durum"),
            ("program", "◷   Ders zilleri"),
            ("takvim", "▦   Akademik takvim"),
            ("istisnalar", "★   Tatil ve törenler"),
            ("sesler", "♪   Sesler ve sirenler"),
            ("kontrol", "✓   Sistem kontrolü"),
            ("gunluk", "≡   Olay günlüğü"),
        ):
            button = ctk.CTkButton(sidebar, text=label, anchor="w", command=lambda selected=key: self._show_page(selected), height=46, corner_radius=10, fg_color="transparent", hover_color=NAV_HOVER, text_color=NAV_TEXT, font=ui_font(13, "bold"))
            button.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[key] = button
        self.version_label = ctk.CTkLabel(sidebar, text=f"Sürüm {__version__}\nÇevrimdışı çalışma hazır", justify="left", anchor="w", text_color=NAV_MUTED, font=ui_font(11))
        self.version_label.pack(side="bottom", fill="x", padx=24, pady=(8, 18))
        # Yalnız yeni sürüm bilindiğinde, sürüm satırının hemen üstünde görünür.
        self.update_nav_button = ctk.CTkButton(sidebar, text="", anchor="w", command=lambda: self._show_page("hakkinda"), height=40, corner_radius=10, fg_color=ACCENT_STRONG, hover_color=ACCENT_HOVER, text_color="#FFFFFF", font=ui_font(12, "bold"))
        about_button = ctk.CTkButton(sidebar, text="ℹ   Hakkında ve Lisans", anchor="w", command=lambda: self._show_page("hakkinda"), height=44, corner_radius=10, fg_color="transparent", hover_color=NAV_HOVER, text_color=NAV_TEXT, font=ui_font(13, "bold"))
        about_button.pack(side="bottom", fill="x", padx=12, pady=3)
        self.nav_buttons["hakkinda"] = about_button
        self.theme_button = ctk.CTkButton(sidebar, text="", anchor="w", command=self._toggle_appearance, height=44, corner_radius=10, fg_color="transparent", hover_color=NAV_HOVER, text_color=NAV_TEXT, font=ui_font(13, "bold"))
        self.theme_button.pack(side="bottom", fill="x", padx=12, pady=3)
        self._update_theme_button()
        self._build_dashboard()
        self._build_schedule()
        self._build_calendar()
        self._build_rules()
        self._build_sounds()
        self._build_preflight()
        self._build_logs()
        self._build_about()
        # Tablolar artık kurulu: zebra satır etiketleri (oddrow/evenrow) ilk
        # açılışta da tanımlansın diye tema bir kez daha uygulanır.
        self._apply_ttk_theme()
        self._show_page("durum")

    def _apply_ttk_theme(self) -> None:
        style = self._ttk_style
        style.theme_use("clam")
        style.configure("TFrame", background=resolve(CANVAS))
        style.configure("TLabel", background=resolve(CANVAS), foreground=resolve(INK), font=(UI_FONT_FAMILY, 12))
        style.configure("Title.TLabel", font=(DISPLAY_FONT_FAMILY, 22, "bold"), foreground=resolve(INK))
        style.configure("Subtitle.TLabel", font=(UI_FONT_FAMILY, 12), foreground=resolve(MUTED))
        style.configure("TButton", font=(UI_FONT_FAMILY, 11, "bold"), padding=(14, 10), borderwidth=0)
        style.configure(
            "Treeview",
            rowheight=44,
            font=(UI_FONT_FAMILY, 12),
            background=resolve(SURFACE),
            fieldbackground=resolve(SURFACE),
            foreground=resolve(INK_SUBTLE),
            bordercolor=resolve(BORDER),
            lightcolor=resolve(BORDER),
            darkcolor=resolve(BORDER),
            borderwidth=0,
            relief="flat",
        )
        style.configure(
            "Treeview.Heading",
            font=(DISPLAY_FONT_FAMILY, 11, "bold"),
            background=resolve(SURFACE_ALT),
            foreground=resolve(MUTED),
            padding=(14, 12),
            relief="flat",
        )
        style.configure(
            "Schedule.Treeview",
            rowheight=36,
            font=(UI_FONT_FAMILY, 11),
            background=resolve(SURFACE),
            fieldbackground=resolve(SURFACE),
            foreground=resolve(INK_SUBTLE),
            borderwidth=0,
        )
        style.configure(
            "Schedule.Treeview.Heading",
            font=(DISPLAY_FONT_FAMILY, 10, "bold"),
            background=resolve(SURFACE_ALT),
            foreground=resolve(MUTED),
            padding=(10, 9),
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", resolve(ACCENT))],
            foreground=[("selected", resolve(ACCENT_INK))],
        )
        style.map("Treeview.Heading", background=[("active", resolve(HOVER))])
        for tree_name in ("schedule_tree", "rules_tree", "sound_tree", "preflight_tree"):
            tree = getattr(self, tree_name, None)
            if tree is not None:
                tree.tag_configure("oddrow", background=resolve(ROW_ALT))
                tree.tag_configure("evenrow", background=resolve(SURFACE))
        if hasattr(self, "preflight_tree"):
            self.preflight_tree.tag_configure("kritik", foreground=resolve(CRITICAL))
            self.preflight_tree.tag_configure("uyarı", foreground=resolve(WARNING))
            self.preflight_tree.tag_configure("iyi", foreground=resolve(SUCCESS))

    def _toggle_appearance(self) -> None:
        self.appearance = "dark" if self.appearance == "light" else "light"
        ctk.set_appearance_mode(self.appearance)
        save_appearance(self.appearance_path, self.appearance)
        self.root.configure(background=resolve(NAV_BG))
        self._apply_ttk_theme()
        self._update_theme_button()
        log_event(self.logger, "arayuz_temasi", tema=self.appearance)

    def _open_management_center(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        existing = getattr(self, "_management_window", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return
        window = SafeModalToplevel(self.root)
        self._management_window = window
        window.title("Yönetim merkezi")
        apply_window_icon(window)
        card = _dialog_card(window, 480, 562)
        _dialog_title(card, "Yönetim merkezi", "Okul ayarları, yetki profilleri ve veri güvenliği tek yerde.")
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.pack(fill="both", expand=True, padx=26, pady=(0, 10))

        def launch(action: Callable[[], None]) -> None:
            window.grab_release()
            window.destroy()
            action()

        for title, detail, action in (
            ("Okul ve cihaz ayarları", "Okul adı, ses cihazı ve çalışma toleransları", self._open_settings),
            ("Yetki profilleri", "Yönetici, operatör ve görüntüleme PIN'leri", self._open_profile_manager),
            ("Yedekleme ve geri yükleme", "Ayarları güvenli bir arşive alın veya geri yükleyin", self._backup_menu),
            ("Yerel panel", "Tarayıcıdan zil kontrolü; isteğe bağlı okul ağı erişimi (varsayılan kapalı)", self._open_panel_settings),
            ("Denetim izini dışa aktar", "Panel girişleri ve eylemleri; adresler maskelenir", self._export_audit_trail),
        ):
            row = ctk.CTkButton(
                actions,
                text=f"{title}\n{detail}",
                command=lambda selected=action: launch(selected),
                height=64,
                corner_radius=12,
                anchor="w",
                fg_color=SURFACE_ALT,
                hover_color=HOVER,
                border_width=1,
                border_color=BORDER,
                text_color=INK,
                font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"),
            )
            row.pack(fill="x", pady=5)
        _secondary_button(card, "Kapat", window.destroy).pack(side="right", padx=26, pady=(0, 22))

    def _update_theme_button(self) -> None:
        self.theme_button.configure(text="☾  Koyu temaya geç" if self.appearance == "light" else "☀  Açık temaya geç")

    def _toggle_fullscreen(self, event: object | None = None) -> str:
        enabled = not bool(self.root.attributes("-fullscreen"))
        self.root.attributes("-fullscreen", enabled)
        return "break"

    def _maximize_window(self) -> None:
        if self.root.winfo_exists() and not bool(self.root.attributes("-fullscreen")):
            self.root.state("zoomed")
            self._window_restore_state = "zoomed"

    def _leave_fullscreen(self, event: object | None = None) -> str:
        if bool(self.root.attributes("-fullscreen")):
            self.root.attributes("-fullscreen", False)
        return "break"

    def _show_page(self, key: str) -> None:
        self.pages[key].tkraise()
        for page_key, button in self.nav_buttons.items():
            active = page_key == key
            button.configure(fg_color=ACCENT if active else "transparent", text_color=ACCENT_INK if active else NAV_TEXT)

    def _build_dashboard(self) -> None:
        ctk.CTkLabel(self.dashboard, text="Genel durum", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 26, "bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(self.dashboard, text="Bugünün akışı ve okulun zil kontrol merkezi", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w").pack(fill="x", pady=(2, 12))

        self.dashboard_overview = ctk.CTkFrame(self.dashboard, fg_color="transparent")
        self.dashboard_overview.pack(fill="x")
        self.dashboard_overview.columnconfigure(0, weight=2)
        self.dashboard_overview.columnconfigure(1, weight=1)
        self.dashboard_hero = ctk.CTkFrame(self.dashboard_overview, fg_color=ACCENT_STRONG, corner_radius=16, height=150)
        self.dashboard_hero.grid(row=0, column=0, sticky="nsew")
        self.dashboard_hero.grid_propagate(False)
        # Zil uygulamasının kalbi saattir: kartın solunda büyük canlı saat ve
        # Türkçe tarih, sağında sonraki zil bilgisi durur.
        self.dashboard_hero.columnconfigure(0, weight=5)
        self.dashboard_hero.columnconfigure(1, weight=4)
        self.dashboard_hero.rowconfigure(0, weight=1)
        clock_column = ctk.CTkFrame(self.dashboard_hero, fg_color="transparent")
        clock_column.grid(row=0, column=0, sticky="nsew", padx=(20, 8), pady=(10, 12))
        ctk.CTkLabel(clock_column, text="ŞU AN", text_color="#99F6E4", font=ctk.CTkFont("Segoe UI Variable Text", 11, "bold"), anchor="w").pack(fill="x")
        self.hero_clock = ctk.CTkLabel(clock_column, text="--:--:--", text_color="#FFFFFF", font=ctk.CTkFont("Segoe UI Variable Display", 50, "bold"), anchor="w")
        self.hero_clock.pack(fill="x")
        self.hero_date = ctk.CTkLabel(clock_column, text="", text_color="#CCFBF1", font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w")
        self.hero_date.pack(fill="x")
        next_column = ctk.CTkFrame(self.dashboard_hero, fg_color="transparent")
        next_column.grid(row=0, column=1, sticky="nsew", padx=(8, 20), pady=(10, 12))
        self.next_heading_label = ctk.CTkLabel(next_column, text="SONRAKİ ZİL", text_color="#99F6E4", font=ui_font(11, "bold"), anchor="w")
        self.next_heading_label.pack(fill="x")
        self.next_label = ctk.CTkLabel(next_column, text="—", text_color="#FFFFFF", font=display_font(34, "bold"), anchor="w")
        self.next_label.pack(fill="x")
        self.next_detail = ctk.CTkLabel(next_column, text="", text_color="#CCFBF1", font=ui_font(12), anchor="w", justify="left")
        self.next_detail.pack(fill="x")

        self.dashboard_health = ctk.CTkFrame(self.dashboard_overview, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER, height=150)
        self.dashboard_health.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        self.dashboard_health.grid_propagate(False)
        ctk.CTkLabel(self.dashboard_health, text="SİSTEM DURUMU", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11, "bold"), anchor="w").pack(fill="x", padx=18, pady=(12, 6))
        self.health_status_label = ctk.CTkLabel(self.dashboard_health, text="●  Kontrol ediliyor", text_color=SUCCESS, font=ctk.CTkFont("Segoe UI Variable Display", 16, "bold"), anchor="w")
        self.health_status_label.pack(fill="x", padx=18)
        ctk.CTkLabel(self.dashboard_health, text="Ses cihazı, dosyalar ve bugünün programı izleniyor.", text_color=MUTED, wraplength=320, justify="left", anchor="w", font=ctk.CTkFont("Segoe UI Variable Text", 12)).pack(fill="x", padx=18, pady=(6, 0))

        ctk.CTkLabel(self.dashboard, text="Hızlı eylemler", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Display", 15, "bold"), anchor="w").pack(fill="x", pady=(12, 5))
        self.dashboard_actions = ctk.CTkFrame(self.dashboard, fg_color="transparent")
        self.dashboard_actions.pack(fill="x")
        primary = {"height": 38, "corner_radius": 10, "fg_color": ACCENT_STRONG, "hover_color": ACCENT_HOVER, "text_color": "#FFFFFF", "font": ctk.CTkFont("Segoe UI Variable Text", 12, "bold")}
        secondary = {"height": 38, "corner_radius": 10, "fg_color": SURFACE, "hover_color": HOVER, "text_color": INK_SUBTLE, "border_width": 1, "border_color": BORDER, "font": ctk.CTkFont("Segoe UI Variable Text", 12, "bold")}
        self.manual_student_button = ctk.CTkButton(self.dashboard_actions, text="Öğrenci zilini çal", command=lambda: self._manual_play("ogrenci"), **primary)
        self.manual_lesson_button = ctk.CTkButton(self.dashboard_actions, text="Öğretmen zilini çal", command=lambda: self._manual_play("ogretmen"), **primary)
        self.manual_break_button = ctk.CTkButton(self.dashboard_actions, text="Teneffüs zilini çal", command=lambda: self._manual_play("teneffus"), **primary)
        self.run_button = ctk.CTkButton(self.dashboard_actions, text="Zilleri duraklat", command=self._toggle_scheduler, **secondary)
        self.defer_button = ctk.CTkButton(self.dashboard_actions, text="Sonraki zili 5 dk ertele", command=self._defer_next, **secondary)
        self.mute_button = ctk.CTkButton(self.dashboard_actions, text="Bugün zil çalma", command=self._toggle_mute_today, **secondary)
        self.dashboard_action_buttons = (
            self.manual_student_button,
            self.manual_lesson_button,
            self.manual_break_button,
            self.run_button,
            self.defer_button,
            self.mute_button,
        )

        self._build_dashboard_operations()

        self.alert_frame = ctk.CTkFrame(self.dashboard, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        self.alert_frame.pack(fill="x", pady=(10, 0))
        alert_header = ctk.CTkFrame(self.alert_frame, fg_color="transparent")
        alert_header.pack(fill="x", padx=18, pady=(8, 0))
        ctk.CTkLabel(alert_header, text="Uyarılar ve öneriler", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Display", 14, "bold"), anchor="w").pack(side="left")
        self.clear_alerts_button = self._action_button(alert_header, "Uyarıları onayla", self._clear_critical_alerts, width=126)
        self.clear_alerts_button.configure(height=30)
        self.clear_alerts_button.pack(side="right")
        self.alert_text = ctk.CTkTextbox(self.alert_frame, height=58, wrap="word", state="disabled", fg_color=SURFACE, text_color=INK_SUBTLE, border_width=0, corner_radius=0, font=ctk.CTkFont("Segoe UI Variable Text", 12))
        self.alert_text.pack(fill="x", padx=10, pady=(0, 5))
        self.dashboard.bind("<Configure>", self._schedule_dashboard_layout, add="+")
        self.dashboard._parent_canvas.bind(
            "<Configure>", lambda _event: self.root.after_idle(self._update_dashboard_scrollbar), add="+"
        )
        self.root.after_idle(lambda: self._layout_dashboard(self.dashboard.winfo_width()))

    def _build_dashboard_operations(self) -> None:
        ctk.CTkLabel(
            self.dashboard,
            text="Tören ve tatbikat",
            text_color=INK_SUBTLE,
            font=ctk.CTkFont("Segoe UI Variable Display", 16, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(12, 5))
        self.dashboard_operations = ctk.CTkFrame(self.dashboard, fg_color="transparent")
        self.dashboard_operations.pack(fill="x")
        self.dashboard_operations.columnconfigure(0, weight=1)
        self.dashboard_operations.columnconfigure(1, weight=1)

        self.dashboard_ceremony = ctk.CTkFrame(self.dashboard_operations, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        self.dashboard_ceremony.grid(row=0, column=0, sticky="nsew")
        ctk.CTkLabel(self.dashboard_ceremony, text="Tören provası", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 14, "bold"), anchor="w").pack(fill="x", padx=16, pady=(8, 0))
        ctk.CTkLabel(self.dashboard_ceremony, text="Yayın öncesinde güvenlik onayı istenir.", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11), anchor="w").pack(fill="x", padx=16, pady=(0, 4))
        ceremony_actions = ctk.CTkFrame(self.dashboard_ceremony, fg_color="transparent")
        ceremony_actions.pack(fill="x", padx=10, pady=(0, 7))
        ceremony_buttons = [
            self._action_button(ceremony_actions, "Saygı + marş", lambda: self._confirm_ceremony_sound("saygi_1dk_istiklal", "Saygı duruşu ve İstiklâl Marşı"), width=112),
            self._action_button(ceremony_actions, "MEB sözlü", lambda: self._confirm_ceremony_sound("istiklal_sozlu", "MEB sözlü İstiklâl Marşı"), width=96),
            self._action_button(ceremony_actions, "MEB bando", lambda: self._confirm_ceremony_sound("istiklal_sozsuz", "MEB bando İstiklâl Marşı"), width=96),
            self._action_button(ceremony_actions, "CB sözlü", lambda: self._confirm_ceremony_sound("istiklal_cb_orijinal", "Cumhurbaşkanlığı sözlü İstiklâl Marşı"), width=96),
            self._action_button(ceremony_actions, "10 Kasım akışı", self._confirm_november_sequence, width=128),
        ]
        for button in ceremony_buttons:
            button.configure(height=38)
            button.pack(side="left", fill="x", expand=True, padx=4)

        self.dashboard_drills = ctk.CTkFrame(self.dashboard_operations, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        self.dashboard_drills.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        ctk.CTkLabel(self.dashboard_drills, text="Tatbikat", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 14, "bold"), anchor="w").pack(fill="x", padx=16, pady=(8, 0))
        ctk.CTkLabel(self.dashboard_drills, text="Alarm yalnızca onaydan sonra yayınlanır.", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11), anchor="w").pack(fill="x", padx=16, pady=(0, 4))
        drill_actions = ctk.CTkFrame(self.dashboard_drills, fg_color="transparent")
        drill_actions.pack(fill="x", padx=10, pady=(0, 7))
        self.dashboard_drill_buttons = [
            self._action_button(drill_actions, "Sarı ikaz", lambda: self._play_drill("afad_sari_ikaz"), danger=True, width=84),
            self._action_button(drill_actions, "Kırmızı alarm", lambda: self._play_drill("afad_kirmizi_alarm"), danger=True, width=104),
            self._action_button(drill_actions, "KBRN", lambda: self._play_drill("afad_kbrn_alarm"), danger=True, width=84),
        ]
        for button in self.dashboard_drill_buttons:
            button.configure(height=38)
            button.pack(side="left", fill="x", expand=True, padx=4)
        self.dashboard_operational_buttons = [*ceremony_buttons, *self.dashboard_drill_buttons]

    def _schedule_dashboard_layout(self, event: tk.Event) -> None:
        if self._dashboard_layout_after_id is not None:
            try:
                self.root.after_cancel(self._dashboard_layout_after_id)
            except tk.TclError:
                pass
        self._dashboard_layout_after_id = self.root.after(
            80, lambda width=event.width: self._layout_dashboard(width)
        )

    def _layout_dashboard(self, width: int) -> None:
        self._dashboard_layout_after_id = None
        wide, action_columns = self._dashboard_layout_spec(width)

        self.dashboard_hero.grid_forget()
        self.dashboard_health.grid_forget()
        self.dashboard_overview.columnconfigure(1, weight=1 if wide else 0)
        self.dashboard_hero.grid(row=0, column=0, sticky="nsew")
        if wide:
            self.dashboard_health.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        else:
            self.dashboard_health.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        for column in range(3):
            self.dashboard_actions.columnconfigure(column, weight=1 if column < action_columns else 0)
        for index, button in enumerate(self.dashboard_action_buttons):
            button.grid_forget()
            row, column = divmod(index, action_columns)
            button.grid(
                row=row,
                column=column,
                padx=(0 if column == 0 else 4, 0 if column == action_columns - 1 else 4),
                pady=4,
                sticky="ew",
            )

        self.dashboard_ceremony.grid_forget()
        self.dashboard_drills.grid_forget()
        self.dashboard_operations.columnconfigure(1, weight=1 if wide else 0)
        self.dashboard_ceremony.grid(row=0, column=0, sticky="nsew")
        if wide:
            self.dashboard_drills.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        else:
            self.dashboard_drills.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.root.after_idle(self._update_dashboard_scrollbar)

    def _update_dashboard_scrollbar(self) -> None:
        """Show dashboard scrolling only when the content genuinely overflows."""
        if not self.root.winfo_exists():
            return
        canvas = self.dashboard._parent_canvas
        scrollbar = self.dashboard._scrollbar
        bounds = canvas.bbox("all")
        content_height = 0 if bounds is None else bounds[3] - bounds[1]
        overflow = content_height > canvas.winfo_height() + 12
        if overflow:
            scrollbar.grid()
        else:
            canvas.yview_moveto(0)
            scrollbar.grid_remove()

    @staticmethod
    def _dashboard_layout_spec(width: int) -> tuple[bool, int]:
        """Return the card mode and action-column count for a viewport width."""
        if width >= 900:
            return True, 3
        if width >= 560:
            return False, 2
        return False, 1

    @staticmethod
    def _page_heading(parent: tk.Misc, title: str, subtitle: str) -> None:
        ctk.CTkLabel(parent, text=title, text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 28, "bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(parent, text=subtitle, text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w").pack(fill="x", pady=(2, 18))

    @staticmethod
    def _action_button(parent: tk.Misc, text: str, command: Callable[[], None], primary: bool = False, danger: bool = False, width: int = 110, destructive: bool = False) -> ctk.CTkButton:
        # destructive: geri alınamayan ama acil olmayan işlemler (sil, sıfırla)
        # dolu kırmızı değil çerçeveli düğmedir; dolu kırmızı tatbikat ve
        # "Sesi durdur" gibi acil eylemlere ayrılmıştır.
        if destructive:
            return ctk.CTkButton(parent, text=text, command=command, width=width, height=42, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=CRITICAL, border_width=1, border_color=CRITICAL, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))
        color = DANGER if danger else (TEAL if primary else SURFACE)
        hover = DANGER_HOVER if danger else (TEAL_HOVER if primary else HOVER)
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=42, corner_radius=10, fg_color=color, hover_color=hover, text_color="#FFFFFF" if danger else (ACCENT_INK if primary else INK_SUBTLE), border_width=0 if primary or danger else 1, border_color=BORDER, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"))

    def _build_schedule(self) -> None:
        self._page_heading(self.schedule_page, "Ders zilleri", "Ders akışını otomatik hesaplayın, gün bazında düzeltin ve diğer günlere uygulayın")
        # İlk kurulum yalnız okul bilgisini sorar; zil düzeni burada kurulur.
        guide = ctk.CTkFrame(self.schedule_page, fg_color=INFO_BG, corner_radius=12)
        guide.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(
            guide,
            text=(
                "ⓘ  Eğitim modelini tam gün ya da ikili eğitim olarak seçip "
                "“Oturumu hesapla ve kaydet” ile seçili günün zillerini oluşturun. "
                "Varsayılan veya eski saatleri tümüyle silmek için “Sıfırla ve "
                "yeniden oluştur” düğmesini kullanın."
            ),
            text_color=INFO_TEXT,
            justify="left",
            anchor="w",
            wraplength=980,
            font=ctk.CTkFont("Segoe UI Variable Text", 12),
        ).pack(fill="x", padx=16, pady=11)
        toolbar = ctk.CTkFrame(self.schedule_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(toolbar, text="Gün", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold")).pack(side="left", padx=(0, 8))
        self.day_var = tk.StringVar(value=WEEKDAYS[date.today().weekday()])
        day_box = ctk.CTkComboBox(toolbar, variable=self.day_var, values=list(WEEKDAYS), state="readonly", width=180, height=42, corner_radius=10, fg_color=INPUT, border_color=BORDER, button_color=ACCENT_STRONG, command=lambda _: self._on_day_changed())
        day_box.pack(side="left", padx=8)
        self.copy_schedule_button = self._action_button(toolbar, "Günlere uygula", self._copy_schedule, width=124)
        self.copy_schedule_button.pack(side="left", padx=(10, 4))
        self.advanced_add_button = self._action_button(toolbar, "Ek olaylar", self._add_event, width=110)
        self.advanced_add_button.pack(side="left", padx=(4, 4))
        # Varsayılan ya da elde kalmış zil saatlerini tümüyle silip yeniden
        # kurmanın tek yeri; ikili eğitime geçen okulların ihtiyacı.
        self.reset_schedule_button = self._action_button(toolbar, "Sıfırla ve yeniden oluştur", self._reset_schedule, width=196, destructive=True)
        self.reset_schedule_button.pack(side="right")
        self.schedule_admin_buttons = [self.copy_schedule_button, self.advanced_add_button, self.reset_schedule_button]

        workspace = ctk.CTkFrame(self.schedule_page, fg_color="transparent")
        workspace.pack(fill="x", expand=True)
        self.schedule_workspace = workspace
        table_card = ctk.CTkFrame(workspace, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        self.schedule_table_card = table_card
        table_card.pack(side="top", fill="x")
        self.schedule_tree = ttk.Treeview(
            table_card,
            columns=("lesson", "student", "teacher", "transition", "end", "break"),
            show="headings",
            selectmode="browse",
            style="Schedule.Treeview",
        )
        columns = (("lesson", "Oturum / ders", 190), ("student", "Öğrenci zili", 105), ("teacher", "Öğretmen zili", 105), ("transition", "Blok içi kısa zil", 125), ("end", "Blok bitişi", 105), ("break", "Sonraki ara", 115))
        for key, label, width in columns:
            self.schedule_tree.heading(key, text=label)
            self.schedule_tree.column(key, width=width, minwidth=90, stretch=True, anchor="center" if key != "lesson" else "w")
        self.schedule_tree.pack(fill="x", expand=True, padx=1, pady=1)
        self.schedule_tree.bind("<Double-1>", lambda event: self._edit_lesson_events())

        # Automatic calculation is the primary task on this page.  It must be
        # visible before the result table and must not have a nested scrollbar.
        form = ctk.CTkFrame(workspace, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        self.schedule_form = form
        form.pack(side="top", fill="x", pady=(0, 14), before=table_card)
        ctk.CTkLabel(form, text="Otomatik hesaplama", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 17, "bold"), anchor="w").pack(fill="x", padx=18, pady=(18, 2))
        ctk.CTkLabel(form, text="Seçili günün eğitim modeli, oturumları ve blok düzeni", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12), anchor="w").pack(fill="x", padx=18, pady=(0, 10))
        mode_row = ctk.CTkFrame(form, fg_color="transparent")
        mode_row.pack(fill="x", padx=18, pady=(0, 6))
        mode_row.columnconfigure((0, 1), weight=1)
        self.education_mode_var = tk.StringVar(value=MODE_FULL_DAY)
        self.session_var = tk.StringVar(value=SESSION_NAME_FULL_DAY)
        # Formda düzenlenen oturumlar, kaydedilene kadar burada tutulur; böylece
        # sabah oturumunda yapılan değişiklik öğleden sonra oturumuna geçildiğinde
        # kaybolmaz ve öğleden sonra başlangıcı güncel sabah bitişine göre önerilir.
        self._draft_sessions: list[SessionSchedule] = []
        self._editing_session_name: str | None = None
        ctk.CTkLabel(mode_row, text="Eğitim modeli", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"), anchor="w").grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.session_label = ctk.CTkLabel(mode_row, text="Düzenlenen oturum", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"), anchor="w")
        self.session_label.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self.education_mode_box = ctk.CTkComboBox(
            mode_row, variable=self.education_mode_var, values=list(EDUCATION_MODES),
            state="readonly", height=40, fg_color=INPUT, border_color=BORDER,
            button_color=ACCENT_STRONG, command=self._on_education_mode_changed,
        )
        self.education_mode_box.grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=(3, 0))
        self.session_box = ctk.CTkComboBox(
            mode_row, variable=self.session_var, values=[SESSION_NAME_FULL_DAY], state="disabled",
            height=40, fg_color=INPUT, border_color=BORDER, button_color=ACCENT_STRONG,
            command=self._on_session_changed,
        )
        self.session_box.grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=(3, 0))
        self.day_form_vars = {
            "first_lesson": tk.StringVar(), "lesson_count": tk.StringVar(), "lesson_minutes": tk.StringVar(),
            "break_minutes": tk.StringVar(), "lunch_after": tk.StringVar(), "lunch_minutes": tk.StringVar(),
            "student_bell_minutes": tk.StringVar(), "block_sizes": tk.StringVar(),
        }
        fields_grid = ctk.CTkFrame(form, fg_color="transparent")
        fields_grid.pack(fill="x", padx=13, pady=(2, 0))
        fields_grid.columnconfigure((0, 1, 2), weight=1)
        for index, (key, label) in enumerate((
            ("first_lesson", "İlk ders (SS:DD)"), ("lesson_count", "Ders sayısı"),
            ("lesson_minutes", "Ders süresi (dk)"), ("break_minutes", "Teneffüs (dk)"),
            ("lunch_after", "Uzun ara kaçıncı dersten sonra? (0 = yok)"), ("lunch_minutes", "Uzun ara (dk)"),
            ("block_sizes", "Blok düzeni (ör. 2+2+1+1; normal ders için boş)"),
        )):
            field = ctk.CTkFrame(fields_grid, fg_color="transparent")
            field.grid(row=index // 3, column=index % 3, sticky="ew", padx=5, pady=4)
            ctk.CTkLabel(field, text=label, text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11, "bold"), anchor="w").pack(fill="x", pady=(0, 2))
            ctk.CTkEntry(field, textvariable=self.day_form_vars[key], height=38, corner_radius=9, fg_color=INPUT, border_color=BORDER, font=ctk.CTkFont("Segoe UI Variable Text", 12)).pack(fill="x")
        self.student_bell_var = tk.BooleanVar(value=True)
        bell_row = ctk.CTkFrame(form, fg_color=SURFACE_ALT, corner_radius=10)
        bell_row.pack(fill="x", padx=18, pady=(8, 0))
        ctk.CTkSwitch(bell_row, text="Öğrenci / öğretmen zili", variable=self.student_bell_var, command=self._toggle_student_offset, progress_color=TEAL, text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold")).pack(side="left", padx=12, pady=10)
        self.student_offset_entry = ctk.CTkEntry(bell_row, textvariable=self.day_form_vars["student_bell_minutes"], width=72, height=34, corner_radius=8, fg_color=INPUT, border_color=BORDER, font=ctk.CTkFont("Segoe UI Variable Text", 12))
        self.student_offset_entry.pack(side="right", padx=12, pady=8)
        self.student_offset_label = ctk.CTkLabel(bell_row, text="Öğrenci zili kaç dakika önce?", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11, "bold"))
        self.student_offset_label.pack(side="right", padx=(8, 0))
        self.block_transition_bell_var = tk.BooleanVar(value=True)
        block_bell_row = ctk.CTkFrame(form, fg_color=SURFACE_ALT, corner_radius=10)
        block_bell_row.pack(fill="x", padx=18, pady=(8, 0))
        ctk.CTkSwitch(
            block_bell_row,
            text="Blok içi sınıf değişim zili",
            variable=self.block_transition_bell_var,
            progress_color=TEAL,
            text_color=INK_SUBTLE,
            font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold"),
        ).pack(side="left", padx=12, pady=10)
        ctk.CTkLabel(
            block_bell_row,
            text="Her ders sınırında MEB teneffüs zilinin 5 saniyelik kısa sürümü",
            text_color=MUTED,
            font=ctk.CTkFont("Segoe UI Variable Text", 11),
        ).pack(side="right", padx=12)
        self.calculate_button = _primary_button(form, "Oturumu hesapla ve kaydet", self._regenerate_schedule, 210)
        self.calculate_button.pack(anchor="e", padx=18, pady=(8, 12))
        self.schedule_admin_buttons.append(self.calculate_button)
        self._load_day_form()

    def _build_calendar(self) -> None:
        self._page_heading(self.calendar_page, "Akademik takvim", "Ders yılı, dönemler, ara tatiller ve Türkiye resmî tatilleri")
        toolbar = ctk.CTkFrame(self.calendar_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.calendar_edit_button = self._action_button(toolbar, "Takvimi düzenle", self._edit_academic_calendar, primary=True, width=140)
        self.calendar_edit_button.pack(side="left")
        ctk.CTkLabel(toolbar, text="Sabit resmî tatiller 2429 sayılı Kanuna göre yerel olarak hesaplanır.", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12)).pack(side="right")
        card = ctk.CTkFrame(self.calendar_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True)
        self.calendar_title_label = ctk.CTkLabel(card, text="", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 22, "bold"), anchor="w")
        self.calendar_title_label.pack(fill="x", padx=22, pady=(22, 4))
        self.calendar_detail_label = ctk.CTkLabel(card, text="", text_color=INK_SUBTLE, justify="left", anchor="nw", font=ctk.CTkFont("Segoe UI Variable Text", 13), wraplength=760)
        self.calendar_detail_label.pack(fill="x", padx=22, pady=(8, 12))
        # Takvim yokken ya da ders yılı bitmişken görünür (_refresh_calendar).
        self.calendar_template_button = self._action_button(card, "MEB takvim şablonunu yükle", self._load_calendar_template, primary=True, width=230)
        self._refresh_calendar()

    def _build_preflight(self) -> None:
        self._page_heading(self.preflight_page, "Sistem kontrolü", "Ses cihazı, zaman, dosyalar ve yaklaşan törenlerin sağlık denetimi")
        toolbar = ctk.CTkFrame(self.preflight_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(toolbar, text="Sonuçlar otomatik yenilenir", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12)).pack(side="left")
        self._action_button(toolbar, "Yeniden denetle", self._refresh_preflight, primary=True, width=138).pack(side="right")
        # Yalnız otomatik başlatma eksik/bozukken görünür (_render_preflight).
        self.autostart_repair_button = self._action_button(toolbar, "Otomatik başlatmayı onar", self._repair_autostart, width=196)
        self._autostart_status: autostart.AutostartStatus | None = None
        self._autostart_repair_running = False
        table_card = ctk.CTkFrame(self.preflight_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        table_card.pack(fill="both", expand=True)
        self.preflight_tree = ttk.Treeview(
            table_card,
            columns=("status", "title", "detail"),
            show="headings",
        )
        for key, label, width in (("status", "Durum", 90), ("title", "Kontrol", 190), ("detail", "Açıklama", 540)):
            self.preflight_tree.heading(key, text=label)
            self.preflight_tree.column(key, width=width, anchor="w")
        self.preflight_tree.tag_configure("kritik", foreground=resolve(CRITICAL))
        self.preflight_tree.tag_configure("uyarı", foreground=resolve(WARNING))
        self.preflight_tree.tag_configure("iyi", foreground=resolve(SUCCESS))
        self.preflight_tree.pack(fill="both", expand=True, padx=1, pady=1)

    def _build_rules(self) -> None:
        self._page_heading(self.rules_page, "Tatil ve törenler", "Tatilleri, telafi günlerini, sınav haftalarını ve tören akışlarını yönetin")
        toolbar = ctk.CTkFrame(self.rules_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.rule_admin_buttons = [
            self._action_button(toolbar, "İstisna ekle", self._add_rule, primary=True, width=126),
            self._action_button(toolbar, "Tören planla", self._add_ceremony, primary=True, width=126),
            self._action_button(toolbar, "Sınav planla", self._add_exam, primary=True, width=126),
        ]
        for index, button in enumerate(self.rule_admin_buttons):
            button.pack(side="left", padx=(0 if index == 0 else 8, 0))
        # Seçime bağlı düğmeler: bir satır seçilmeden etkinleşmez (_update_rule_buttons).
        self.rule_edit_button = self._action_button(toolbar, "Düzenle", self._edit_rule)
        self.rule_edit_button.pack(side="left", padx=(24, 0))
        self.rule_delete_button = self._action_button(toolbar, "Sil", self._delete_rule, width=80, destructive=True)
        self.rule_delete_button.pack(side="left", padx=(8, 0))
        ctk.CTkLabel(
            toolbar,
            text="Tatilin ilk ve son günü programa dâhildir.",
            text_color=MUTED,
            font=ctk.CTkFont("Segoe UI Variable Text", 11),
        ).pack(side="right")
        table_card = ctk.CTkFrame(self.rules_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        table_card.pack(fill="both", expand=True)
        self.rules_tree = ttk.Treeview(
            table_card,
            columns=("name", "type", "start", "end", "target"),
            show="headings",
            selectmode="browse",
        )
        for key, label, width in (
            ("name", "Ad", 250),
            ("type", "Tür", 150),
            ("start", "Başlangıç", 110),
            ("end", "Bitiş", 110),
            ("target", "Uygulanacak gün", 140),
        ):
            self.rules_tree.heading(key, text=label)
            self.rules_tree.column(key, width=width, anchor="w")
        self.rules_tree.pack(fill="both", expand=True, padx=1, pady=1)
        self.rules_tree.bind("<Double-1>", lambda event: self._edit_rule())
        self.rules_tree.bind("<<TreeviewSelect>>", lambda event: self._update_rule_buttons())
        self.rules_empty_label = ctk.CTkLabel(
            table_card,
            text=(
                "Henüz tatil, sınav ya da tören eklenmedi.\n\n"
                "Resmî tatiller ve ara tatiller Akademik takvim sayfasından gelir. Buraya okulunuza özel "
                "günleri ekleyin: “İstisna ekle” ile tatil, telafi veya kısaltılmış gün; “Tören planla” ile "
                "İstiklâl Marşı ve 10 Kasım akışı; “Sınav planla” ile sınav haftası anonsları."
            ),
            text_color=MUTED,
            fg_color=SURFACE,
            justify="center",
            wraplength=620,
            font=ctk.CTkFont("Segoe UI Variable Text", 13),
        )

    def _build_sounds(self) -> None:
        self._page_heading(self.sounds_page, "Sesler ve sirenler", "Paketle gelen MEB zillerini kullanın, kayıtları değiştirin ve tören akışlarını deneyin")
        toolbar = ctk.CTkFrame(self.sounds_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.sound_admin_buttons = [
            self._action_button(toolbar, "Dosya seç", self._assign_selected_sound),
            self._action_button(toolbar, "Varsayılana döndür", self._download_selected_sound, width=154),
            self._action_button(toolbar, "Kaynağı aç", self._open_selected_source),
        ]
        for index, button in enumerate(self.sound_admin_buttons):
            button.pack(side="left", padx=(0 if index == 0 else 8, 0))
        self._action_button(toolbar, "■  Sesi durdur", self._stop_audio, danger=True, width=124).pack(side="right")
        self._action_button(toolbar, "Seçili sesi dene", self._play_selected_sound, primary=True, width=138).pack(side="right", padx=(0, 8))

        music_card = ctk.CTkFrame(self.sounds_page, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        music_card.pack(fill="x", pady=(0, 12))
        self.recess_music_enabled_var = tk.BooleanVar(value=self.config.recess_music_enabled)
        self.recess_music_volume_var = tk.StringVar(value=str(self.config.recess_music_volume))
        self.recess_music_labels = {
            "Bach — Do Majör Prelüd": "muzik_bach_prelud",
            "Beethoven — Neşeye Övgü": "muzik_ode_to_joy",
        }
        current_music_label = next(
            (label for label, sound_id in self.recess_music_labels.items() if sound_id == self.config.recess_music_track),
            next(iter(self.recess_music_labels)),
        )
        self.recess_music_track_var = tk.StringVar(value=current_music_label)
        ctk.CTkSwitch(music_card, text="Teneffüste hafif müzik", variable=self.recess_music_enabled_var, progress_color=TEAL, text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Text", 12, "bold")).pack(side="left", padx=(14, 10), pady=12)
        ctk.CTkComboBox(music_card, variable=self.recess_music_track_var, values=list(self.recess_music_labels), state="readonly", width=230, height=38, fg_color=INPUT, border_color=BORDER, button_color=ACCENT_STRONG).pack(side="left", padx=6, pady=10)
        ctk.CTkLabel(music_card, text="Ses %", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 11, "bold")).pack(side="left", padx=(12, 4))
        ctk.CTkEntry(music_card, textvariable=self.recess_music_volume_var, width=55, height=38, fg_color=INPUT, border_color=BORDER).pack(side="left", pady=10)
        self.recess_music_save_button = self._action_button(music_card, "Müzik ayarını kaydet", self._save_recess_music_settings, primary=True, width=154)
        self.recess_music_save_button.pack(side="right", padx=12, pady=10)
        ctk.CTkLabel(music_card, text="Güvenli üst sınır %40", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 10)).pack(side="right", padx=4)

        table_card = ctk.CTkFrame(self.sounds_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        table_card.pack(fill="both", expand=True)
        self.sound_tree = ttk.Treeview(table_card, columns=("category", "label", "file", "source"), show="headings", height=10, selectmode="browse")
        for key, label, width in (
            ("category", "Grup", 110),
            ("label", "Ses", 260),
            ("file", "Dosya durumu", 220),
            ("source", "Resmî kaynak", 180),
        ):
            self.sound_tree.heading(key, text=label)
            self.sound_tree.column(key, width=width, anchor="w")
        self.sound_tree.pack(fill="both", expand=True, padx=1, pady=1)
        self.sound_tree.bind("<Double-1>", lambda event: self._play_selected_sound())

        scenarios = ctk.CTkFrame(self.sounds_page, fg_color="transparent")
        scenarios.pack(fill="x", pady=(12, 0))
        ceremony = ctk.CTkFrame(scenarios, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        ceremony.pack(side="left", fill="both", expand=True, padx=(0, 6))
        ctk.CTkLabel(ceremony, text="Tören provası", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Display", 13, "bold")).pack(side="left", padx=(14, 8), pady=12)
        self.sound_ceremony_buttons = [
            self._action_button(ceremony, "Sözlü marş", lambda: self._confirm_ceremony_sound("istiklal_sozlu", "Sözlü İstiklâl Marşı"), width=100),
            self._action_button(ceremony, "Bando", lambda: self._confirm_ceremony_sound("istiklal_sozsuz", "Bando İstiklâl Marşı"), width=84),
            self._action_button(ceremony, "10 Kasım akışı", self._confirm_november_sequence, width=124),
        ]
        for button in self.sound_ceremony_buttons:
            button.pack(side="left", padx=4, pady=10)
        drills = ctk.CTkFrame(scenarios, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        drills.pack(side="left", fill="both", expand=True, padx=(6, 0))
        ctk.CTkLabel(drills, text="Tatbikat", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Display", 13, "bold")).pack(side="left", padx=(14, 8), pady=12)
        self.drill_buttons = [
            self._action_button(drills, "Deprem", lambda: self._play_drill("tatbikat_deprem"), danger=True, width=82),
            self._action_button(drills, "Tahliye", lambda: self._play_drill("tatbikat_tahliye"), danger=True, width=82),
            self._action_button(drills, "Yangın", lambda: self._play_drill("tatbikat_yangin"), danger=True, width=82),
        ]
        for button in self.drill_buttons:
            button.pack(side="left", padx=4, pady=10)

    def _selected_sound_id(self) -> str | None:
        selected = self.sound_tree.selection()
        if not selected:
            messagebox.showinfo("Seçim gerekli", "Önce bir ses seçin.", parent=self.root)
            return None
        return selected[0]

    def _save_recess_music_settings(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        try:
            volume = int(self.recess_music_volume_var.get().strip())
            if not 0 <= volume <= 40:
                raise ValueError("Teneffüs müziği ses düzeyi %0–40 arasında olmalıdır.")
            track = self.recess_music_labels[self.recess_music_track_var.get()]
        except (ValueError, KeyError) as exc:
            messagebox.showerror("Geçersiz müzik ayarı", str(exc), parent=self.root)
            return
        updated = replace(
            self.config,
            recess_music_enabled=self.recess_music_enabled_var.get(),
            recess_music_volume=volume,
            recess_music_track=track,
        )
        if not self._apply_config(updated):
            return
        if not updated.recess_music_enabled:
            self.recess_music.stop()
        messagebox.showinfo("Teneffüs müziği", "Müzik ayarları kaydedildi.", parent=self.root)

    def _assign_selected_sound(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        sound_id = self._selected_sound_id()
        if sound_id:
            self._choose_sound_file(sound_id)

    def _choose_sound_file(self, sound_id: str) -> None:
        filename = filedialog.askopenfilename(
            parent=self.root,
            title="Ses dosyası seçin",
            filetypes=(("Desteklenen sesler", "*.wav *.mp3 *.flac *.ogg"), ("Tüm dosyalar", "*.*")),
        )
        if not filename:
            return
        destination = self.data_dir / "sesler" / f"{sound_id}.wav"
        # Teneffüs müziği yuvalarında süre sınırı zil/tören sınırından geniştir.
        definition = SOUND_BY_ID.get(sound_id)
        is_music = definition is not None and definition.category == "Teneffüs Müziği"
        try:
            import_audio_file(
                Path(filename),
                destination,
                max_duration_seconds=MAX_MUSIC_DURATION_SECONDS if is_music else None,
            )
        except (OSError, ValueError) as exc:
            messagebox.showerror("Ses dosyası kullanılamadı", str(exc), parent=self.root)
            return
        sounds = dict(self.config.sounds)
        sounds[sound_id] = str(destination.relative_to(self.data_dir)).replace("\\", "/")
        if self._apply_config(replace(self.config, sounds=sounds)):
            log_event(self.logger, "ses_degistirildi", ses=sound_id, kaynak="kullanici_dosyasi")

    def _download_selected_sound(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        sound_id = self._selected_sound_id()
        if not sound_id:
            return
        definition = SOUND_BY_ID[sound_id]
        if definition.source_kind in {"resmi_desene_gore", "kamu_mali_sentez", "uygulama"}:
            relative = self.config.sounds.get(sound_id, f"sesler/{sound_id}.wav")
            destination = self.data_dir / relative
            if not restore_generated_sound(sound_id, destination):
                messagebox.showinfo("Varsayılan yok", "Bu ses için yeniden üretilebilir bir paket varsayılanı bulunmuyor.", parent=self.root)
                return
            self._refresh_sounds()
            log_event(self.logger, "uretilen_ses_geri_yuklendi", ses=sound_id)
            messagebox.showinfo("Ses geri yüklendi", "Çevrimdışı paket varsayılanı yeniden üretildi.", parent=self.root)
            return
        if definition.source_kind in {"meb_paket", "resmi_kayit_paket", "paket_anons"}:
            relative = self.config.sounds.get(sound_id, f"sesler/{sound_id}.wav")
            destination = self.data_dir / relative
            if not restore_bundled_sound(sound_id, destination):
                messagebox.showerror(
                    "Paket sesi bulunamadı",
                    "Gömülü kayıt paket içinde bulunamadı. Kurulumu onarın veya yeniden kurun.",
                    parent=self.root,
                )
                return
            self._refresh_sounds()
            log_event(self.logger, "meb_paket_sesi_geri_yuklendi", ses=sound_id)
            messagebox.showinfo(
                "Ses geri yüklendi",
                "Paketle gelen kayıt yeniden etkinleştirildi.",
                parent=self.root,
            )
            return
        if not definition.official_url:
            messagebox.showinfo("Doğrulanmış dosya yok", "Merkez MEB duyurusu doğrulandı; ancak Bakanlığın ürettiği doğrulanabilir ayrı öğrenci/öğretmen ses dosyası yayımlanmamış. Üçüncü taraf kayıtlar otomatik indirilmez. Elinizde kurumdan alınmış dosya varsa ‘Dosya seç’ ile atayabilirsiniz.", parent=self.root)
            return
        if not messagebox.askyesno(
            "MEB resmî sesini indir",
            f"“{definition.label}” doğrulanmış MEB kurumu adresinden indirilecek ve mevcut sesin yerine atanacaktır.\n\nKullanıcı isterse daha sonra Dosya seç ile değiştirebilir. Devam edilsin mi?",
            parent=self.root,
        ):
            return
        destination = self.data_dir / "sesler" / f"{sound_id}.wav"
        def worker() -> None:
            try:
                download_official_sound(sound_id, destination)
            except (OSError, ValueError) as exc:
                log_event(self.logger, "meb_sesi_indirilemedi", level="kritik", ses=sound_id, hata=str(exc))
                self._post_to_ui(lambda error=str(exc): messagebox.showerror("İndirme başarısız", error, parent=self.root))
                return
            self._post_to_ui(lambda: self._official_download_complete(sound_id, destination))
        threading.Thread(target=worker, name=f"meb-ses-{sound_id}", daemon=True).start()

    def _official_download_complete(self, sound_id: str, destination: Path) -> None:
        sounds = dict(self.config.sounds)
        sounds[sound_id] = str(destination.relative_to(self.data_dir)).replace("\\", "/")
        if not self._apply_config(replace(self.config, sounds=sounds)):
            return
        log_event(self.logger, "ses_degistirildi", ses=sound_id, kaynak="resmi_meb")
        messagebox.showinfo("Ses hazır", "MEB kaynağındaki ses indirildi, doğrulandı ve seçilen yuvaya atandı.", parent=self.root)

    def _open_selected_source(self) -> None:
        sound_id = self._selected_sound_id()
        if not sound_id:
            return
        source = SOUND_BY_ID[sound_id].source_page
        if not source:
            messagebox.showinfo("Kaynak bilgisi", "Bu ses uygulamanın çevrimdışı üretilen uyarı sesidir.", parent=self.root)
            return
        webbrowser.open(source)

    def _play_selected_sound(self) -> None:
        sound_id = self._selected_sound_id()
        if sound_id:
            # Ses listesinden adıyla seçilip dinlenen kayıt: seçim açık onaydır.
            self._manual_play(sound_id, confirmed=True)

    def _play_drill(self, sound_id: str) -> None:
        label = SOUND_BY_ID[sound_id].label
        if messagebox.askyesno("Tatbikat uyarısı", f"{label} alarmı yüksek sesle çalacaktır. Okulun tatbikat prosedürü başlatıldı mı?", parent=self.root):
            self._manual_play(sound_id, confirmed=True)

    def _confirm_ceremony_sound(self, sound_id: str, label: str) -> None:
        if messagebox.askyesno(
            "Tören provası",
            f"{label} okulun ses sisteminden yayınlanacaktır. Yayını başlatmak istiyor musunuz?",
            parent=self.root,
        ):
            self._manual_play(sound_id, confirmed=True)

    def _confirm_november_sequence(self) -> None:
        if messagebox.askyesno(
            "10 Kasım tören provası",
            "Paketle gelen iki dakikalık siren ve İstiklâl Marşı tek parça olarak yayınlanacaktır. Akış başlatılsın mı?",
            parent=self.root,
        ):
            self._manual_sequence(("on_kasim_butun",), "10 Kasım tören provası", confirmed=True)

    def _manual_sequence(self, sound_ids: tuple[str, ...], label: str, *, confirmed: bool = False) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        # Tanımsız ses, meşgul hat ve onay denetimi hizmet katmanındadır;
        # sonuç bildirim kuyruğundan panele düşer.
        self.service.ring_sequence(self._local_actor(), sound_ids, label, confirmed=confirmed)

    def _apply_permissions(self) -> None:
        # İki yönlü çalışır: gözetimsiz açılışta salt görüntülemeyle kurulan
        # uygulama, girişten sonra set_role ile yetki kazanır.
        admin_state = "normal" if self.role == "yonetici" else "disabled"
        for button in (
            self.profile_button,
            self.settings_button,
            self.backup_button,
            *self.schedule_admin_buttons,
            self.calendar_edit_button,
            self.calendar_template_button,
            *self.rule_admin_buttons,
            self.autostart_repair_button,
            *self.sound_admin_buttons,
            self.recess_music_save_button,
            # Panel şeridi (K8): kapatma ve oturum düğmeleri ayar değişikliğidir.
            self.panel_close_button,
            self.panel_sessions_button,
        ):
            button.configure(state=admin_state)
        operator_state = "disabled" if self.role == "goruntuleme" else "normal"
        for button in (
            self.manual_student_button,
            self.manual_lesson_button,
            self.manual_break_button,
            self.run_button,
            self.defer_button,
            self.mute_button,
            self.status_resume_button,
            self.status_unmute_button,
            self.status_stop_button,
            *self.drill_buttons,
            *self.sound_ceremony_buttons,
            *self.dashboard_operational_buttons,
        ):
            button.configure(state=operator_state)
        self._update_rule_buttons()
        self._update_session_buttons()

    def _update_session_buttons(self) -> None:
        """Üst çubukta yetkiye göre yalnız anlamlı düğme görünür.

        Salt görüntülemede "Giriş" (PIN ile yetki yükseltme), yetkili oturumda
        "Kilitle" (salt görüntülemeye dönüş). İkisi birlikte görünmez.
        """
        locked = self.role == "goruntuleme"
        shown, hidden = (self.login_button, self.lock_button) if locked else (self.lock_button, self.login_button)
        if hidden.winfo_manager():
            hidden.pack_forget()
        if not shown.winfo_manager():
            shown.pack(side="right", padx=(8, 0), after=self.management_button)

    def set_role(self, role: str) -> None:
        """Çalışan uygulamada yetkiyi değiştirir (gözetimsiz açılış sonrası giriş)."""
        if role == self.role:
            return
        self.role = role
        self.role_label.configure(text=f"  •  {ROLE_LABELS.get(role, role)} profili")
        self._apply_permissions()
        log_event(self.logger, "profil_degisti", profil=role)
        self.root.after(350, self._open_first_run_sound_test)

    def _lock_session(self) -> None:
        """Yetkili oturumu salt görüntülemeye indirir; ziller etkilenmez (7.4)."""
        if self.role == "goruntuleme":
            return
        previous = self.role
        self.set_role("goruntuleme")
        log_event(self.logger, "oturum_kilitlendi", onceki_profil=previous)
        self._enqueue_notice(
            SchedulerNotice(
                "bilgi",
                "Oturum kilitlendi; ziller çalmaya devam ediyor. Yönetim için Giriş düğmesiyle PIN girin.",
            )
        )

    def _open_profile_manager(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        ProfileManager(self.root, self.auth)

    def focus_schedule_page(self) -> None:
        """İlk kurulumdan hemen sonra kullanıcıyı ders zilleri sayfasına alır."""
        self._show_page("program")

    def _open_login(self) -> None:
        dialog = LoginDialog(
            self.root, self.auth, LoginThrottle(self.data_dir / "giris-denemeleri.json")
        )
        self.root.wait_window(dialog)
        if dialog.result is not None:
            self.set_role(dialog.result)

    def _build_logs(self) -> None:
        self._page_heading(self.logs_page, "Olay günlüğü", "Çalınan, kaçırılan ve yedek sesle tamamlanan olayların teknik kaydı")
        toolbar = ctk.CTkFrame(self.logs_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self._action_button(toolbar, "Yenile", self._refresh_logs, primary=True, width=86).pack(side="left")
        self._action_button(toolbar, "Dışa aktar", self._export_logs).pack(side="left", padx=8)
        self._action_button(toolbar, "Pilot denetimi", self._analyze_pilot_logs, width=126).pack(side="left")
        self.log_filter_var = tk.StringVar(value="Tümü")
        self._log_filter_codes = {"Tümü": "tumu", "Uyarılar": "uyari", "Kritik": "kritik", "Panel": "panel"}
        ctk.CTkSegmentedButton(
            toolbar,
            values=list(self._log_filter_codes),
            variable=self.log_filter_var,
            command=lambda _value: self._apply_log_filter(),
            height=36,
            corner_radius=10,
            fg_color=SURFACE_ALT,
            selected_color=ACCENT_STRONG,
            selected_hover_color=ACCENT_HOVER,
            unselected_color=SURFACE_ALT,
            unselected_hover_color=HOVER,
            text_color=INK_SUBTLE,
            font=ui_font(11, "bold"),
        ).pack(side="right")
        # textvariable verilirse CTkEntry ipucu metnini hiç göstermez; giriş
        # doğrudan dinlenir. İpucu etkinken get() "" döndürür.
        self.log_search_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Günlükte ara…",
            width=210,
            height=36,
            corner_radius=10,
            fg_color=INPUT,
            border_color=BORDER,
            font=ui_font(12),
        )
        self.log_search_entry.pack(side="right", padx=(0, 10))
        self.log_search_entry.bind("<KeyRelease>", lambda _event: self._apply_log_filter(), add="+")
        # X11'de orta tıkla yapıştırma tuş olayı üretmez; metin sınıf
        # bağlamasıyla eklendikten sonra süzmek için after_idle kullanılır.
        self.log_search_entry.bind(
            "<<PasteSelection>>", lambda _event: self.root.after_idle(self._apply_log_filter), add="+"
        )
        self._log_records: list[tuple[str, str, str, str]] = []
        log_card = ctk.CTkFrame(self.logs_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        log_card.pack(fill="both", expand=True)
        self.log_text = ctk.CTkTextbox(log_card, wrap="none", state="disabled", font=mono_font(11), fg_color=SURFACE, text_color=INK_SUBTLE, border_width=0, corner_radius=14)
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)

    def _build_about(self) -> None:
        self._page_heading(self.about_page, "Hakkında ve Lisans", "Programın geliştiricisi, iletişim bilgileri ve kullanım koşulları")

        identity = ctk.CTkFrame(self.about_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        identity.pack(fill="x", pady=(0, 14))
        self._about_brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(76, 76))
        ctk.CTkLabel(identity, text="", image=self._about_brand_image, width=76, height=76).pack(side="left", padx=(22, 16), pady=20)
        identity_text = ctk.CTkFrame(identity, fg_color="transparent")
        identity_text.pack(side="left", fill="both", expand=True, pady=20)
        ctk.CTkLabel(identity_text, text="Okul Zili", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 24, "bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(identity_text, text=f"Sürüm {__version__} · Çevrimdışı okul zili ve anons sistemi", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w").pack(fill="x", pady=(4, 0))

        updates = ctk.CTkFrame(self.about_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        updates.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(updates, text="Güncellemeler", text_color=ACCENT, font=ctk.CTkFont("Segoe UI Variable Display", 16, "bold"), anchor="w").pack(fill="x", padx=22, pady=(18, 5))
        self.update_status_label = ctk.CTkLabel(updates, text="", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Text", 14, "bold"), anchor="w", justify="left", wraplength=900)
        self.update_status_label.pack(fill="x", padx=22)
        update_row = ctk.CTkFrame(updates, fg_color="transparent")
        update_row.pack(fill="x", padx=22, pady=(10, 6))
        self.update_check_button = self._action_button(update_row, "Şimdi denetle", self._check_updates_now, primary=True, width=130)
        self.update_check_button.pack(side="left")
        self._action_button(update_row, "İndirme sayfası ↗", lambda: webbrowser.open(DOWNLOAD_PAGE), width=150).pack(side="left", padx=8)
        ctk.CTkLabel(
            updates,
            text=(
                "Denetim yalnız okulapp.org'dan en son sürümün numarasını okur; okul, kişi ya da bilgisayar bilgisi "
                "gönderilmez ve hiçbir şey kendiliğinden indirilip kurulmaz. Haftalık otomatik denetim Yönetim → "
                "Okul ve cihaz ayarları'ndan kapatılabilir."
            ),
            text_color=MUTED,
            font=ctk.CTkFont("Segoe UI Variable Text", 12),
            anchor="w",
            justify="left",
            wraplength=900,
        ).pack(fill="x", padx=22, pady=(4, 18))
        self._render_update_status()

        developer = ctk.CTkFrame(self.about_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        developer.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(developer, text="Geliştirici", text_color=ACCENT, font=ctk.CTkFont("Segoe UI Variable Display", 16, "bold"), anchor="w").pack(fill="x", padx=22, pady=(18, 5))
        ctk.CTkLabel(developer, text=DEVELOPER_NAME, text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 19, "bold"), anchor="w").pack(fill="x", padx=22)
        email_button = self._action_button(developer, f"✉  {DEVELOPER_EMAIL}", lambda: webbrowser.open(f"mailto:{DEVELOPER_EMAIL}"), primary=True, width=230)
        email_button.pack(anchor="w", padx=22, pady=(10, 10))
        ctk.CTkLabel(developer, text="Talep, öneri, hata bildirimi ve şikâyetlerinizi bu e-posta adresine iletebilirsiniz.", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w", justify="left", wraplength=900).pack(fill="x", padx=22, pady=(0, 18))

        license_card = ctk.CTkFrame(self.about_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        license_card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(license_card, text="Ücretsiz ve ticari olmayan kullanım", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 20, "bold"), anchor="w").pack(fill="x", padx=22, pady=(20, 8))
        ctk.CTkLabel(license_card, text=f"Bu sürüm {LICENSE_NAME} ile sunulur. Eğitim kurumları, kamu kurumları, kâr amacı gütmeyen kuruluşlar ve bireyler programı ticari olmayan amaçlarla kullanabilir, değiştirebilir ve lisans koşullarına uyarak dağıtabilir.", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Text", 13), anchor="w", justify="left", wraplength=980).pack(fill="x", padx=22)
        warning = ctk.CTkFrame(license_card, fg_color=WARNING_BG, corner_radius=12)
        warning.pack(fill="x", padx=22, pady=16)
        ctk.CTkLabel(warning, text="Program ücretle dağıtılamaz veya ücretli bir ürünün, teknik destek paketinin, barındırılan ya da yönetilen hizmetin parçası olarak sunulamaz. Ticari kullanım için geliştiriciden ayrıca yazılı ticari lisans alınmalıdır.", text_color=WARNING_TEXT, font=ctk.CTkFont("Segoe UI Variable Text", 13, "bold"), anchor="w", justify="left", wraplength=940).pack(fill="x", padx=16, pady=14)
        link_row = ctk.CTkFrame(license_card, fg_color="transparent")
        link_row.pack(fill="x", padx=22, pady=(0, 14))
        self._action_button(link_row, "Lisansın resmî metni ↗", lambda: webbrowser.open(LICENSE_URL), primary=True, width=174).pack(side="left")
        ctk.CTkLabel(link_row, text="Bağlayıcı koşullar aşağıdaki İngilizce metindir.", text_color=MUTED, font=ctk.CTkFont("Segoe UI Variable Text", 12)).pack(side="left", padx=14)
        license_text = ctk.CTkTextbox(license_card, height=290, wrap="word", fg_color=SURFACE_ALT, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, corner_radius=12, font=ctk.CTkFont("Cascadia Mono", 12))
        license_text.pack(fill="x", padx=22, pady=(0, 22))
        license_text.insert("1.0", _read_primary_license())
        license_text.configure(state="disabled")

        third_party = ctk.CTkFrame(self.about_page, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        third_party.pack(fill="x", pady=(0, 20))
        ctk.CTkLabel(third_party, text="Üçüncü taraf bileşenleri", text_color=INK, font=ctk.CTkFont("Segoe UI Variable Display", 17, "bold"), anchor="w").pack(fill="x", padx=22, pady=(18, 6))
        ctk.CTkLabel(third_party, text="Pillow, CustomTkinter, miniaudio, six ve pystray kendi lisans koşullarıyla dağıtılır. İlgili lisans metinleri kurulum paketindeki Belgeler/Lisanslar klasöründe korunur. Sınav anonslarının sesi: ElevenLabs (elevenlabs.io), ticari olmayan kullanım; ayrıntı Belgeler/SES-KAYNAKLARI.md ve NOTICE.", text_color=INK_SUBTLE, font=ctk.CTkFont("Segoe UI Variable Text", 12), anchor="w", justify="left", wraplength=980).pack(fill="x", padx=22, pady=(0, 18))

    def _refresh_all(self) -> None:
        self._refresh_schedule()
        self._refresh_calendar()
        self._refresh_rules()
        self._refresh_sounds()
        self._refresh_preflight()
        self._refresh_logs()
        self._refresh_dashboard()

    def _refresh_dashboard(self) -> None:
        if self._dashboard_after_id is not None:
            try:
                self.root.after_cancel(self._dashboard_after_id)
            except tk.TclError:
                pass
            self._dashboard_after_id = None
        # finally bloğu döngüyü her koşulda yeniden planlar; tek bir istisna
        # saat ve tepsi güncellemesini kalıcı olarak durduramaz.
        try:
            now = datetime.now()
            self.clock_label.configure(text=now.strftime("%d.%m.%Y  %H:%M:%S"))
            self.hero_clock.configure(text=now.strftime("%H:%M:%S"))
            self.hero_date.configure(
                text=f"{now.day} {MONTHS[now.month - 1]} {now.year} {WEEKDAYS[now.weekday()]}"
            )
            next_event = self.scheduler.next_event(now)
            muted = self.scheduler.state.is_muted(now)
            paused = not self.scheduler_running
            next_is_today = bool(next_event and next_event.scheduled_at.date() == now.date())
            next_when = ""
            if next_event:
                next_when = (
                    next_event.scheduled_at.strftime("%H:%M")
                    if next_is_today
                    else f"{WEEKDAYS[next_event.scheduled_at.weekday()]}, "
                    f"{next_event.scheduled_at.strftime('%d.%m.%Y %H:%M')}"
                )
            if paused:
                self.next_heading_label.configure(text="ZİLLER DURAKLATILDI", text_color="#FEE4E2")
                self.next_label.configure(text="Duraklatıldı")
                self.next_detail.configure(
                    text=(
                        f"Sıradaki ({next_when} · {next_event.label}) "
                        "sürdürülene kadar çalmayacak."
                        if next_event
                        else "Otomatik ziller duraklatıldı; sürdürmeyi unutmayın."
                    )
                )
                tray_title = (
                    f"Okul Zili — Ziller duraklatıldı · Sonraki: {next_when} {next_event.label}"
                    if next_event
                    else "Okul Zili — Ziller duraklatıldı"
                )
            elif muted:
                self.next_heading_label.configure(text="BUGÜN SESSİZDE", text_color="#FFE6A3")
                self.next_label.configure(text="Bugün zil çalmayacak")
                # Sessize alma gün sonunda biter: sıradaki olay başka bir
                # gündeyse "sessize alındı" denmez, o zil normal çalar.
                if next_event and next_is_today:
                    muted_detail = f"Planlı sıradaki: {next_when} · {next_event.label} (sessize alındı)."
                elif next_event:
                    muted_detail = (
                        f"Bugün kalan zil yok. Sıradaki: {next_when} · {next_event.label} (normal çalar)."
                    )
                else:
                    muted_detail = "Gün sonuna kadar planlı zil, anons ve tören çalmayacak."
                self.next_detail.configure(text=muted_detail)
                tray_title = "Okul Zili — Bugün zil çalma açık"
            elif next_event:
                self.next_heading_label.configure(text="SONRAKİ ZİL", text_color="#99F6E4")
                self.next_label.configure(text=next_event.scheduled_at.strftime("%H:%M"))
                countdown = format_countdown((next_event.scheduled_at - now).total_seconds())
                weekday = WEEKDAYS[next_event.scheduled_at.weekday()]
                when_text = (
                    countdown
                    if next_event.scheduled_at.date() == now.date()
                    else f"{weekday}, {next_event.scheduled_at.strftime('%d.%m.%Y')} ({countdown})"
                )
                self.next_detail.configure(text=f"{next_event.label} · {when_text}")
                tray_title = f"Okul Zili — Sonraki: {next_when} {next_event.label}"
            else:
                self.next_heading_label.configure(text="SONRAKİ ZİL", text_color="#99F6E4")
                self.next_label.configure(text="Planlanmış zil yok")
                self.next_detail.configure(text="Önümüzdeki yedi gün içinde etkin olay bulunamadı.")
                tray_title = "Okul Zili — Planlanmış zil yok"
            self.tray.update_status(
                tray_title,
                critical=self.alerts.has_critical,
                paused=paused,
                muted=muted,
            )
            # Duraklatma ve sessize alma düğmeleri aktifken belirgin renge geçer
            # ki kullanıcı zilleri durdurduğunu ekrana bakınca hemen fark etsin.
            # Biçim yalnız durum değişince uygulanır (CTkButton.configure her
            # çağrıda düğmeyi baştan çizer; saniyelik döngüde boşa iş olur).
            if (paused, muted) != self._action_buttons_key:
                self._action_buttons_key = (paused, muted)
                self._style_action_buttons(paused=paused, muted=muted)
            self._render_operational_status(paused=paused, muted=muted)
            self._render_panel_badge()
            self._poll_panel_alarm()
        finally:
            try:
                self._dashboard_after_id = self.root.after(1000, self._refresh_dashboard)
            except tk.TclError:
                # Pencere kapatılırken bekleyen çağrı: yeniden planlama gereksiz.
                self._dashboard_after_id = None

    def _style_action_buttons(self, *, paused: bool, muted: bool) -> None:
        if paused:
            self.run_button.configure(
                text="▶  Zilleri sürdür",
                fg_color=DANGER,
                hover_color=DANGER_HOVER,
                text_color="#FFFFFF",
                border_width=0,
            )
        else:
            self.run_button.configure(
                text="‖  Zilleri duraklat",
                fg_color=SURFACE,
                hover_color=HOVER,
                text_color=INK_SUBTLE,
                border_width=1,
                border_color=BORDER,
            )
        if muted:
            self.mute_button.configure(
                text="Bugünkü sessize almayı kaldır",
                fg_color=WARNING_BG,
                hover_color=HOVER,
                text_color=WARNING_TEXT,
                border_width=1,
                border_color=WARNING,
            )
        else:
            self.mute_button.configure(
                text="Bugün zil çalma",
                fg_color=SURFACE,
                hover_color=HOVER,
                text_color=INK_SUBTLE,
                border_width=1,
                border_color=BORDER,
            )

    def _refresh_schedule(self) -> None:
        for item in self.schedule_tree.get_children():
            self.schedule_tree.delete(item)
        weekday = WEEKDAYS.index(self.day_var.get())
        events = self.config.weekly_schedule.get(weekday, ())
        starts = sorted((item for item in events if item.event_type is EventType.LESSON_START), key=lambda item: item.at)
        # The whole page owns vertical scrolling.  Keep every result row visible
        # so the table never creates a second, hard-to-reach scroll region.
        self.schedule_tree.configure(height=max(1, len(starts)))
        ends_by_session = {
            session_id: sorted(
                (item for item in events if item.event_type is EventType.LESSON_END and item.session == session_id),
                key=lambda item: item.at,
            )
            for session_id in {item.session for item in starts}
        }
        preparations_by_session = {
            session_id: sorted(
                (item for item in events if item.event_type is EventType.PREPARATION and item.session == session_id),
                key=lambda item: item.at,
            )
            for session_id in {item.session for item in starts}
        }
        transitions_by_session = {
            session_id: sorted(
                (item for item in events if item.event_type is EventType.BLOCK_TRANSITION and item.session == session_id),
                key=lambda item: item.at,
            )
            for session_id in {item.session for item in starts}
        }
        settings = self.config.day_schedules.get(weekday)
        session_settings = {
            item.session_id: item for item in settings.effective_sessions
        } if settings else {}
        session_positions: dict[str, int] = {}
        for index, start in enumerate(starts):
            position = session_positions.get(start.session, 0)
            session_positions[start.session] = position + 1
            preparations = preparations_by_session.get(start.session, [])
            ends = ends_by_session.get(start.session, [])
            student = preparations[position].at.strftime("%H:%M") if position < len(preparations) else "—"
            end = ends[position].at.strftime("%H:%M") if position < len(ends) else "—"
            transition = "—"
            if position < len(ends):
                internal = [
                    item.at.strftime("%H:%M")
                    for item in transitions_by_session.get(start.session, [])
                    if start.at < item.at < ends[position].at
                ]
                transition = ", ".join(internal) if internal else "—"
            session = session_settings.get(start.session)
            if session is None or position == len(session.effective_blocks) - 1:
                next_break = "—"
            else:
                completed = sum(session.effective_blocks[: position + 1])
                next_break = (
                    f"Uzun ara · {session.lunch_minutes} dk"
                    if completed == session.lunch_after
                    else f"{session.break_minutes} dk"
                )
            row_label = start.label.removesuffix(" öğretmen zili")
            self.schedule_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(row_label, student, start.at.strftime("%H:%M"), transition, end, next_break),
                tags=("oddrow" if index % 2 else "evenrow",),
            )

    def _on_day_changed(self) -> None:
        self._load_day_form()
        self._refresh_schedule()

    def _on_education_mode_changed(self, selected: str) -> None:
        if not self._capture_session_from_form():
            # Geçersiz değerlerle mod değiştirmek taslağı bozar; kullanıcı
            # düzeltene kadar önceki modda kalınır.
            self.education_mode_var.set(
                MODE_DUAL if len(self._draft_sessions) > 1 else MODE_FULL_DAY
            )
            return
        if selected == MODE_DUAL:
            if len(self._draft_sessions) < 2:
                # Öğleden sonra oturumu, formdaki güncel sabah değerlerinden
                # türetilir; böylece varsayılan saatlerle çakışma oluşmaz.
                self._draft_sessions = list(
                    build_dual_sessions(self._selected_draft_session())
                )
            self._set_session_picker(dual=True)
            self.session_var.set(SESSION_NAME_MORNING)
        else:
            base = self._selected_draft_session()
            self._draft_sessions = [
                replace(base, session_id="normal", name=SESSION_NAME_FULL_DAY)
            ]
            self._set_session_picker(dual=False)
            self.session_var.set(SESSION_NAME_FULL_DAY)
        self._show_draft_session()

    def _on_session_changed(self, _selected: str) -> None:
        if not self._capture_session_from_form():
            if self._editing_session_name is not None:
                self.session_var.set(self._editing_session_name)
            return
        self._show_draft_session()

    def _selected_draft_session(self) -> SessionSchedule:
        name = self.session_var.get()
        for item in self._draft_sessions:
            if item.name == name:
                return item
        return self._draft_sessions[0]

    def _session_from_form(self, name: str) -> SessionSchedule:
        """Formdaki değerlerden tek bir oturum üretir; geçersizse hata yükseltir."""
        value = lambda key: self.day_form_vars[key].get().strip()
        block_text = value("block_sizes").replace(",", "+").replace(" ", "")
        try:
            block_sizes = (
                tuple(int(item) for item in block_text.split("+") if item)
                if block_text
                else ()
            )
            session = SessionSchedule(
                session_id=SESSION_ID_BY_NAME.get(name, "normal"),
                name=name,
                first_lesson=value("first_lesson"),
                lesson_count=int(value("lesson_count")),
                lesson_minutes=int(value("lesson_minutes")),
                break_minutes=int(value("break_minutes")),
                lunch_after=int(value("lunch_after")),
                lunch_minutes=int(value("lunch_minutes")),
                student_bell_enabled=self.student_bell_var.get(),
                student_bell_minutes=int(value("student_bell_minutes") or "2"),
                block_sizes=block_sizes,
                block_transition_bell_enabled=self.block_transition_bell_var.get(),
            )
        except ValueError as exc:
            raise ValueError(
                "Sayısal alanlara yalnız tam sayı girin; blok düzeni 2+2+1 biçimindedir."
            ) from exc
        errors = session.validate(f"{name}: ")
        if errors:
            raise ValueError("\n".join(errors))
        return session

    def _capture_session_from_form(self, *, warn: bool = True) -> bool:
        """Formdaki değerleri düzenlenen oturuma yazar; geçersizse False döner."""
        if not self._draft_sessions or self._editing_session_name is None:
            return True
        try:
            session = self._session_from_form(self._editing_session_name)
        except ValueError as exc:
            if warn:
                messagebox.showerror("Geçersiz ders akışı", str(exc), parent=self.root)
            return False
        for index, item in enumerate(self._draft_sessions):
            if item.name == self._editing_session_name:
                self._draft_sessions[index] = session
                return True
        self._draft_sessions[0] = session
        return True

    def _show_draft_session(self) -> None:
        session = self._selected_draft_session()
        self._editing_session_name = session.name
        for key in ("first_lesson", "lesson_count", "lesson_minutes", "break_minutes", "lunch_after", "lunch_minutes", "student_bell_minutes"):
            self.day_form_vars[key].set(str(getattr(session, key)))
        self.day_form_vars["block_sizes"].set(
            "+".join(str(item) for item in session.block_sizes)
        )
        self.student_bell_var.set(session.student_bell_enabled)
        self.block_transition_bell_var.set(session.block_transition_bell_enabled)
        self._toggle_student_offset()

    def _load_day_form(self) -> None:
        """Seçili günün kayıtlı ders akışını forma ve taslağa yükler."""
        if not hasattr(self, "day_form_vars"):
            return
        weekday = WEEKDAYS.index(self.day_var.get())
        schedule = self.config.day_schedules.get(weekday) or DaySchedule(student_bell_enabled=False)
        sessions = list(schedule.effective_sessions)
        dual = len(sessions) > 1
        if dual:
            sessions = [
                replace(sessions[0], session_id="sabah", name=SESSION_NAME_MORNING),
                replace(sessions[1], session_id="ogle", name=SESSION_NAME_AFTERNOON),
                *sessions[2:],
            ]
        else:
            sessions = [
                replace(sessions[0], session_id="normal", name=SESSION_NAME_FULL_DAY)
            ]
        self._draft_sessions = sessions
        self._editing_session_name = None
        self.education_mode_var.set(MODE_DUAL if dual else MODE_FULL_DAY)
        self._set_session_picker(dual)
        self.session_var.set(SESSION_NAME_MORNING if dual else SESSION_NAME_FULL_DAY)
        self._show_draft_session()

    def _set_session_picker(self, dual: bool) -> None:
        """Oturum seçici yalnız ikili eğitimde anlamlıdır; tam günde gizlenir."""
        if dual:
            self.session_box.configure(values=list(DUAL_SESSION_NAMES), state="readonly")
            self.education_mode_box.grid_configure(columnspan=1, padx=(0, 5))
            self.session_label.grid()
            self.session_box.grid()
        else:
            self.session_box.configure(values=[SESSION_NAME_FULL_DAY], state="disabled")
            self.session_label.grid_remove()
            self.session_box.grid_remove()
            self.education_mode_box.grid_configure(columnspan=2, padx=0)

    def _toggle_student_offset(self) -> None:
        state = "normal" if self.student_bell_var.get() else "disabled"
        self.student_offset_entry.configure(state=state)
        self.student_offset_label.configure(text_color=MUTED if state == "normal" else BORDER)

    def _draft_day_schedule(self) -> DaySchedule:
        sessions = tuple(self._draft_sessions)
        base = sessions[0]
        return DaySchedule(
            first_lesson=base.first_lesson,
            lesson_count=base.lesson_count,
            lesson_minutes=base.lesson_minutes,
            break_minutes=base.break_minutes,
            lunch_after=base.lunch_after,
            lunch_minutes=base.lunch_minutes,
            student_bell_enabled=base.student_bell_enabled,
            student_bell_minutes=base.student_bell_minutes,
            sessions=sessions if len(sessions) > 1 or base.block_sizes else (),
        )

    def _regenerate_schedule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        if not self._capture_session_from_form():
            return
        schedule = self._draft_day_schedule()
        errors = schedule.validate()
        if errors:
            repaired = (
                repair_session_overlap(schedule)
                if self.education_mode_var.get() == MODE_DUAL
                else None
            )
            if repaired is None:
                messagebox.showerror("Geçersiz ders akışı", "\n".join(errors), parent=self.root)
                return
            # Tipik ikili eğitim hatası: sabah oturumu uzatılınca öğleden sonra
            # oturumu onun içine giriyor. Kullanıcıya hazır çözüm sunulur.
            suggested = repaired.effective_sessions[1].first_lesson
            if not messagebox.askyesno(
                "Oturumlar çakışıyor",
                "Sabah oturumu, öğleden sonra oturumuyla çakışıyor.\n\n"
                f"Öğleden sonra oturumu {suggested} saatinde başlatılsın mı?",
                parent=self.root,
            ):
                return
            schedule = repaired
            self._draft_sessions = list(repaired.effective_sessions)
            self._show_draft_session()
        weekday = WEEKDAYS.index(self.day_var.get())
        schedules = dict(self.config.day_schedules)
        schedules[weekday] = schedule
        weekly = dict(self.config.weekly_schedule)
        # İskelet ayarlardan türetilir; elle eklenen olaylar extra_events'te
        # ayrı durduğundan burada koruma filtresi gerekmez.
        weekly[weekday] = generate_from_day_schedule(schedule)
        self._apply_config(
            replace(
                self.config,
                day_schedules=schedules,
                weekly_schedule=weekly,
                preparation_enabled=any(
                    session.student_bell_enabled
                    for item in schedules.values()
                    for session in item.effective_sessions
                ),
            )
        )
        self._load_day_form()

    def _reset_schedule(self) -> None:
        """Zil saatlerini ve periyotları sıfırlayıp yeniden oluşturur."""
        if not self._require_permission("yapilandir"):
            return
        weekday = WEEKDAYS.index(self.day_var.get())
        ScheduleResetDialog(
            self.root,
            weekday,
            self.config.day_schedules.get(weekday),
            self._apply_schedule_reset,
        )

    def _apply_schedule_reset(
        self,
        clear_days: tuple[int, ...],
        build_days: tuple[int, ...],
        schedule: DaySchedule,
        clear_extra_events: bool,
    ) -> None:
        try:
            updated = reset_weekly_schedule(
                self.config,
                schedule=schedule,
                build_days=build_days,
                clear_days=clear_days,
                clear_extra_events=clear_extra_events,
            )
        except ValueError as exc:
            messagebox.showerror("Zil programı sıfırlanamadı", str(exc), parent=self.root)
            return
        if not self._apply_config(updated):
            return
        log_event(
            self.logger,
            "zil_programi_sifirlandi",
            gunler=list(build_days),
            ek_olaylar_silindi=clear_extra_events,
        )
        self._load_day_form()
        self._enqueue_notice(
            SchedulerNotice(
                "bilgi", "Zil programı sıfırlandı ve seçilen günler yeniden oluşturuldu."
            )
        )

    def _copy_schedule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        source_day = WEEKDAYS.index(self.day_var.get())
        def apply(targets: tuple[int, ...]) -> None:
            updated = copy_schedule_to_days(self.config, source_day, targets)
            if not self._apply_config(updated, show_error=False):
                raise ConfigError("Program diske kaydedilemedi; mevcut ayarlar değiştirilmedi.")
        CopyScheduleDialog(self.root, source_day, apply)

    def _edit_lesson_events(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        selected = self.schedule_tree.selection()
        if not selected:
            return
        weekday = WEEKDAYS.index(self.day_var.get())
        lesson_index = int(selected[0])
        day_events = self.config.weekly_schedule.get(weekday, ())
        starts = [(index, item) for index, item in enumerate(day_events) if item.event_type is EventType.LESSON_START]
        if lesson_index >= len(starts):
            return
        teacher_index, teacher = starts[lesson_index]
        same_session_starts = [item for item in starts if item[1].session == teacher.session]
        session_position = next(
            index for index, item in enumerate(same_session_starts) if item[0] == teacher_index
        )
        ends = [
            (index, item) for index, item in enumerate(day_events)
            if item.event_type is EventType.LESSON_END and item.session == teacher.session
        ]
        students = [
            (index, item) for index, item in enumerate(day_events)
            if item.event_type is EventType.PREPARATION and item.session == teacher.session
        ]
        end_index, lesson_end = ends[session_position] if session_position < len(ends) else (None, None)
        student_index, student = students[session_position] if session_position < len(students) else (None, None)
        def save(new_student: EventSpec | None, new_teacher: EventSpec, new_end: EventSpec | None) -> None:
            items = list(day_events)
            items[teacher_index] = new_teacher
            if end_index is not None and new_end is not None:
                items[end_index] = new_end
            if student_index is not None and new_student is not None:
                items[student_index] = new_student
            removals = []
            if student_index is not None and new_student is None:
                removals.append(student_index)
            if end_index is not None and new_end is None:
                removals.append(end_index)
            for index in sorted(removals, reverse=True):
                del items[index]
            if student_index is None and new_student is not None:
                items.append(new_student)
            if end_index is None and new_end is not None:
                items.append(new_end)
            weekly = dict(self.config.weekly_schedule)
            weekly[weekday] = sort_specs(items)
            self._apply_config(replace(self.config, weekly_schedule=weekly))
        def normalize_student(new_student: EventSpec | None, new_teacher: EventSpec, new_end: EventSpec | None) -> None:
            if new_student is None and student is None:
                student_text = dialog.student_var.get().strip()
                if student_text:
                    new_student = EventSpec(
                        time.fromisoformat(student_text), EventType.PREPARATION,
                        teacher.label.replace("öğretmen zili", "öğrenci zili"),
                        "ogrenci", session=teacher.session,
                    )
            if new_end is None and lesson_end is None:
                end_text = dialog.end_var.get().strip()
                if end_text:
                    new_end = EventSpec(
                        time.fromisoformat(end_text), EventType.LESSON_END,
                        teacher.label.replace("öğretmen zili", "bitişi"),
                        "teneffus", session=teacher.session,
                    )
            save(new_student, new_teacher, new_end)
        dialog = LessonTimesDialog(self.root, lesson_index + 1, student, teacher, lesson_end, normalize_student)

    def _refresh_calendar(self) -> None:
        if not hasattr(self, "calendar_title_label"):
            return
        calendar = self.config.academic_calendar
        expired = calendar is not None and date.today() > calendar.teaching_end
        if calendar is None or expired:
            if not self.calendar_template_button.winfo_manager():
                self.calendar_template_button.pack(anchor="w", padx=22, pady=(0, 22))
        elif self.calendar_template_button.winfo_manager():
            self.calendar_template_button.pack_forget()
        if calendar is None:
            self.calendar_title_label.configure(text="Akademik takvim henüz oluşturulmadı")
            self.calendar_detail_label.configure(text=(
                "Takvim tanımlanmadığı için haftalık program her hafta içi uygulanır: resmî tatillerde ve ara "
                "tatillerde de ders zilleri çalar.\n\nMEB çalışma takvimi şablonunu yükleyin, tarihleri denetleyip kaydedin."
            ))
            return
        break_text = "\n".join(f"• {item.name}: {item.start.strftime('%d.%m.%Y')} – {item.end.strftime('%d.%m.%Y')}" for item in calendar.breaks) or "• Ara tatil tanımlanmadı"
        religious = []
        if calendar.ramadan_start and calendar.ramadan_end:
            religious.append(f"Ramazan Bayramı: {calendar.ramadan_start.strftime('%d.%m.%Y')} – {calendar.ramadan_end.strftime('%d.%m.%Y')}")
        if calendar.sacrifice_start and calendar.sacrifice_end:
            religious.append(f"Kurban Bayramı: {calendar.sacrifice_start.strftime('%d.%m.%Y')} – {calendar.sacrifice_end.strftime('%d.%m.%Y')}")
        self.calendar_title_label.configure(text=calendar.label)
        self.calendar_detail_label.configure(text=(
            f"Ders yılı: {calendar.teaching_start.strftime('%d.%m.%Y')} – {calendar.teaching_end.strftime('%d.%m.%Y')}\n\n"
            f"1. dönem: {calendar.term1_start.strftime('%d.%m.%Y')} – {calendar.term1_end.strftime('%d.%m.%Y')}\n"
            f"2. dönem: {calendar.term2_start.strftime('%d.%m.%Y')} – {calendar.term2_end.strftime('%d.%m.%Y')}\n\n"
            f"Tatiller\n{break_text}\n" + ("\n".join(f"• {item}" for item in religious) if religious else "") +
            f"\n\nSabit Türkiye resmî tatilleri: {'Etkin' if calendar.official_holidays_enabled else 'Kapalı'}"
            + (
                "\n\n⚠ Bu ders yılı bitti. Yeni ders yılının takvimini girin; girilmezse yeni dönemde ders zilleri çalmaz."
                if expired
                else ""
            )
        ))

    def _load_calendar_template(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        today = date.today()
        year = today.year if today.month >= 7 else today.year - 1
        def save(calendar: AcademicCalendar) -> None:
            self._apply_config(replace(self.config, academic_calendar=calendar))
        # Şablon doğrudan kaydedilmez: kullanıcı tarihleri düzenleme penceresinde görüp onaylar.
        AcademicCalendarDialog(self.root, academic_calendar_template(year), save)

    def _edit_academic_calendar(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(calendar: AcademicCalendar) -> None:
            self._apply_config(replace(self.config, academic_calendar=calendar))
        AcademicCalendarDialog(self.root, self.config.academic_calendar, save)

    def _refresh_sounds(self) -> None:
        selected = self.sound_tree.selection()
        for item in self.sound_tree.get_children():
            self.sound_tree.delete(item)
        for definition in SOUND_DEFINITIONS:
            relative = self.config.sounds.get(definition.sound_id)
            path = self.data_dir / relative if relative else None
            status = "Hazır" if path and path.is_file() else "Eksik — yedek bip kullanılacak"
            source = {
                "meb_resmi": "MEB resmî kaynağı",
                "meb_paket": "Paketle gelen MEB kaydı",
                "meb_referans": "MEB kaynak referansı",
                "uygulama": "Çevrimdışı varsayılan",
                "resmi_desene_gore": "Resmî tarife göre yerel üretim",
                "resmi_kayit_paket": "Paketle gelen resmî kayıt",
                "kamu_mali_sentez": "Kamu malı beste — yerel sentez",
                "paket_anons": "Paketle gelen anons — ses: ElevenLabs",
            }.get(definition.source_kind, "Kaynak belirtilmedi")
            self.sound_tree.insert(
                "",
                "end",
                iid=definition.sound_id,
                values=(definition.category, definition.label, status, source),
                tags=("oddrow" if len(self.sound_tree.get_children()) % 2 else "evenrow",),
            )
        if selected and self.sound_tree.exists(selected[0]):
            self.sound_tree.selection_set(selected[0])

    def _run_preflight_checks(self) -> list[CheckResult]:
        """Ön kontrol sonuçlarını hesaplar; Tk'ye dokunmadığı için işçide de çağrılabilir."""
        service = PreflightService(self.config, self.engine, self.backend, self.data_dir, self.data_dir)
        return [
            *service.run(),
            self._runtime_health_check(),
            *self._autostart_checks(),
            panel_check(self.panel.state()),
            *self._firewall_checks(),
        ]

    def _firewall_checks(self) -> list[CheckResult]:
        """Panelin güvenlik duvarı satırı (K7): "ağa açık ama kural yok" / "kural var ama ağa kapalı".

        Panel ağa hiç açılmamış kurulumlarda sorgu yapılmaz. Bu yöntem arayüz iş
        parçacığından da çağrılır; bu yüzden alt süreç AÇMAZ: önbellekteki sonuç
        gösterilir, sonuç eskiyse denetleyici arka planda yeniler ve bitince
        ``on_firewall_change`` ile satır güncellenir. Hata sistem kontrolünü
        durdurmaz.
        """
        try:
            if not self.panel.firewall_relevant():
                return []
            check = firewall_check(self.panel.firewall_view(cached_only=True))
        except Exception:
            return []
        return [check] if check is not None else []

    def _autostart_checks(self) -> list[CheckResult]:
        try:
            status = autostart.current_status()
        except Exception as exc:  # Denetim zil motorunu asla durdurmamalı.
            status = autostart.AutostartStatus(False, f"Otomatik başlatma denetlenemedi: {exc}")
        self._autostart_status = status
        if status is None:
            return []
        return [CheckResult("autostart", "iyi" if status.ok else "uyarı", "Otomatik başlatma", status.detail)]

    def _repair_autostart(self) -> None:
        if not self._require_permission("yapilandir") or self._autostart_repair_running:
            return
        self._autostart_repair_running = True
        self.autostart_repair_button.configure(state="disabled", text="Onarılıyor…")

        def worker() -> None:
            try:
                repaired, detail = autostart.repair()
            except Exception as exc:
                repaired, detail = False, str(exc)

            def finish() -> None:
                self._autostart_repair_running = False
                self.autostart_repair_button.configure(state="normal", text="Otomatik başlatmayı onar")
                log_event(self.logger, "otomatik_baslatma_onarimi", level="bilgi" if repaired else "uyarı", basarili=repaired, mesaj=detail)
                if repaired:
                    messagebox.showinfo("Otomatik başlatma", f"{detail}\nOkul Zili bundan sonra oturum açılınca kendiliğinden başlar.", parent=self.root)
                else:
                    messagebox.showerror(
                        "Otomatik başlatma onarılamadı",
                        f"{detail}\n\nKurucuyu zil bilgisayarında günlük kullanılan hesapla yeniden çalıştırın.",
                        parent=self.root,
                    )
                self._refresh_preflight()

            self._post_to_ui(finish)

        threading.Thread(target=worker, name="otomatik-baslatma", daemon=True).start()

    def _refresh_preflight(self) -> None:
        self._render_preflight(self._run_preflight_checks())

    def _refresh_preflight_in_background(self) -> None:
        """Beş dakikada bir ön kontrolü işçi iş parçacığında yeniler (7.5).

        Linux'ta cihaz denetimi alt süreç çalıştırdığından hesaplama arayüz
        iş parçacığında yapılmaz; sonuç _post_to_ui ile panele taşınır. Böylece
        USB ses kartı çekildiğinde panel dakikalar içinde kritik uyarıya geçer.
        """
        try:
            if not self._preflight_refresh_running:
                self._preflight_refresh_running = True

                def worker() -> None:
                    results: list[CheckResult] | None = None
                    try:
                        results = self._run_preflight_checks()
                    except Exception as exc:
                        log_event(self.logger, "on_kontrol_hatasi", level="uyarı", hata=repr(exc))
                    finally:
                        self._preflight_refresh_running = False
                    if results is not None:
                        self._post_to_ui(lambda: self._render_preflight(results))

                threading.Thread(target=worker, name="on-kontrol", daemon=True).start()
        finally:
            try:
                self._preflight_after_id = self.root.after(PREFLIGHT_REFRESH_MS, self._refresh_preflight_in_background)
            except tk.TclError:
                self._preflight_after_id = None

    def _render_preflight(self, results: list[CheckResult]) -> None:
        if not self.preflight_tree.winfo_exists():
            return
        for item in self.preflight_tree.get_children():
            self.preflight_tree.delete(item)
        critical: list[CheckResult] = []
        for index, result in enumerate(results):
            display = {"iyi": "Uygun", "uyarı": "Uyarı", "kritik": "KRİTİK"}[result.level]
            # Seviye etiketi yazı rengini, zebra etiketi zemini belirler.
            self.preflight_tree.insert(
                "",
                "end",
                values=(display, result.title, result.detail),
                tags=(result.level, "oddrow" if index % 2 else "evenrow"),
            )
            if result.level != "iyi":
                critical.append(result)
        status = self._autostart_status
        if status is not None and not status.ok and status.repairable:
            if not self.autostart_repair_button.winfo_manager():
                self.autostart_repair_button.pack(side="right", padx=(0, 8))
        elif self.autostart_repair_button.winfo_manager():
            self.autostart_repair_button.pack_forget()
        self._last_alerts = critical
        self._show_alerts(critical)

    def _runtime_health_check(self) -> CheckResult:
        scheduler_alive = self._scheduler_thread is not None and self._scheduler_thread.is_alive()
        thread_count = threading.active_count()
        queued_notices = self.notice_queue.qsize()
        if not scheduler_alive or self._scheduler_failure_count >= 10 or queued_notices >= 400:
            level = "kritik"
        elif self._scheduler_failure_count or thread_count >= 32 or queued_notices >= 100:
            level = "uyarı"
        else:
            level = "iyi"
        last_success = (
            self._scheduler_last_success_at.strftime("%d.%m.%Y %H:%M:%S")
            if self._scheduler_last_success_at
            else "henüz tamamlanmadı"
        )
        return CheckResult(
            "runtime",
            level,
            "Çalışma motoru",
            f"Zamanlayıcı: {'çalışıyor' if scheduler_alive else 'çalışmıyor'}; "
            f"iş parçacığı: {thread_count}; bildirim kuyruğu: {queued_notices}; "
            f"ardışık hata: {self._scheduler_failure_count}; son başarılı tur: {last_success}.",
        )

    def _refresh_rules(self) -> None:
        for item in self.rules_tree.get_children():
            self.rules_tree.delete(item)
        for index, rule in enumerate(self.config.date_rules):
            if rule.exam_plan is not None:
                target = _weekday_summary(rule.exam_plan.weekdays)
            else:
                target = WEEKDAYS[rule.target_weekday] if rule.target_weekday is not None else "—"
            kind_label = "Sınav planı" if rule.is_planned_exam else RULE_LABELS.get(rule.kind, rule.kind.value)
            self.rules_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(rule.name, kind_label, rule.start.strftime("%d.%m.%Y"), rule.end.strftime("%d.%m.%Y"), target),
                tags=("oddrow" if index % 2 else "evenrow",),
            )
        if self.config.date_rules:
            self.rules_empty_label.place_forget()
        else:
            self.rules_empty_label.place(relx=0.5, rely=0.45, anchor="center")
        self._update_rule_buttons()

    def _update_rule_buttons(self) -> None:
        state = "normal" if self.role == "yonetici" and self.rules_tree.selection() else "disabled"
        self.rule_edit_button.configure(state=state)
        self.rule_delete_button.configure(state=state)

    def _show_alerts(self, alerts: list[CheckResult]) -> None:
        label, level = self.alerts.status(alerts)
        color = {"kritik": CRITICAL, "uyarı": WARNING}.get(level, SUCCESS)
        self.health_status_label.configure(text=label, text_color=color)
        self.alert_text.configure(state="normal")
        self.alert_text.delete("1.0", "end")
        lines = self.alerts.lines(alerts)
        if lines == [READY_TEXT]:
            self.alert_text.insert("end", READY_TEXT)
        else:
            for line in lines:
                self.alert_text.insert("end", f"• {line}\n")
        self.alert_text.configure(state="disabled")

    def _render_operational_status(self, *, paused: bool, muted: bool) -> None:
        """Duraklatma, bugün sessize alma ve canlı yayın şeridini günceller."""
        info = self.playback.current()
        banner = operational_banner(
            paused=paused,
            muted=muted,
            playing_label=(info.label if info is not None else None),
            playing_elapsed_seconds=(self.playback.busy_seconds() if info is not None else None),
            recess_music_active=bool(getattr(self, "recess_music", None) and self.recess_music.active),
        )
        if banner is None:
            if self.status_badge.winfo_manager():
                self.status_badge.pack_forget()
            if self.status_strip.winfo_manager():
                self.status_strip.pack_forget()
            self._status_banner_key = None
            return
        key = (
            banner.tone,
            banner.badge_text,
            banner.message,
            banner.show_resume,
            banner.show_unmute,
            banner.show_stop,
        )
        if key != self._status_banner_key:
            self._status_banner_key = key
            if banner.tone == "critical":
                badge_bg, badge_fg = DANGER, "#FFFFFF"
                strip_bg, strip_fg, strip_border = CRITICAL_BG, CRITICAL_TEXT, DANGER
            elif banner.tone == "warning":
                badge_bg, badge_fg = WARNING_BG, WARNING_TEXT
                strip_bg, strip_fg, strip_border = WARNING_BG, WARNING_TEXT, WARNING
            else:
                badge_bg, badge_fg = ACCENT_STRONG, "#FFFFFF"
                strip_bg, strip_fg, strip_border = INFO_BG, INFO_TEXT, ACCENT
            self.status_badge.configure(text=banner.badge_text, fg_color=badge_bg, text_color=badge_fg)
            self.status_strip.configure(fg_color=strip_bg, border_color=strip_border)
            self.status_strip_label.configure(text=banner.message, text_color=strip_fg)
            for button, visible in (
                (self.status_stop_button, banner.show_stop),
                (self.status_unmute_button, banner.show_unmute),
                (self.status_resume_button, banner.show_resume),
            ):
                if visible and not button.winfo_manager():
                    button.pack(side="right", padx=(0, 10), pady=6)
                elif not visible and button.winfo_manager():
                    button.pack_forget()
        if not self.status_badge.winfo_manager():
            self.status_badge.pack(side="left", padx=(14, 0))
        if not self.status_strip.winfo_manager():
            anchor = self.panel_strip if self.panel_strip.winfo_manager() else self.page_host
            self.status_strip.pack(fill="x", padx=28, pady=(0, 8), before=anchor)

    def _refresh_logs(self) -> None:
        path = self.data_dir / "gunlukler" / "okul-zili.jsonl"
        try:
            # errors="replace": elektrik kesintisiyle yarım kalan çok baytlı
            # karakter tüm günlük görünümünü düşürmesin.
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        except (OSError, ValueError):
            lines = []
        records: list[tuple[str, str, str, str]] = []
        for line in lines:
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    records.append(
                        (
                            str(item.get("seviye", "")),
                            str(item.get("olay", "")),
                            str(item.get("kaynak") or ""),
                            format_log_line(item),
                        )
                    )
                else:
                    records.append(("", "", "", line))
            except ValueError:
                records.append(("", "", "", line))
        self._log_records = records
        self._apply_log_filter()

    def _apply_log_filter(self) -> None:
        if not hasattr(self, "log_text"):
            return
        category = self._log_filter_codes.get(self.log_filter_var.get(), "tumu") if hasattr(self, "log_filter_var") else "tumu"
        query = self.log_search_entry.get() if hasattr(self, "log_search_entry") else ""
        rendered = filter_log_records(getattr(self, "_log_records", ()), category=category, query=query)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("end", "\n".join(rendered) if rendered else "Seçili filtreye uyan günlük kaydı yok.")
        self.log_text.configure(state="disabled")

    def _apply_config(self, new_config: SchoolConfig, *, show_error: bool = True) -> bool:
        """Yeni yapılandırmayı önce diske yazar; yazılamazsa bellek ve motor değişmez."""
        try:
            self.repo.save(new_config)
        except ConfigError as exc:
            if show_error:
                messagebox.showerror("Kaydetme hatası", str(exc), parent=self.root)
            return False
        self._adopt_config(new_config)
        log_event(self.logger, "yapilandirma_kaydedildi")
        return True

    def _adopt_config(self, new_config: SchoolConfig) -> None:
        """Diske yazılmış yapılandırmayı belleğe, motora ve arayüze uygular."""
        previous = self.config
        self.config = new_config
        self.engine = CalendarEngine(new_config)
        self.scheduler.update_config(new_config, self.engine)
        if previous.school_name != new_config.school_name:
            self.root.title(f"Okul Zili — {new_config.school_name}")
            self.school_label.configure(text=new_config.school_name)
        if previous.bell_volume != new_config.bell_volume or previous.sounds != new_config.sounds:
            self._prewarm_volume_cache()
        self._refresh_all()

    def _open_settings(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        SettingsDialog(self.root, self.config, self.backend.list_devices(), self._update_settings)

    def _update_settings(
        self,
        school_name: str,
        preparation_enabled: bool,
        device: str,
        announcement_device: str | None,
        grace: int,
        bell_volume: int,
        time_check_enabled: bool,
        update_check_enabled: bool = True,
    ) -> None:
        updated = apply_general_settings(
            self.config,
            school_name=school_name,
            preparation_enabled=preparation_enabled,
            selected_device=device,
            announcement_device=announcement_device,
            grace_seconds=grace,
            bell_volume=bell_volume,
            time_check_enabled=time_check_enabled,
            update_check_enabled=update_check_enabled,
        )
        if not self._apply_config(updated):
            return
        self.root.title(f"Okul Zili — {school_name}")
        self.school_label.configure(text=school_name)
        if updated.time_check_enabled:
            self._start_time_check_worker()
            # Aynı oturumda kapatılıp yeniden açıldıysa altı saat beklenmesin.
            self._time_check_wake.set()
        if updated.update_check_enabled:
            self._start_update_check_worker()

    def _backup_menu(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        choice = messagebox.askyesnocancel(
            "Yedekleme",
            "Yeni bir paylaşılabilir yedek oluşturmak için Evet'i, mevcut yedeği geri yüklemek için Hayır'ı seçin.",
            parent=self.root,
        )
        if choice is None:
            return
        if choice:
            self._export_backup()
        else:
            self._import_backup()

    def _export_backup(self) -> None:
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title="Okul Zili yedeğini kaydet",
            defaultextension=".okulzili",
            filetypes=(("Okul Zili yedeği", "*.okulzili"),),
        )
        if not destination:
            return
        try:
            export_bundle(self.config, self.data_dir, Path(destination))
        except (BackupError, OSError) as exc:
            messagebox.showerror("Yedekleme hatası", str(exc), parent=self.root)
            return
        log_event(self.logger, "yedek_olusturuldu")
        messagebox.showinfo("Yedek hazır", "Program ve ses dosyaları yedeklendi. PIN'ler ve günlükler paylaşım yedeğine eklenmedi.", parent=self.root)

    def _import_backup(self) -> None:
        source = filedialog.askopenfilename(
            parent=self.root,
            title="Okul Zili yedeğini seç",
            filetypes=(("Okul Zili yedeği", "*.okulzili"),),
        )
        if not source:
            return
        if not messagebox.askyesno(
            "Yedeği geri yükle",
            "Geçerli program seçilen yedekle değiştirilecek. Devam edilsin mi?",
            parent=self.root,
        ):
            return
        try:
            # Ses dosyaları ve ayar tek işlemde: kayıt düşerse önceki dosyalar
            # geri alınır (8.8).
            restored = import_bundle(Path(source), self.data_dir, commit=self.repo.save)
        except (BackupError, ConfigError, OSError) as exc:
            messagebox.showerror("Geri yükleme hatası", str(exc), parent=self.root)
            return
        self._adopt_config(restored)
        log_event(self.logger, "yedek_geri_yuklendi")
        messagebox.showinfo("Geri yükleme tamamlandı", "Program ve ses dosyaları bozulmaya karşı denetlenerek geri yüklendi. Yedeği yalnızca güvendiğiniz bir kaynaktan alın.", parent=self.root)

    def _add_event(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        weekday = WEEKDAYS.index(self.day_var.get())

        def apply(events: tuple[EventSpec, ...]) -> bool:
            extras = dict(self.config.extra_events)
            if events:
                extras[weekday] = events
            else:
                extras.pop(weekday, None)
            return self._apply_config(replace(self.config, extra_events=extras))

        ExtraEventsDialog(
            self.root,
            self.day_var.get(),
            self.config.extra_events.get(weekday, ()),
            apply,
        )

    def _selected_rule(self) -> tuple[int, DateRule] | None:
        selected = self.rules_tree.selection()
        if not selected:
            messagebox.showinfo("Seçim gerekli", "Önce bir tatil veya istisna seçin.", parent=self.root)
            return None
        index = int(selected[0])
        return index, self.config.date_rules[index]

    def _add_rule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(rule: DateRule) -> None:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            self._apply_config(replace(self.config, date_rules=rules))
        RuleEditor(self.root, None, {day: self.config.combined_weekly(day) for day in range(7)}, save)

    def _add_exam(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(rule: DateRule) -> None:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            self._apply_config(replace(self.config, date_rules=rules))
        ExamDialog(self.root, None, self.config.combined_weekly, save, other_rules=tuple(self.config.date_rules))

    def _add_ceremony(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(rule: DateRule) -> None:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            self._apply_config(replace(self.config, date_rules=rules))
        CeremonyDialog(self.root, save)

    def _edit_rule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        selected = self._selected_rule()
        if not selected:
            return
        index, existing = selected
        def save(rule: DateRule) -> None:
            rules = list(self.config.date_rules)
            rules[index] = rule
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            self._apply_config(replace(self.config, date_rules=rules))
        if existing.is_planned_exam:
            # Çakışma denetimi düzenlenen kuralın kendisini (konumuyla) dışarıda bırakır.
            others = tuple(rule for position, rule in enumerate(self.config.date_rules) if position != index)
            ExamDialog(self.root, existing, self.config.combined_weekly, save, other_rules=others)
            return
        RuleEditor(self.root, existing, {day: self.config.combined_weekly(day) for day in range(7)}, save)

    def _delete_rule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        selected = self._selected_rule()
        if not selected:
            return
        index, rule = selected
        if not messagebox.askyesno("İstisnayı sil", f"“{rule.name}” silinsin mi?", parent=self.root):
            return
        rules = list(self.config.date_rules)
        del rules[index]
        self._apply_config(replace(self.config, date_rules=rules))

    def _manual_play(self, sound_id: str, *, confirmed: bool = False) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        actor = self._local_actor()
        result = self.service.ring(actor, sound_id, confirmed=confirmed)
        if result.code != "onay_gerekli":
            return
        # Onay penceresinden geçmeden gelen tören/tatbikat sesi (U3): hizmet
        # katmanı reddetti; onay burada, arayüzde alınır.
        definition = SOUND_BY_ID.get(sound_id)
        label = definition.label if definition is not None else sound_id
        if messagebox.askyesno(
            "Yayın onayı",
            f"{label} okulun ses sisteminden yayınlanacaktır. Yayını başlatmak istiyor musunuz?",
            parent=self.root,
        ):
            self.service.ring(actor, sound_id, confirmed=True)

    def _stop_audio(self) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        # Yerel "Sesi durdur" düğmesi açık onaydır: tatbikat alarmı ya da tören
        # bu bilgisayardan tek tıkla kesilebilmelidir. Uzak kaynak için onay ve
        # rol şartını hizmet katmanı uygular.
        self.service.stop_audio(self._local_actor(), confirmed=True)

    def _open_first_run_sound_test(self) -> None:
        marker = self.data_dir / "ilk-ses-testi.tamam"
        if self.role != "yonetici" or marker.exists():
            return
        SoundTestDialog(
            self.root,
            sorted(self.config.sounds),
            # Kurulum ses testi her kaydı adıyla listeler; "Dinle" açık onaydır.
            lambda sound_id: self._manual_play(sound_id, confirmed=True),
            lambda: marker.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8"),
        )

    def _toggle_scheduler(self) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        # Düğme, basıldığı anda GÖRÜNEN durumun tersini ister; istek hedef
        # durumla iletilir, böylece aynı niyetle gelen ikinci istek ilkini
        # geri almaz (U10).
        self._set_scheduler_paused(self.scheduler_running)

    def _set_scheduler_paused(self, paused: bool) -> bool:
        """Zilleri hedef duruma getirir; durum değiştiyse True döner (yinelenebilir)."""
        if not self._require_permission("gunluk_eylem"):
            return False
        result = self.service.set_paused(self._local_actor(), paused)
        changed = bool(result.ok and (result.detail or {}).get("changed"))
        self._refresh_dashboard()
        return changed

    def _defer_next(self) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        result = self.service.defer_next(self._local_actor(), 5)
        if result.code == "olay_yok":
            messagebox.showinfo("Erteleme", result.message, parent=self.root)
            return
        if not result.ok:
            # Erteleme sınırı (kez / toplam dakika / gün sonu) aşıldı.
            messagebox.showwarning("Erteleme yapılamadı", result.message, parent=self.root)
            return
        messagebox.showinfo("Zil ertelendi", result.message, parent=self.root)
        self._refresh_dashboard()

    def _toggle_mute_today(self) -> None:
        if not self._require_permission("gunluk_eylem"):
            return
        # Görünen durumun tersi hedef olarak istenir (U10).
        self._set_muted_today(not self.scheduler.state.is_muted(datetime.now()))

    def _set_muted_today(self, muted: bool) -> bool:
        """Bugünkü sessize almayı hedef duruma getirir; değiştiyse True döner (yinelenebilir)."""
        if not self._require_permission("gunluk_eylem"):
            return False
        result = self.service.set_muted_today(self._local_actor(), muted)
        self._refresh_dashboard()
        return bool(result.ok and (result.detail or {}).get("changed"))

    def _start_scheduler_worker(self) -> None:
        if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
            return
        self._scheduler_thread = threading.Thread(
            target=self._scheduler_loop,
            name="zil-zamanlayici",
            daemon=True,
        )
        self._scheduler_thread.start()

    def _prewarm_volume_cache(self) -> None:
        """Ses düzeyi %100 değilse ölçeklenmiş kopyaları arka planda hazırlar (D5).

        İlk zil, saniyeler süren örnek örnek ölçeklemeyi beklemez; kopyalar
        önbellekte hazır durur ve sonraki çalmalarda yeniden kullanılır.
        """
        if int(self.config.bell_volume) == 100:
            return
        paths = [self.data_dir / relative for relative in sorted(set(self.config.sounds.values()))]
        volume = self.config.bell_volume

        def worker() -> None:
            try:
                prepared = self.playback.prewarm_volume_cache(paths, volume)
                log_event(self.logger, "ses_duzeyi_onbellegi", hazirlanan=prepared, ses_yuzde=volume)
            except Exception as exc:  # önbellek konfor katmanıdır; çalma yolunu etkilemez
                log_event(self.logger, "ses_duzeyi_onbellegi", level="uyarı", hata=repr(exc))

        threading.Thread(target=worker, name="ses-duzeyi-onbellek", daemon=True).start()

    def _scheduler_loop(self) -> None:
        while not self._shutdown_event.is_set():
            wait_seconds = 1.0
            if not self._shutdown_event.is_set():
                try:
                    # Duraklatılmışken de tur döner: vadesi gelen olaylar
                    # "duraklatma nedeniyle çalınmadı" olarak işaretlenir,
                    # saat/uyku denetimi sürer (6.5).
                    self.scheduler.tick()
                    if self._scheduler_failure_count:
                        log_event(
                            self.logger,
                            "zamanlayici_toparlandi",
                            onceki_hata_sayisi=self._scheduler_failure_count,
                        )
                    self._scheduler_failure_count = 0
                    self._scheduler_last_success_at = datetime.now()
                except Exception as exc:
                    self._scheduler_failure_count += 1
                    wait_seconds = min(60.0, float(2 ** min(self._scheduler_failure_count, 6)))
                    log_event(
                        self.logger,
                        "zamanlayici_hatasi",
                        level="kritik",
                        hata=repr(exc),
                        ardisik_hata=self._scheduler_failure_count,
                        yeniden_deneme_saniye=wait_seconds,
                    )
                    if self._scheduler_failure_count == 1 or self._scheduler_failure_count % 10 == 0:
                        self._enqueue_notice(
                            SchedulerNotice(
                                "kritik",
                                "Zil zamanlayıcısında hata oluştu; sistem kontrollü olarak yeniden deniyor. "
                                f"Ayrıntı: {exc}",
                            )
                        )
            self._scheduler_wake_event.wait(wait_seconds)
            self._scheduler_wake_event.clear()

    def _start_time_check_worker(self) -> None:
        if not self.config.time_check_enabled:
            return
        if self._time_check_thread is not None and self._time_check_thread.is_alive():
            return
        self._time_check_thread = threading.Thread(
            target=self._time_check_loop,
            name="saat-dogrulama",
            daemon=True,
        )
        self._time_check_thread.start()

    def _time_check_loop(self) -> None:
        """Sistem saatini isteğe bağlı olarak zaman sunucusuyla karşılaştırır.

        Yalnızca uyarır; sistem saatine hiçbir zaman yazmaz. Ağ yoksa sessizce
        günlüğe not düşer ve altı saat sonra yeniden dener. Ayarlardan yeniden
        etkinleştirilince ``_time_check_wake`` ile bekleme kesilip hemen ölçülür.
        Uyarı yalnızca eşik AŞILDIĞI ANDA bir kez üretilir; sapma sürdükçe altı
        saatte bir panel doldurulmaz, saat düzelince bilgi kaydı düşülür.
        """
        wait_seconds = 15.0
        while not self._shutdown_event.is_set():
            woken = self._time_check_wake.wait(wait_seconds)
            self._time_check_wake.clear()
            if self._shutdown_event.is_set():
                return
            wait_seconds = 15.0 if woken else 6 * 3600.0
            if woken:
                # Uyandırma yalnızca "hemen ölç" isteğidir; ölçüm bir sonraki
                # kısa beklemenin ardından yapılır ki ağ yığını hazır olsun.
                continue
            if not self.config.time_check_enabled:
                wait_seconds = 6 * 3600.0
                continue
            result = check_time()
            if result is None:
                log_event(self.logger, "saat_dogrulama", durum="ulasilamadi")
                continue
            offset = result.offset_seconds
            log_event(
                self.logger,
                "saat_dogrulama",
                durum="tamam",
                sunucu=result.server,
                sapma_saniye=round(offset, 1),
            )
            if abs(offset) > 60:
                if not self._time_check_alerted:
                    self._time_check_alerted = True
                    self._enqueue_notice(
                        SchedulerNotice(
                            "kritik",
                            "Sistem saati zaman sunucusuna göre "
                            f"{offset:+.0f} saniye sapıyor; ziller yanlış saatte çalabilir. "
                            "Bilgisayarın tarih ve saat ayarını denetleyin. "
                            f"(Karşılaştırma: {result.server})",
                        )
                    )
            elif self._time_check_alerted:
                self._time_check_alerted = False
                log_event(self.logger, "saat_dogrulama", durum="duzeldi", sunucu=result.server)

    def _start_update_check_worker(self) -> None:
        if not self.config.update_check_enabled:
            return
        if self._update_thread is not None and self._update_thread.is_alive():
            return
        self._update_thread = threading.Thread(
            target=self._update_check_loop,
            name="guncelleme-denetimi",
            daemon=True,
        )
        self._update_thread.start()

    def _update_check_loop(self) -> None:
        """Haftada en çok bir kez yeni sürümü denetler (update_check.py).

        İlk bakış açılıştan iki dakika sonradır; zil motoru ve ağ önce hazır
        olsun. Ardından saatte bir yalnız sürenin dolup dolmadığına bakılır,
        ağa haftada bir çıkılır. Ayar kapatılınca döngü sona erer.
        """
        wait_seconds = 120.0
        while not self._shutdown_event.wait(wait_seconds):
            wait_seconds = 3600.0
            if not self.config.update_check_enabled:
                return
            if self._update_check_running or not self._update_state.is_due(datetime.now()):
                continue
            self._update_check_running = True
            self._run_update_check(manual=False)

    def _check_updates_now(self) -> None:
        if self._update_check_running:
            return
        self._update_check_running = True
        self.update_check_button.configure(state="disabled", text="Denetleniyor…")
        threading.Thread(target=lambda: self._run_update_check(manual=True), name="guncelleme-elle", daemon=True).start()

    def _run_update_check(self, manual: bool) -> None:
        """İşçi iş parçacığında çalışır; sonuç arayüze _post_to_ui ile taşınır."""
        release: ReleaseInfo | None = None
        error: str | None = None
        try:
            release = fetch_latest()
        except UpdateCheckError as exc:
            error = str(exc)
        except Exception as exc:  # Denetim hiçbir durumda zil motorunu etkilememeli.
            error = f"Beklenmeyen hata: {exc}"
        self._post_to_ui(lambda: self._apply_update_result(release, error, manual))

    def _apply_update_result(self, release: ReleaseInfo | None, error: str | None, manual: bool) -> None:
        previous = self._update_state.newer_than(__version__)
        self._update_state.record(datetime.now(), release, error)
        self._update_state.save()
        self._update_check_running = False
        newer = self._update_state.newer_than(__version__)
        log_event(
            self.logger,
            "guncelleme_denetimi",
            level="bilgi" if error is None else "uyarı",
            durum="ulasilamadi" if error else ("yeni_surum" if newer else "guncel"),
            en_yeni=release.version if release else None,
            hata=error,
        )
        self._render_update_status()
        if manual:
            if error:
                messagebox.showwarning("Güncelleme denetimi", f"{error}\nİnternet bağlantısını denetleyip daha sonra yeniden deneyin.", parent=self.root)
            elif newer:
                if messagebox.askyesno(
                    "Yeni sürüm var",
                    f"Okul Zili {newer} yayımlandı (kurulu sürüm {__version__}).\n\n"
                    "İndirme sayfası tarayıcıda açılsın mı? Kurulumu ders saati dışında yapın.",
                    parent=self.root,
                ):
                    webbrowser.open(DOWNLOAD_PAGE)
            else:
                messagebox.showinfo("Güncelleme denetimi", f"Okul Zili güncel (sürüm {__version__}).", parent=self.root)
        elif newer and newer != previous:
            # Yeni sürüm zil uyarısı değildir: panel uyarı defterine girmez,
            # tepside bir kez bildirilir; kalıcı iz kenar çubuğundadır.
            self.tray.notify(f"Okul Zili {newer} yayımlandı. Ayrıntı: Hakkında sayfası.", "Yeni sürüm")

    def _render_update_status(self) -> None:
        state = self._update_state
        newer = state.newer_than(__version__)
        if not self._update_check_running:
            self.update_check_button.configure(state="normal", text="Şimdi denetle")
        checked = state.last_checked.strftime("%d.%m.%Y %H:%M") if state.last_checked else None
        if newer:
            text, color = f"Yeni sürüm yayımlandı: {newer} (kurulu: {__version__}). Kurulumu ders saati dışında yapın.", WARNING_TEXT
        elif checked is None:
            text, color = "Henüz denetlenmedi." + ("" if self.config.update_check_enabled else " Otomatik denetim kapalı."), INK_SUBTLE
        elif state.last_error:
            text, color = f"Son deneme {checked}: {state.last_error}", INK_SUBTLE
        else:
            text, color = f"Okul Zili güncel. Son denetim: {checked}.", SUCCESS
        self.update_status_label.configure(text=text, text_color=color)
        if newer:
            self.update_nav_button.configure(text=f"⬆  Yeni sürüm {newer}")
            if not self.update_nav_button.winfo_manager():
                self.update_nav_button.pack(side="bottom", fill="x", padx=12, pady=(3, 0), after=self.version_label)
        elif self.update_nav_button.winfo_manager():
            self.update_nav_button.pack_forget()

    def _enqueue_notice(self, notice: SchedulerNotice) -> None:
        try:
            self.notice_queue.put_nowait(notice)
        except queue.Full:
            self._dropped_notice_count += 1
            if self._dropped_notice_count == 1 or self._dropped_notice_count % 100 == 0:
                log_event(
                    self.logger,
                    "bildirim_kuyrugu_doldu",
                    level="kritik",
                    atlanan_bildirim=self._dropped_notice_count,
                    kapasite=self.notice_queue.maxsize,
                )

    def _report_ui_exception(self, exception_type: type[BaseException], exception: BaseException, trace: object) -> None:
        detail = "".join(traceback.format_exception(exception_type, exception, trace))
        log_event(self.logger, "arayuz_hatasi", level="kritik", hata=detail[-8000:])
        try:
            self.tray.notify("Arayüz işleminde hata oluştu; zil motoru çalışmaya devam ediyor.", "Okul Zili")
        except AttributeError:
            pass
        # Kendini yeniden planlayan bir döngüde kalıcı hata her saniye yeni
        # pencere açmasın: modal en çok 30 saniyede bir gösterilir.
        now = datetime.now()
        if self._last_ui_error_at is not None and (now - self._last_ui_error_at).total_seconds() < 30:
            return
        self._last_ui_error_at = now
        messagebox.showerror(
            "Beklenmeyen arayüz hatası",
            "İşlem tamamlanamadı. Zil zamanlayıcısı arka planda çalışmaya devam ediyor. "
            "Ayrıntılar olay günlüğüne kaydedildi.",
            parent=self.root,
        )

    def _drain_notices(self) -> None:
        # Gövde ne olursa olsun döngü finally ile yeniden planlanır; tek bir
        # istisna bildirim pompasını kalıcı olarak durduramaz.
        try:
            processed = False
            while True:
                try:
                    notice = self.notice_queue.get_nowait()
                except queue.Empty:
                    break
                processed = True
                log_event(
                    self.logger,
                    "zil_sonucu",
                    level=notice.level,
                    mesaj=notice.message,
                    olay_adi=(notice.event.label if notice.event else None),
                    olay_kimligi=(notice.event.event_id if notice.event else None),
                    planlanan_zaman=(
                        notice.event.scheduled_at.isoformat(timespec="seconds")
                        if notice.event
                        else None
                    ),
                    kaynak=(notice.event.source if notice.event else None),
                    ses_kimligi=(notice.event.sound_id if notice.event else None),
                    basarili=(notice.result.success if notice.result else None),
                    yedek_bip=(notice.result.used_fallback if notice.result else None),
                )
                if notice.level == "kritik":
                    self.alerts.add("kritik", notice.message)
                    self.tray.notify(notice.message, "Kritik zil uyarısı")
                    self._render_critical_banner()
                elif notice.level == "uyarı":
                    # Kaçırılan/bekletilen/sessize alınan zil, uyku ve durum
                    # eşitleme uyarıları da panelde görünür (D6).
                    if self.alerts.add("uyarı", notice.message):
                        self.tray.notify(notice.message, "Zil uyarısı")
                    self._render_critical_banner()
                elif (
                    notice.event is not None
                    and notice.event.event_type is EventType.LESSON_END
                    and notice.result is not None
                    and notice.result.success
                    and not notice.result.stopped
                ):
                    self._start_recess_music()
            if processed:
                self._refresh_logs()
        finally:
            try:
                self.root.after(200, self._drain_notices)
            except tk.TclError:
                # Pencere kapatılırken bekleyen çağrı: pompa uygulamayla biter.
                pass

    def _render_critical_banner(self) -> None:
        """Kritik uyarıları modal pencere yerine kalıcı panelde gösterir.

        Son ön kontrol uyarıları da panelde tutulur; kritik girdi geldi diye
        mevcut uyarılar görünümden düşmez.
        """
        self._show_alerts(self._last_alerts)

    def _clear_critical_alerts(self) -> None:
        """Kritik uyarı geçmişini onaylayıp paneli güncel duruma döndürür."""
        if not self._require_permission("gunluk_eylem"):
            return
        if not (self.alerts.has_critical or self.alerts.has_warning):
            return
        count = self.alerts.clear()
        log_event(
            self.logger,
            "kritik_uyarilar_onaylandi",
            rol=self.role,
            adet=count,
        )
        self._show_alerts(self._last_alerts)

    def _stop_recess_music_silently(self) -> bool:
        """Teneffüs müziğini bildirimsiz keser; gerçekten bir şey kesildiyse True döner."""
        if hasattr(self, "recess_music"):
            return bool(self.recess_music.stop())
        return False

    def _start_recess_music(self) -> None:
        if not self.config.recess_music_enabled:
            return
        now = datetime.now()
        next_event = self.scheduler.next_event(now)
        if next_event is None or next_event.scheduled_at.date() != now.date():
            return
        remaining = (next_event.scheduled_at - now).total_seconds()
        if not 10 <= remaining <= 7_200:
            return
        relative = self.config.sounds.get(self.config.recess_music_track, "")
        source = self.data_dir / relative
        stop_at = next_event.scheduled_at - timedelta(seconds=1)
        if self.recess_music.start(
            source,
            self.config.selected_device,
            self.config.recess_music_volume,
            stop_at,
        ):
            log_event(
                self.logger,
                "teneffus_muzigi_basladi",
                parca=self.config.recess_music_track,
                ses_yuzde=self.config.recess_music_volume,
                bitis=stop_at.isoformat(timespec="seconds"),
            )
            return
        # Başlatılamadı: dosya kaynaklı gerekçe sessizce yutulmaz, günlüğe ve
        # uyarı paneline düşer (ör. güncelleme sonrası sınırı aşan müzik dosyası).
        reason = str(getattr(self.recess_music, "last_error", "") or "")
        if not reason:
            return
        log_event(
            self.logger,
            "teneffus_muzigi_baslatilamadi",
            parca=self.config.recess_music_track,
            neden=reason,
        )
        message = f"Teneffüs müziği başlatılamadı: {reason}"
        if self.alerts.add("uyarı", message):
            self.tray.notify(message, "Teneffüs müziği")
        self._render_critical_banner()

    def _export_logs(self) -> None:
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title="Günlüğü dışa aktar",
            defaultextension=".jsonl",
            filetypes=(("JSON satır günlüğü", "*.jsonl"),),
        )
        if not destination:
            return
        try:
            # Yetki istenmez (nöbetçi destek için günlük gönderebilir); bu
            # yüzden panel istemcilerinin adresleri dosyaya maskelenerek
            # yazılır (5a). Ekrandaki günlük görünümü maskesiz kalır.
            source = self.data_dir / "gunlukler" / "okul-zili.jsonl"
            count = export_masked_log(source, Path(destination))
        except OSError as exc:
            messagebox.showerror("Dışa aktarma hatası", str(exc), parent=self.root)
            return
        messagebox.showinfo(
            "Günlük dışa aktarıldı",
            f"{count} satır yazıldı. Ağ adreslerinin son bölümü gizlendi "
            "(ör. 192.168.1.x); bu bilgisayardan yapılan erişimler "
            "“bu bilgisayar” olarak görünür.",
            parent=self.root,
        )

    def _export_audit_trail(self) -> None:
        """Denetim izini adresleri maskeleyerek dışa aktarır (K9); yalnız yerel yönetici."""
        if not self._require_permission("yapilandir"):
            return
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title="Denetim izini dışa aktar",
            defaultextension=".csv",
            initialfile=f"okul-zili-denetim-izi-{datetime.now().strftime('%Y%m%d')}.csv",
            filetypes=(("Excel ile açılır tablo (CSV)", "*.csv"), ("Düz metin", "*.txt")),
        )
        if not destination:
            return
        try:
            count = self.audit.export(Path(destination), translate=audit_export_row)
        except AuditExportError as exc:
            messagebox.showerror("Dışa aktarma hatası", str(exc), parent=self.root)
            return
        log_event(self.logger, "panel_denetim_izi_aktarildi", adet=count)
        self._refresh_logs()
        messagebox.showinfo(
            "Denetim izi dışa aktarıldı",
            f"{count} kayıt yazıldı. Adreslerin son bölümü gizlendi (ör. 192.168.1.x); "
            "parola ya da serbest metin denetim izinde hiç tutulmaz.",
            parent=self.root,
        )

    def _analyze_pilot_logs(self) -> None:
        sources = filedialog.askopenfilenames(
            parent=self.root,
            title="Pilot günlüklerini seçin",
            filetypes=(("JSON satır günlüğü", "*.jsonl*"), ("Tüm dosyalar", "*.*")),
        )
        if not sources:
            return
        try:
            report = analyze_files(Path(source) for source in sources)
        except OSError as exc:
            messagebox.showerror("Pilot günlüğü okunamadı", str(exc), parent=self.root)
            return
        detail = format_report(report, minimum_days=5)
        if len(report.teaching_days) >= 5 and report.passes_safety_gate:
            messagebox.showinfo("Pilot günlük sonucu", detail, parent=self.root)
        else:
            messagebox.showwarning("Pilot günlük sonucu", detail, parent=self.root)

    def _remember_window_state(self) -> None:
        try:
            state = self.root.state()
        except tk.TclError:
            return
        if state in ("normal", "zoomed"):
            self._window_restore_state = state

    def _hide_to_taskbar(self) -> None:
        # Windows'ta tepsi hazırsa çarpı düğmesi uygulamayı kapatmaz: pencere
        # gizlenir, zil sistemi tepside sürer, kapatma tepsi menüsündendir.
        # Linux'ta (tepsi olsa da) ve tepsi hazır değilken kullanıcıya sorulur:
        # AppIndicator simgesi bazı masaüstlerinde görünmez ve gizlenen
        # pencere geri çağrılamaz; Evet küçültür (7.7), Hayır kapatır.
        self._remember_window_state()
        if close_button_action(sys.platform, self.tray.available) == CLOSE_HIDE:
            self.root.withdraw()
            self.tray.notify("Uygulama sistem tepsisinde çalışmaya devam ediyor.")
            log_event(self.logger, "pencere_tepsiye_alindi")
            return
        if messagebox.askyesno(
            "Uygulamayı gizle",
            "Pencere küçültülsün mü? Zil sistemi çalışmaya devam eder.\n\nTamamen kapatmak için Hayır'ı seçin.",
            parent=self.root,
        ):
            self.root.iconify()
            return
        if not self._require_permission("kapat"):
            self.root.iconify()
            return
        if messagebox.askyesno("Uygulamayı kapat", "Zil sistemi tamamen kapatılsın mı?", parent=self.root):
            self._exit_application()

    def _show_window(self) -> None:
        if not self.root.winfo_exists():
            return
        self.root.deiconify()
        # Tepsiden geri çağrılan pencere, gizlenmeden önceki boyutunda açılır.
        if self._window_restore_state == "zoomed" and not bool(self.root.attributes("-fullscreen")):
            try:
                self.root.state("zoomed")
            except tk.TclError:
                pass
        self.root.lift()
        self.root.focus_force()

    def _request_exit(self) -> None:
        self._show_window()
        if not self._require_permission("kapat"):
            return
        if messagebox.askyesno(
            "Uygulamayı kapat",
            "Okul Zili tamamen kapatılacak ve otomatik ziller duracak. Devam edilsin mi?",
            parent=self.root,
        ):
            self._exit_application()

    def _require_permission(self, action: str) -> bool:
        if is_action_allowed(self.role, action):
            return True
        log_event(
            self.logger,
            "yetkisiz_eylem_engellendi",
            level="uyarı",
            profil=self.role,
            eylem=action,
        )
        messagebox.showwarning(
            "Yetki gerekli",
            "Bu işlem seçili profil tarafından yapılamaz.",
            parent=self.root,
        )
        return False

    def _exit_application(self) -> None:
        log_event(self.logger, "uygulama_kapatildi")
        self._shutdown_event.set()
        self._scheduler_wake_event.set()
        self._stop_panel()
        try:
            # Bastırılan yinelemelerin özet satırları kapanışta yitirilmez.
            self.audit.flush_repeats()
        except Exception:
            pass
        self.playback.stop()
        self.recess_music.stop()
        self.tray.stop()
        if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
            self._scheduler_thread.join(timeout=3)
        self.root.destroy()


def _prepare_startup_root(root: tk.Tk) -> ttk.Frame:
    root.title("Okul Zili — Başlatılıyor")
    apply_window_icon(root)
    root.geometry("460x150")
    root.resizable(False, False)
    startup = ttk.Frame(root, padding=24)
    startup.pack(fill="both", expand=True)
    ttk.Label(startup, text="Okul Zili", font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(
        startup,
        text="İlk kurulum ve profil seçimi hazırlanıyor…",
    ).pack(anchor="w", pady=(12, 0))
    root.update_idletasks()
    root.deiconify()
    root.lift()
    return startup


def _reveal_main_window(root: tk.Tk) -> None:
    """Ana pencereyi görünür kılar ve CTk'nin açılış gizlemesini devre dışı bırakır.

    CustomTkinter, Windows'ta başlık çubuğu rengini ilk ``mainloop()`` çağrısında
    uygular; bunun için pencereyi gizler ve daha önce ``withdraw()`` çağrılmışsa
    geri açmaz. Giriş penceresi kapandığı anda ana pencerenin sistem tepsisine
    düşmüş gibi kaybolmasının nedeni buydu. Pencere burada gösterilip CTk'ye
    "pencere zaten açık" bildirilerek o döngü atlanır.
    """
    for flag in ("_withdraw_called_before_window_exists", "_iconify_called_before_window_exists"):
        if getattr(root, flag, False):
            setattr(root, flag, False)
    root.deiconify()
    root.lift()
    try:
        # CTk.update() pencereyi "var" olarak işaretler; mainloop artık
        # gizle/göster döngüsüne girmez.
        root.update()
    except tk.TclError:
        return
    titlebar = getattr(root, "_windows_set_titlebar_color", None)
    if callable(titlebar):
        try:
            titlebar(ctk.get_appearance_mode())
        except Exception:
            # Başlık çubuğu rengi kozmetiktir; uygulanamazsa açılış sürer.
            pass


def _create_admin_pin(root: tk.Tk, auth: AuthRepository) -> bool:
    """İlk açılışta yönetici PIN'ini modern pencerede oluşturur."""
    while not auth.has_admin_pin():
        dialog = PinDialog(root, "yonetici", first_run=True)
        root.wait_window(dialog)
        if dialog.result is None:
            return False
        try:
            auth.set_pin("yonetici", dialog.result)
        except ValueError as exc:
            messagebox.showerror("Geçersiz PIN", str(exc), parent=root)
    return True


def main() -> int:
    # Güvenlik duvarı bayrakları (K7): arayüz bu komutu yükseltilmiş (UAC) alt
    # süreç olarak başlatır. Pencere, günlük ya da tek-örnek kilidi kurulmaz;
    # çıkış kodu sonucu bildirir.
    firewall_exit = firewall_cli(sys.argv)
    if firewall_exit is not None:
        return firewall_exit
    if "--otomatik-baslatmayi-kur" in sys.argv:
        # Kurucu bu komutu kurulumu başlatan hesabın bağlamında çalıştırır
        # (Inno ExecAsOriginalUser); arayüz kurulmaz, çıkış kodu sonucu bildirir.
        installed, _detail = autostart.repair()
        return 0 if installed else 14
    if "--panel-kontrol" in sys.argv:
        # Yerel panel öz-testi (Faz 10): geçici veri diziniyle 127.0.0.1 üzerinde
        # boş bir kapıda sunucu açar, gerçek geri döngü isteğiyle /giris için 200
        # ve yanlış Host için 421 bekler. Arayüz kurulmaz; sunucu modülü yalnız
        # burada (ve panel açılırken) tembel yüklenir.
        from . import remote_panel

        panel_ok, panel_detail = remote_panel.self_test()
        if sys.stdout is not None:
            try:
                print(panel_detail)
            except (OSError, ValueError):
                pass
        return 0 if panel_ok else 16
    apply_process_identity()
    ctk.set_appearance_mode("light")
    if "--ses-cihazi-kontrol" in sys.argv:
        return 0 if PlatformAudioBackend().is_device_available("varsayilan") else 6
    if "--paket-kontrol" in sys.argv:
        import platform
        import shutil

        from .audio import validate_wave
        from .defaults import default_config
        from .sound_assets import BUNDLED_SOUND_ASSETS

        config = default_config()
        CalendarEngine(config).resolve(date.today())
        # Ses dönüştürücü: Windows paketinde miniaudio, Linux paketinde ffmpeg
        # bulunur (sound_catalog her ikisini de kullanabilir).
        if platform.system().lower() == "windows":
            import miniaudio

            if not miniaudio.__version__:
                return 8
        elif shutil.which("ffmpeg") is None:
            return 8
        with tempfile.TemporaryDirectory(prefix="okul-zili-paket-ses-") as directory:
            data_dir = Path(directory)
            ensure_generated_sounds(data_dir)
            for sound_id in BUNDLED_SOUND_ASSETS:
                valid, _detail = validate_wave(data_dir / "sesler" / f"{sound_id}.wav")
                if not valid:
                    return 9
        return 0
    if "--tepsi-kontrol" in sys.argv:
        tray = TrayController(
            lambda: None,
            lambda: None,
            lambda: None,
            lambda: None,
            lambda: None,
            lambda: None,
            lambda: None,
        )
        # start() yalnız simge gerçekten hazırsa True döner; stop() her yolda
        # çağrılır, yoksa pystray'in daemon olmayan iş parçacığı süreci asılı
        # tutar. Tk döngüsü olmadığından GTK ailesinde GLib kuyruğu elle işlenir.
        if not tray.start():
            return 3
        try:
            tray.update_status("Okul Zili — Tepsi kontrolü", critical=False, paused=False)
            tray.pump()
        finally:
            tray.stop()
        return 0
    if "--ilk-kurulum-kontrol" in sys.argv:
        root = ctk.CTk()
        root.withdraw()
        dialog = InitialSetupDialog(root, ())
        dialog.withdraw()
        dialog._save()
        valid = (
            dialog.result is not None
            and dialog.result.school_name == "Okulumuz"
            and len(dialog.result.weekly_schedule.get(0, ())) == 24
        )
        root.update_idletasks()
        root.destroy()
        return 0 if valid else 5
    if "--istisna-kontrol" in sys.argv:
        # O16/RuleEditor kabulü: diyaloglar Türkçe etiket ve gg.aa.yyyy
        # girişini iç değerlere doğru çeviriyor mu?
        root = ctk.CTk()
        root.withdraw()
        captured: dict[str, object] = {}
        editor = RuleEditor(root, None, {}, lambda item: captured.__setitem__("rule", item))
        editor.withdraw()
        editor.name_var.set("23 Nisan")
        editor.kind_var.set(RULE_LABELS[ExceptionKind.HOLIDAY])
        editor.start_var.set("23.04.2027")
        editor.end_var.set("23.04.2027")
        editor._save()
        saved_rule = captured.get("rule")
        rule_ok = (
            isinstance(saved_rule, DateRule)
            and saved_rule.kind is ExceptionKind.HOLIDAY
            and saved_rule.start == date(2027, 4, 23)
        )
        event_editor = EventEditor(root, None, lambda item: captured.__setitem__("event", item))
        event_editor.withdraw()
        event_editor.type_var.set(EVENT_LABELS[EventType.CEREMONY])
        event_editor.sound_var.set(SOUND_BY_ID["istiklal_sozlu"].label)
        event_editor.session_var.set(SESSION_LABELS["ortak"])
        event_editor._save()
        saved_event = captured.get("event")
        event_ok = (
            isinstance(saved_event, EventSpec)
            and saved_event.sound_id == "istiklal_sozlu"
            and saved_event.event_type is EventType.CEREMONY
            and saved_event.session == "ortak"
        )
        # Akademik takvim penceresi de gg.aa.yyyy gösterip aynı takvimi geri okumalı.
        calendar_template = academic_calendar_template(2026)
        calendar_dialog = AcademicCalendarDialog(root, calendar_template, lambda item: captured.__setitem__("calendar", item))
        calendar_dialog.withdraw()
        calendar_ok = calendar_dialog.variables["teaching_start"].get() == calendar_template.teaching_start.strftime("%d.%m.%Y")
        calendar_dialog._save()
        calendar_ok = calendar_ok and captured.get("calendar") == calendar_template
        root.update_idletasks()
        root.destroy()
        return 0 if rule_ok and event_ok and calendar_ok else 13
    if "--sinav-kontrol" in sys.argv:
        # Sınav planı kabulü: pencere girdiyi plana, plan üç anonsa dönüşüyor
        # mu; motor sınav penceresindeki ders zillerini susturuyor mu?
        from .defaults import default_config

        root = ctk.CTk()
        root.withdraw()
        exam_config = default_config()
        captured_exam: dict[str, DateRule] = {}
        exam_dialog = ExamDialog(root, None, exam_config.combined_weekly, lambda item: captured_exam.__setitem__("rule", item))
        exam_dialog.withdraw()
        exam_dialog.start_var.set("02.11.2026")
        exam_dialog.end_var.set("06.11.2026")
        exam_dialog.slot_rows[0][1].set("09:00")
        exam_dialog.slot_rows[0][2].set("40")
        exam_dialog._save()
        exam_rule = captured_exam.get("rule")
        exam_ok = exam_rule is not None and exam_rule.is_planned_exam and [
            item.sound_id for item in exam_rule.events
        ] == ["sinav_hazirlik", "sinav_basladi", "sinav_bitti"]
        if exam_ok and exam_rule is not None:
            exam_config.date_rules = [exam_rule]
            window_events = [
                event
                for event in CalendarEngine(exam_config).resolve(date(2026, 11, 2)).events
                if time(8, 55) <= event.scheduled_at.time() <= time(9, 40)
            ]
            exam_ok = len(window_events) == 3 and all(event.sound_id.startswith("sinav_") for event in window_events)
        root.update_idletasks()
        root.destroy()
        return 0 if exam_ok else 15
    if "--baslangic-kontrol" in sys.argv:
        root = ctk.CTk()
        startup = _prepare_startup_root(root)
        dialog = InitialSetupDialog(root, ())
        dialog.deiconify()
        dialog.lift()
        root.update_idletasks()
        root.update()
        valid = bool(
            root.winfo_exists()
            and dialog.winfo_exists()
            and dialog.winfo_width() >= 600
            and dialog.winfo_height() >= 600
        )
        dialog.grab_release()
        dialog.destroy()
        startup.destroy()
        root.destroy()
        return 0 if valid else 7
    if "--giris-penceresi-kontrol" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="okul-zili-giris-") as directory:
            root = ctk.CTk()
            startup = _prepare_startup_root(root)
            auth = AuthRepository(Path(directory) / "profiller.json")
            auth.set_pin("yonetici", "482613")
            dialog = LoginDialog(root, auth)
            result = {"code": 10}

            def verify_login_dialog() -> None:
                try:
                    visible = bool(dialog.winfo_exists() and dialog.winfo_viewable())
                    owns_input = dialog.grab_current() is dialog
                    result["code"] = 0 if visible and owns_input else 10
                finally:
                    if dialog.winfo_exists():
                        dialog.destroy()

            root.after(700, verify_login_dialog)
            root.wait_window(dialog)
            startup.destroy()
            root.destroy()
            return int(result["code"])
    if "--gozetimsiz-kontrol" in sys.argv:
        # O8 kabulü: uygulama giriş olmadan salt görüntülemeyle açılır,
        # zamanlayıcı çalışır, yönetim kilitlidir; girişle yetki açılır.
        with tempfile.TemporaryDirectory(prefix="okul-zili-gozetimsiz-") as directory:
            data_dir = Path(directory)
            (data_dir / "ilk-ses-testi.tamam").write_text("test", encoding="utf-8")
            root = ctk.CTk()
            root.withdraw()
            auth = AuthRepository(data_dir / "profiller.json")
            app = OkulZiliApp(root, data_dir, "goruntuleme", auth)
            result = {"code": 12}

            def verify_unattended() -> None:
                scheduler_alive = (
                    app._scheduler_thread is not None and app._scheduler_thread.is_alive()
                )
                locked = (
                    str(app.settings_button.cget("state")) == "disabled"
                    and str(app.run_button.cget("state")) == "disabled"
                )
                app.set_role("yonetici")
                unlocked = (
                    str(app.settings_button.cget("state")) == "normal"
                    and str(app.run_button.cget("state")) == "normal"
                )
                result["code"] = 0 if scheduler_alive and locked and unlocked else 12
                app._shutdown_event.set()
                app._scheduler_wake_event.set()
                app.recess_music.stop()
                if app._scheduler_thread is not None:
                    app._scheduler_thread.join(timeout=2)
                app._stop_panel()
                app.tray.stop()
                for handler in list(app.logger.handlers):
                    handler.close()
                    app.logger.removeHandler(handler)
                root.destroy()

            root.after(1200, verify_unattended)
            try:
                root.mainloop()
            except tk.TclError as exc:
                if "application has been destroyed" not in str(exc):
                    raise
            return int(result["code"])
    if "--arayuz-kontrol" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="okul-zili-arayuz-") as directory:
            data_dir = Path(directory)
            (data_dir / "ilk-ses-testi.tamam").write_text("test", encoding="utf-8")
            root = ctk.CTk()
            root.withdraw()
            auth = AuthRepository(data_dir / "profiller.json")
            app = OkulZiliApp(root, data_dir, "yonetici", auth)
            app._show_page("program")
            result = {"ok": False}
            result["code"] = 4

            def finish() -> None:
                if not app.schedule_tree.winfo_exists() or len(app.schedule_tree["columns"]) == 0:
                    result["code"] = 41
                elif not isinstance(app.schedule_page, ctk.CTkScrollableFrame):
                    result["code"] = 45
                elif any(isinstance(child, ctk.CTkScrollbar) for child in app.schedule_table_card.winfo_children()):
                    result["code"] = 46
                elif int(app.schedule_tree.cget("height")) < len(app.schedule_tree.get_children()):
                    result["code"] = 47
                else:
                    initial_view = app.schedule_page._parent_canvas.yview()
                    if initial_view[1] < 1.0:
                        app.schedule_page._parent_canvas.yview_moveto(1.0)
                    moved_view = app.schedule_page._parent_canvas.yview()
                    if initial_view[1] < 1.0 and moved_view[0] <= initial_view[0]:
                        result["code"] = 49
                    elif len(app.preflight_tree.get_children()) == 0:
                        result["code"] = 42
                    elif len(app.sound_tree.get_children()) != len(SOUND_DEFINITIONS):
                        result["code"] = 44
                    elif not app.tray.available:
                        result["code"] = 43
                    elif not app.schedule_tree.tag_configure("oddrow", "background"):
                        # Zebra satır etiketleri ilk açılışta tanımlı olmalı.
                        result["code"] = 52
                    else:
                        # Kalıcı durum şeridi: duraklatınca "Zilleri sürdür"
                        # kısayoluyla görünür, sürdürünce kendiliğinden gizlenir.
                        app._set_scheduler_paused(True)
                        shown = bool(
                            app.status_strip.winfo_manager()
                            and app.status_resume_button.winfo_manager()
                            and app.status_badge.winfo_manager()
                        )
                        app._set_scheduler_paused(False)
                        hidden = not app.status_strip.winfo_manager() and not app.status_badge.winfo_manager()
                        if not shown:
                            result["code"] = 50
                        elif not hidden:
                            result["code"] = 51
                        else:
                            result["ok"] = True
                            result["code"] = 0
                app._shutdown_event.set()
                app._scheduler_wake_event.set()
                app.recess_music.stop()
                if app._scheduler_thread is not None:
                    app._scheduler_thread.join(timeout=2)
                app._stop_panel()
                app.tray.stop()
                for handler in list(app.logger.handlers):
                    handler.close()
                    app.logger.removeHandler(handler)
                root.destroy()

            root.after(1400, finish)
            try:
                root.mainloop()
            except tk.TclError as exc:
                if "application has been destroyed" not in str(exc):
                    raise
            return int(result["code"])
    data_dir = user_data_dir()
    ctk.set_appearance_mode(load_appearance(data_dir / "arayuz.json"))
    instance_lock = SingleInstanceLock(data_dir / "okul-zili.lock")
    if not instance_lock.acquire():
        instance_lock.request_activation()
        return 0
    root = ctk.CTk()
    startup = _prepare_startup_root(root)
    app: OkulZiliApp | None = None

    def poll_activation() -> None:
        if instance_lock.consume_activation_request():
            if app is not None:
                # Tepsiden geri çağırmayla aynı yol: büyütülmüş durum korunur.
                app._show_window()
            else:
                root.deiconify()
                root.state("normal")
                root.lift()
                root.focus_force()
        root.after(350, poll_activation)

    instance_lock.consume_activation_request()
    root.after(350, poll_activation)
    try:
        auth = AuthRepository(data_dir / "profiller.json")
        if auth.recovery_note:
            messagebox.showwarning("Profil dosyası", auth.recovery_note, parent=root)
        if not auth.has_admin_pin() and not _create_admin_pin(root, auth):
            root.destroy()
            return 0
        config_path = data_dir / "ayarlar.json"
        first_run = not config_path.exists()
        if first_run:
            setup = InitialSetupDialog(root, PlatformAudioBackend().list_devices())
            root.wait_window(setup)
            if setup.result is None:
                root.destroy()
                return 0
            try:
                ConfigRepository(config_path).save(setup.result)
            except ConfigError as exc:
                messagebox.showerror(
                    "İlk kurulum kaydedilemedi", str(exc), parent=root
                )
                root.destroy()
                return 1
        startup.destroy()
        root.withdraw()
        # Gözetimsiz açılış: uygulama girişten önce salt görüntüleme
        # yetkisiyle kurulur, zamanlayıcı hemen çalışmaya başlar. Giriş
        # penceresi yalnız yetki yükseltir; kapatılırsa ziller çalmaya
        # devam eder ve yönetim işlevleri PIN'e kadar kilitli kalır.
        app = OkulZiliApp(root, data_dir, "goruntuleme", auth)
        _reveal_main_window(root)
        dialog = LoginDialog(root, auth, LoginThrottle(data_dir / "giris-denemeleri.json"))
        root.wait_window(dialog)
        if dialog.result is not None:
            app.set_role(dialog.result)
        if first_run:
            # Zil saatleri kurulumda sorulmaz; kullanıcı doğrudan ders zilleri
            # sayfasında karşılanır.
            app.focus_schedule_page()
        # Giriş sonrası pencere açık kalır; sistem tepsisine yalnız kullanıcı
        # çarpı düğmesine bastığında iner.
        app._show_window()
        root.mainloop()
    except Exception as exc:
        try:
            if app is not None:
                # pystray iş parçacığı daemon değildir; durdurulmazsa süreç
                # asılı kalır ve kilit bırakıldığı için ikinci örnek açılabilir.
                app._shutdown_event.set()
                app._stop_panel()
                app.tray.stop()
            root.deiconify()
            root.lift()
            messagebox.showerror("Beklenmeyen hata", str(exc), parent=root)
        finally:
            root.destroy()
        return 1
    finally:
        instance_lock.release()
    return 0
