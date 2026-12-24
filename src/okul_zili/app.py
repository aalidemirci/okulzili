from __future__ import annotations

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
from .config import ConfigError, ConfigRepository
from .day_view import (
    DAY_KINDS,
    DayInfo,
    academic_months,
    bell_rows,
    day_periods,
    describe_day,
    lesson_slots,
    notice_outcome,
    period_progress,
    relative_when,
)
from .defaults import (
    apply_general_settings,
    build_dual_sessions,
    copy_schedule_to_days,
    generate_from_day_schedule,
    repair_session_overlap,
    reset_weekly_schedule,
)
from .domain import AcademicCalendar, DateRule, DaySchedule, EventSpec, EventType, ExceptionKind, SchoolConfig, SessionSchedule, parse_clock, sort_specs
from .icons import icon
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
from .toolkit import ctk
from .tray import CLOSE_HIDE, TrayController, close_button_action
from .ui_theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_INK,
    ACCENT_STRONG,
    ACCENT_STRONG_HOVER,
    BORDER,
    CANVAS,
    CRITICAL,
    CRITICAL_BG,
    CRITICAL_TEXT,
    DANGER,
    DANGER_HOVER,
    HERO_BG,
    HERO_MUTED,
    HERO_TEXT,
    HERO_TRACK,
    HOVER,
    INFO_BG,
    INFO_TEXT,
    INK,
    INK_SUBTLE,
    INPUT,
    MUTED,
    NAV_ACCENT,
    NAV_ACTIVE,
    NAV_BG,
    NAV_HOVER,
    NAV_MUTED,
    NAV_TEXT,
    SUCCESS,
    SURFACE,
    SURFACE_ALT,
    WARNING,
    WARNING_BG,
    WARNING_TEXT,
    Color,
    display_font,
    font_family,
    format_countdown,
    load_appearance,
    matches_log_filter,
    mono_font,
    native_font,
    operational_banner,
    resolve,
    save_appearance,
    ui_font,
    use_ui_font_by_default,
)
from .widgets import DataTable, DayRibbon, Toast, YearCalendar, card, legend, scaling_of, section_title
from .dialogs import (
    DUAL_SESSION_NAMES,
    EDUCATION_MODES,
    EVENT_LABELS,
    MODE_DUAL,
    MODE_FULL_DAY,
    MONTHS,
    RULE_LABELS,
    SESSION_ID_BY_NAME,
    SESSION_LABELS,
    SESSION_NAME_AFTERNOON,
    SESSION_NAME_FULL_DAY,
    SESSION_NAME_MORNING,
    WEEKDAY_SHORT,
    WEEKDAYS,
    AcademicCalendarDialog,
    CeremonyDialog,
    ChoiceDialog,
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
    ScheduleResetDialog,
    SettingsDialog,
    SoundTestDialog,
)

# Ön kontrol arka planda bu aralıkla yenilenir (7.5).
PREFLIGHT_REFRESH_MS = 5 * 60 * 1000

# Sayfa başlıkları üst çubukta gösterilir; sayfa gövdesi doğrudan içerikle başlar.
PAGE_TITLES = {
    "durum": ("Genel durum", "Bugünün zilleri, uyarılar ve hızlı eylemler"),
    "program": ("Ders zilleri", "Günü seçin, ders akışını yazın, sonucu tabloda görün"),
    "takvim": ("Akademik takvim", "Hangi gün zil çalacağını bütün ders yılı boyunca görün"),
    "istisnalar": ("Tatil ve törenler", "Belirli günlerde haftalık programı değiştiren kayıtlar"),
    "sesler": ("Sesler ve sirenler", "Her zil, tören ve tatbikat için çalınacak kayıt"),
    "kontrol": ("Sistem kontrolü", "Zilin çalmasını engelleyebilecek her şey tek listede"),
    "gunluk": ("Olay günlüğü", "Çalan, çalmayan ve yedek sesle tamamlanan zillerin kaydı"),
    "hakkinda": ("Hakkında ve lisans", "Sürüm, güncelleme, iletişim ve kullanım koşulları"),
}

# Etkin olmayan düğmenin yazı ve simge rengi.
DISABLED_INK: Color = ("#8497A2", "#5F7886")

# Beyaz rakamın iki temada da okunduğu koyu turuncu (kenar çubuğu rozeti).
WARNING_DOT = "#B54708"

# (seviye, olay kodu, kaynak, aranan tam satır, tablo sütunları)
LogRecord = tuple[str, str, str, str, tuple[str, str, str, str]]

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
    "sistem_tepsisi_hatasi": "Sistem tepsisi hatası",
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


def log_columns(item: dict[str, object]) -> tuple[str, str, str, str]:
    """Bir JSONL günlük kaydının (zaman, düzey, olay, ayrıntı) sütunları."""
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
    return stamp, LOG_LEVEL_LABELS.get(level, level.capitalize()), title, detail


def format_log_line(item: dict[str, object]) -> str:
    """Bir JSONL günlük kaydını okunur tek satıra çevirir (arama bu metinde yapılır)."""
    stamp, level, title, detail = log_columns(item)
    line = f"{stamp}  ·  {level}  ·  {title}"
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
            music_active=lambda: self.recess_music.active,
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
        self._next_headline_size = 0
        self._stop_button_playing: bool | None = None
        # Bugünün zil listesi: sonucu bu çalışmada görülen olaylar (bkz. notice_outcome)
        # ve takvim motorundan gün/ayar değişince yenilenen önbellek.
        self._bell_outcomes: dict[str, str] = {}
        self._today_source_key: tuple[date, int] | None = None
        self._loading_day_form = False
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
            self.panel_badge.pack(side="left", padx=(8, 0))
        if not self.panel_strip.winfo_manager():
            self.panel_strip.pack(fill="x", padx=24, pady=(0, 10), before=self.page_host)

    def _fit_panel_remote_label(self, event: object = None) -> None:
        """Son uzak eylem satırını şeridin genişliğine göre alt satıra kaydırır (kesilmez)."""
        try:
            width = int(self.panel_strip.winfo_width() / scaling_of(self.root))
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
        self._notify_done(
            f"{closed} panel oturumu kapatıldı. Panel açık kalır; herkes yeniden parola girer."
            if closed
            else "Açık panel oturumu yok."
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
        use_ui_font_by_default()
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
        self._build_sidebar(shell)

        content = ctk.CTkFrame(shell, fg_color=CANVAS, corner_radius=0)
        content.pack(side="left", fill="both", expand=True)
        top = ctk.CTkFrame(content, fg_color="transparent", height=60)
        top.pack(fill="x", padx=24, pady=(14, 10))
        top.pack_propagate(False)
        # Sağdaki düğmeler önce yerleşir: dar pencerede başlık kısalır, acil
        # "Sesi durdur" düğmesi hiçbir genişlikte ekran dışında kalmaz.
        self.header_stop_button = self._action_button(top, "Sesi durdur", self._stop_audio, width=124, icon_name="dur", destructive=True)
        self.header_stop_button.pack(side="right", padx=(8, 0))
        self.management_button = self._action_button(top, "Yönetim", self._open_management_center, width=108, icon_name="ayar")
        self.management_button.pack(side="right", padx=(8, 0))
        self.profile_button = self.management_button
        self.backup_button = self.management_button
        self.settings_button = self.management_button
        # Gözetimsiz açılışta uygulama salt görüntülemeyle kurulur; bu düğme
        # çalışırken PIN ile yetki yükseltmenin tek yoludur.
        self.login_button = self._action_button(top, "Giriş", self._open_login, width=92, icon_name="giris", primary=True)
        # Yetkili oturumu kiosk bilgisayarda açık bırakmamak için tek tıkla
        # salt görüntülemeye dönüş (7.4).
        self.lock_button = self._action_button(top, "Kilitle", self._lock_session, width=92, icon_name="kilit")
        self.lock_button.pack(side="right", padx=(8, 0))
        # Genel durumda büyük saat zaten vardır; bu küçük saat öbür sayfalarda görünür.
        self.header_clock = ctk.CTkFrame(top, fg_color="transparent")
        self.clock_label = ctk.CTkLabel(self.header_clock, text="", height=22, text_color=INK, font=ui_font(15, "bold"), anchor="e")
        self.clock_label.pack(fill="x", pady=(8, 0))
        self.header_next_label = ctk.CTkLabel(self.header_clock, text="", height=18, text_color=MUTED, font=ui_font(12), anchor="e")
        self.header_next_label.pack(fill="x")
        self.badge_host = ctk.CTkFrame(top, fg_color="transparent", width=1, height=1)
        self.badge_host.pack(side="right", padx=(8, 0))
        # Yalnız panel çalışırken görünür (bkz. _render_panel_badge).
        self.panel_badge = ctk.CTkLabel(self.badge_host, text="", fg_color=WARNING_BG, text_color=WARNING_TEXT, corner_radius=8, height=28, padx=8, font=ui_font(12, "bold"))
        # Duraklatma / sessize alma / canlı yayın rozeti: zilleri durdurduğunu unutmamak için üst çubukta da görünür.
        self.status_badge = ctk.CTkLabel(self.badge_host, text="", fg_color=DANGER, text_color="#FFFFFF", corner_radius=8, height=28, padx=8, font=ui_font(12, "bold"))
        heading = ctk.CTkFrame(top, fg_color="transparent")
        self.page_heading_frame = heading
        heading.pack(side="left", fill="both", expand=True)
        self._active_page = "durum"
        top.bind("<Configure>", self._fit_header)
        self.page_title_label = ctk.CTkLabel(heading, text="", height=32, text_color=INK, font=display_font(24), anchor="w")
        self.page_title_label.pack(fill="x", pady=(2, 0))
        self.page_subtitle_label = ctk.CTkLabel(heading, text="", height=20, text_color=MUTED, font=ui_font(12), anchor="w")
        self.page_subtitle_label.pack(fill="x")

        self.page_host = ctk.CTkFrame(content, fg_color="transparent", corner_radius=0)
        self.page_host.pack(fill="both", expand=True, padx=24, pady=(0, 18))
        # Kalıcı durum şeridi: ziller duraklatıldığında, bugün sessize alındığında
        # veya bir yayın sürerken hangi sayfada olunursa olunsun üstte görünür ve
        # tek tıkla "Zilleri sürdür" / "Sessize almayı kaldır" / "Durdur" sunar.
        self.status_strip = ctk.CTkFrame(content, fg_color=CRITICAL_BG, corner_radius=12, border_width=1, border_color=DANGER)
        self.status_strip_label = ctk.CTkLabel(self.status_strip, text="", anchor="w", justify="left", text_color=CRITICAL_TEXT, font=ui_font(12, "bold"))
        self.status_resume_button = ctk.CTkButton(self.status_strip, text="Zilleri sürdür", image=icon("oynat", "#FFFFFF", 14), width=136, height=32, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=lambda: self._set_scheduler_paused(False), font=ui_font(12, "bold"))
        self.status_unmute_button = ctk.CTkButton(self.status_strip, text="Sessize almayı kaldır", width=156, height=32, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=WARNING_TEXT, border_width=1, border_color=WARNING, command=lambda: self._set_muted_today(False), font=ui_font(12, "bold"))
        self.status_stop_button = ctk.CTkButton(self.status_strip, text="Durdur", image=icon("dur", "#FFFFFF", 14), width=102, height=32, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=self._stop_audio, font=ui_font(12, "bold"))
        self.status_strip_label.pack(side="left", fill="x", expand=True, padx=(14, 10), pady=9)
        self.status_strip.bind("<Configure>", self._fit_status_label)
        self._status_banner_key: object = None
        # Panel şeridi (K8): yalnız panel çalışırken, sayfaların üstünde görünür
        # (bkz. _render_panel_badge). Adres, son uzak eylem ve tek tık kapatma.
        strip_font = ui_font(12, "bold")
        self.panel_strip = ctk.CTkFrame(content, fg_color=WARNING_BG, corner_radius=12)
        # Üst satır: adres ve düğmeler. Alt satır: son uzak eylem (tam genişlik,
        # dar pencerede alt satıra kayar; satırın sonu — eylemin sonucu — kesilmez).
        strip_top = ctk.CTkFrame(self.panel_strip, fg_color="transparent")
        strip_top.pack(fill="x")
        ctk.CTkLabel(strip_top, text="Panel adresi", text_color=WARNING_TEXT, font=strip_font).pack(side="left", padx=(14, 6), pady=(6, 2))
        self.panel_address_label = ctk.CTkLabel(strip_top, text="", text_color=WARNING_TEXT, font=mono_font(12, "bold"))
        self.panel_address_label.pack(side="left", pady=(6, 2))
        self.panel_copy_button = ctk.CTkButton(strip_top, text="Adresi kopyala", width=112, height=28, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._copy_panel_address, font=strip_font)
        self.panel_copy_button.pack(side="left", padx=(8, 12), pady=(6, 2))
        self.panel_close_button = ctk.CTkButton(strip_top, text="Paneli kapat", width=104, height=28, corner_radius=8, fg_color=DANGER, hover_color=DANGER_HOVER, text_color="#FFFFFF", command=self._close_panel_now, font=strip_font)
        self.panel_close_button.pack(side="right", padx=(6, 12), pady=(6, 2))
        self.panel_sessions_button = ctk.CTkButton(strip_top, text="Oturumları kapat", width=124, height=28, corner_radius=8, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, command=self._close_panel_sessions, font=strip_font)
        self.panel_sessions_button.pack(side="right", pady=(6, 2))
        self.panel_remote_label = ctk.CTkLabel(self.panel_strip, text="", anchor="w", justify="left", wraplength=820, text_color=WARNING_TEXT, font=ui_font(12))
        self.panel_remote_label.pack(fill="x", padx=14, pady=(0, 6))
        self.panel_strip.bind("<Configure>", self._fit_panel_remote_label)

        self.page_host.rowconfigure(0, weight=1)
        self.page_host.columnconfigure(0, weight=1)
        dashboard_page, self.dashboard = self._scroll_page()
        schedule_host, self.schedule_page = self._scroll_page()
        about_host, self.about_page = self._scroll_page()
        self.calendar_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.rules_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.sounds_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.preflight_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.logs_page = ctk.CTkFrame(self.page_host, fg_color="transparent")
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
        for position, key in enumerate(self.pages, start=1):
            self.root.bind(f"<Control-Key-{position}>", lambda _event, selected=key: self._show_page(selected))
        self._toast = Toast(content)
        self._build_dashboard()
        self._build_schedule()
        self._build_calendar()
        self._build_rules()
        self._build_sounds()
        self._build_preflight()
        self._build_logs()
        self._build_about()
        self._show_page("durum")

    def _fit_header(self, event: tk.Event) -> None:
        """Dar pencerede rozetler başlığı kesmesin: aynı bilgi durum şeridinde de yazar."""
        available = event.width / scaling_of(self.root)
        roomy = available >= 920
        self._header_clock_fits = available >= 760
        self._place_header_clock()
        if roomy and not self.badge_host.winfo_manager():
            self.badge_host.pack(side="right", padx=(8, 0), before=self.page_heading_frame)
        elif not roomy and self.badge_host.winfo_manager():
            self.badge_host.pack_forget()

    def _place_header_clock(self) -> None:
        """Üstteki saat; genel durumda kart zaten gösterir, dar pencerede başlığa yer açar."""
        wanted = self._active_page != "durum" and getattr(self, "_header_clock_fits", True)
        if not wanted:
            self.header_clock.pack_forget()
        elif not self.header_clock.winfo_manager():
            self.header_clock.pack(side="right", padx=(8, 4), before=self.badge_host if self.badge_host.winfo_manager() else self.page_heading_frame)

    def _scroll_page(self) -> tuple[ctk.CTkFrame, ctk.CTkScrollableFrame]:
        host = ctk.CTkFrame(self.page_host, fg_color="transparent", corner_radius=0)
        page = ctk.CTkScrollableFrame(
            host, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=BORDER, scrollbar_button_hover_color=MUTED,
        )
        page.pack(fill="both", expand=True)
        return host, page

    def _build_sidebar(self, shell: ctk.CTkFrame) -> None:
        sidebar = ctk.CTkFrame(shell, fg_color=NAV_BG, corner_radius=0, width=228)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(20, 0))
        self._sidebar_brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(38, 38))
        ctk.CTkLabel(brand, text="", image=self._sidebar_brand_image, width=38, height=38).pack(side="left")
        ctk.CTkLabel(brand, text="Okul Zili", text_color="#FFFFFF", font=display_font(19), anchor="w").pack(side="left", padx=(12, 0))
        # Okulun adı ve etkin profil hangi sayfada olunursa olunsun burada durur.
        self.school_label = ctk.CTkLabel(sidebar, text=self.config.school_name, text_color=NAV_TEXT, font=ui_font(13, "bold"), anchor="w", justify="left", wraplength=188)
        self.school_label.pack(fill="x", padx=20, pady=(12, 0))
        self.role_label = ctk.CTkLabel(sidebar, text=f"{ROLE_LABELS.get(self.role, self.role)} profili", height=18, text_color=NAV_MUTED, font=ui_font(12), anchor="w")
        self.role_label.pack(fill="x", padx=20, pady=(0, 10))

        self.version_label = ctk.CTkLabel(sidebar, text=f"Sürüm {__version__} · çevrimdışı çalışır", height=18, justify="left", anchor="w", text_color=NAV_MUTED, font=ui_font(11))
        self.version_label.pack(side="bottom", fill="x", padx=20, pady=(4, 14))
        # Yalnız yeni sürüm bilindiğinde, sürüm satırının hemen üstünde görünür.
        self.update_nav_button = ctk.CTkButton(sidebar, text="", anchor="w", image=icon("disari", "#FFFFFF", 16), command=lambda: self._show_page("hakkinda"), height=36, corner_radius=8, fg_color=ACCENT_STRONG, hover_color=ACCENT_STRONG_HOVER, text_color="#FFFFFF", font=ui_font(12, "bold"))
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        about_button = self._nav_button(sidebar, "hakkinda", "Hakkında ve lisans", "bilgi")
        about_button.pack(side="bottom", fill="x", padx=10, pady=1)
        self.theme_button = ctk.CTkButton(sidebar, text="", anchor="w", command=self._toggle_appearance, height=36, corner_radius=8, fg_color="transparent", hover_color=NAV_HOVER, text_color=NAV_TEXT, font=ui_font(13))
        self.theme_button.pack(side="bottom", fill="x", padx=10, pady=1)
        self._update_theme_button()
        for caption, entries in (
            ("", (("durum", "Genel durum", "pano"),)),
            ("Planlama", (("program", "Ders zilleri", "saat"), ("takvim", "Akademik takvim", "takvim"), ("istisnalar", "Tatil ve törenler", "bayrak"))),
            ("Ses ve sistem", (("sesler", "Sesler ve sirenler", "hoparlor"), ("kontrol", "Sistem kontrolü", "nabiz"), ("gunluk", "Olay günlüğü", "liste"))),
        ):
            if caption:
                ctk.CTkLabel(sidebar, text=caption, height=18, text_color=NAV_MUTED, font=ui_font(11), anchor="w").pack(fill="x", padx=22, pady=(10, 2))
            for key, label, icon_name in entries:
                self._nav_button(sidebar, key, label, icon_name).pack(fill="x", padx=10, pady=1)
        # Sistem kontrolünde bekleyen sorun sayısı; sayfa açılmadan görünür.
        self.nav_alert_badge = ctk.CTkLabel(self.nav_buttons["kontrol"], text="", width=22, height=20, corner_radius=10, text_color="#FFFFFF", fg_color=DANGER, font=ui_font(11, "bold"))
        self.nav_alert_badge.bind("<Button-1>", lambda _event: self._show_page("kontrol"))

    def _nav_button(self, parent: tk.Misc, key: str, label: str, icon_name: str) -> ctk.CTkButton:
        button = ctk.CTkButton(
            parent, text=label, image=icon(icon_name, NAV_MUTED, 18), compound="left", anchor="w",
            command=lambda: self._show_page(key), height=36, corner_radius=8, border_spacing=6,
            fg_color="transparent", hover_color=NAV_HOVER, text_color=NAV_TEXT, font=ui_font(13),
        )
        self.nav_buttons[key] = button
        self._nav_icons = getattr(self, "_nav_icons", {})
        self._nav_icons[key] = icon_name
        return button

    def _apply_ttk_theme(self) -> None:
        style = self._ttk_style
        scale = scaling_of(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=resolve(CANVAS))
        style.configure("TLabel", background=resolve(CANVAS), foreground=resolve(INK), font=native_font(13, "normal", scale))
        # Satır yüksekliği ve yazı boyutu CTk ile aynı ekran ölçeğini izler;
        # %125–150 ölçekli Windows'ta tablo yazısı satırına sığar.
        for name, row_height in (("Treeview", 36), ("Schedule.Treeview", 34), ("Compact.Treeview", 30)):
            style.configure(
                name,
                rowheight=round(row_height * scale),
                font=native_font(13, "normal", scale),
                background=resolve(SURFACE),
                fieldbackground=resolve(SURFACE),
                foreground=resolve(INK_SUBTLE),
                borderwidth=0,
                relief="flat",
            )
            style.layout(name, [("Treeview.treearea", {"sticky": "nswe"})])
            style.configure(
                f"{name}.Heading",
                font=native_font(12, "bold", scale),
                background=resolve(SURFACE),
                foreground=resolve(MUTED),
                padding=(round(4 * scale), round(8 * scale)),
                borderwidth=0,
                relief="flat",
            )
            style.map(f"{name}.Heading", background=[("active", resolve(SURFACE_ALT))])
            style.map(
                name,
                background=[("selected", resolve(ACCENT))],
                foreground=[("selected", resolve(ACCENT_INK))],
            )
        for table in getattr(self, "_tables", ()):
            table.apply_theme()

    def _toggle_appearance(self) -> None:
        self.appearance = "dark" if self.appearance == "light" else "light"
        ctk.set_appearance_mode(self.appearance)
        try:
            save_appearance(self.appearance_path, self.appearance)
        except OSError as exc:
            # Görünüm bu oturumda uygulanır; yalnız kalıcı yazılamamıştır.
            log_event(self.logger, "arayuz_temasi", level="uyarı", tema=self.appearance, hata=str(exc))
        self.root.configure(background=resolve(NAV_BG))
        self._apply_ttk_theme()
        self._update_theme_button()
        # Tuval çizimleri CTk temasını kendiliğinden izlemez.
        self.day_ribbon.redraw()
        self.year_calendar.redraw()
        log_event(self.logger, "arayuz_temasi", tema=self.appearance)

    def _notify_done(self, text: str) -> None:
        """Onay beklemeyen başarı bildirimi; kullanıcının tıklaması gerekmez."""
        self._toast.show(text)

    def _open_management_center(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        existing = getattr(self, "_management_window", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return
        self._management_window = ChoiceDialog(
            self.root,
            "Yönetim merkezi",
            "Okul ayarları, yetki profilleri ve veri güvenliği tek yerde.",
            (
                ("ayar", "Okul ve cihaz ayarları", "Okul adı, ses cihazı ve çalışma toleransları", self._open_settings),
                ("profil", "Yetki profilleri", "Yönetici, nöbetçi ve görüntüleme PIN'leri", self._open_profile_manager),
                ("arsiv", "Yedekleme ve geri yükleme", "Ayarları ve sesleri tek dosyaya alın veya geri yükleyin", self._backup_menu),
                ("ag", "Yerel panel", "Tarayıcıdan zil kontrolü; varsayılan kapalı", self._open_panel_settings),
                ("disari", "Denetim izini dışa aktar", "Panel girişleri ve eylemleri; adresler maskelenir", self._export_audit_trail),
            ),
        )

    def _update_theme_button(self) -> None:
        light = self.appearance == "light"
        self.theme_button.configure(text="Koyu tema" if light else "Açık tema", image=icon("ay" if light else "gunes", NAV_MUTED, 18), border_spacing=6)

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
        self._active_page = key
        self.pages[key].tkraise()
        title, subtitle = PAGE_TITLES[key]
        self.page_title_label.configure(text=title)
        self.page_subtitle_label.configure(text=subtitle)
        for page_key, button in self.nav_buttons.items():
            active = page_key == key
            button.configure(
                fg_color=NAV_ACTIVE if active else "transparent",
                hover_color=NAV_ACTIVE if active else NAV_HOVER,
                text_color="#FFFFFF" if active else NAV_TEXT,
                font=ui_font(13, "bold" if active else "normal"),
                image=icon(self._nav_icons[page_key], NAV_ACCENT if active else NAV_MUTED, 18),
            )
        self._place_header_clock()
        if key == "takvim":
            self._render_year_calendar()

    def _build_dashboard(self) -> None:
        self.dashboard_overview = ctk.CTkFrame(self.dashboard, fg_color="transparent")
        self.dashboard_overview.pack(fill="both", expand=True)
        grid = self.dashboard_overview

        # Zil uygulamasının kalbi saattir: kartın solunda büyük canlı saat,
        # ortasında içinde bulunulan ders, sağında sonraki zil durur.
        self.dashboard_hero = ctk.CTkFrame(grid, fg_color=HERO_BG, corner_radius=16, height=148)
        self.dashboard_hero.grid_propagate(False)
        self.dashboard_hero.columnconfigure(0, weight=5, uniform="kahraman")
        self.dashboard_hero.columnconfigure((1, 2), weight=4, uniform="kahraman")
        self.dashboard_hero.rowconfigure(0, weight=1)
        clock_column = ctk.CTkFrame(self.dashboard_hero, fg_color="transparent")
        clock_column.grid(row=0, column=0, sticky="nsew", padx=(22, 4), pady=(16, 10))
        self.hero_date = ctk.CTkLabel(clock_column, text="", height=20, text_color=HERO_MUTED, font=ui_font(13), anchor="w")
        self.hero_date.pack(fill="x")
        self.hero_clock = ctk.CTkLabel(clock_column, text="--:--:--", text_color=HERO_TEXT, font=display_font(50), anchor="w")
        self.hero_clock.pack(fill="x", pady=(6, 0))
        period_column = ctk.CTkFrame(self.dashboard_hero, fg_color="transparent")
        period_column.grid(row=0, column=1, sticky="nsew", padx=8, pady=(16, 10))
        ctk.CTkLabel(period_column, text="Şu an", height=20, text_color=HERO_MUTED, font=ui_font(13), anchor="w").pack(fill="x")
        self.period_label = ctk.CTkLabel(period_column, text="—", height=36, text_color=HERO_TEXT, font=display_font(22), anchor="w", justify="left")
        self.period_label.pack(fill="x", pady=(6, 0))
        self.period_bar = ctk.CTkProgressBar(period_column, height=6, corner_radius=3, fg_color=HERO_TRACK, progress_color=NAV_ACCENT, border_width=0)
        self.period_bar.pack(fill="x", pady=(5, 5))
        self.period_bar.set(0)
        self.period_detail = ctk.CTkLabel(period_column, text="", height=20, text_color=HERO_MUTED, font=ui_font(12), anchor="nw", justify="left")
        self.period_detail.pack(fill="x")
        next_column = ctk.CTkFrame(self.dashboard_hero, fg_color="transparent")
        next_column.grid(row=0, column=2, sticky="nsew", padx=(8, 16), pady=(16, 10))
        self.next_heading_label = ctk.CTkLabel(next_column, text="Sonraki zil", height=20, text_color=HERO_MUTED, font=ui_font(13), anchor="w")
        self.next_heading_label.pack(fill="x")
        self.next_label = ctk.CTkLabel(next_column, text="—", height=36, text_color=HERO_TEXT, font=display_font(28), anchor="w")
        self.next_label.pack(fill="x", pady=(6, 0))
        self.next_detail = ctk.CTkLabel(next_column, text="", text_color=HERO_MUTED, font=ui_font(12), anchor="nw", justify="left")
        self.next_detail.pack(fill="x")

        self.dashboard_health = card(grid, height=148, corner_radius=16)
        self.dashboard_health.pack_propagate(False)
        health_header = ctk.CTkFrame(self.dashboard_health, fg_color="transparent")
        health_header.pack(fill="x", padx=(16, 12), pady=(12, 2))
        self.health_status_label = ctk.CTkLabel(health_header, text="●  Kontrol ediliyor", text_color=SUCCESS, font=display_font(16), anchor="w")
        self.health_status_label.pack(side="left")
        # Yalnız onaylanacak kayıt varken görünür (_show_alerts).
        self.clear_alerts_button = self._action_button(health_header, "Uyarıları onayla", self._clear_critical_alerts, width=122)
        self.clear_alerts_button.configure(height=28)
        self.alert_text = ctk.CTkTextbox(self.dashboard_health, height=60, wrap="word", state="disabled", fg_color="transparent", text_color=INK_SUBTLE, border_width=0, corner_radius=0, font=ui_font(12))
        self.alert_text.pack(fill="both", expand=True, padx=(10, 6), pady=(0, 8))

        self.dashboard_flow = card(grid)
        flow_header = ctk.CTkFrame(self.dashboard_flow, fg_color="transparent")
        flow_header.pack(fill="x", padx=16, pady=(9, 0))
        section_title(flow_header, "Bugünün akışı").pack(side="left")
        self.flow_source_label = ctk.CTkLabel(flow_header, text="", height=22, text_color=MUTED, font=ui_font(12), anchor="w")
        self.flow_source_label.pack(side="left", padx=(12, 0))
        self.flow_hint_label = ctk.CTkLabel(flow_header, text="", height=22, text_color=INK_SUBTLE, font=ui_font(12, "bold"), anchor="e")
        self.flow_hint_label.pack(side="right")
        self.day_ribbon = DayRibbon(self.dashboard_flow, lambda hint: self.flow_hint_label.configure(text=hint))
        self.day_ribbon.pack(fill="x", padx=6, pady=(2, 6))

        self.dashboard_left = ctk.CTkFrame(grid, fg_color="transparent")
        section_title(self.dashboard_left, "Hızlı eylemler").pack(fill="x", pady=(0, 4))
        self.dashboard_actions = ctk.CTkFrame(self.dashboard_left, fg_color="transparent")
        self.dashboard_actions.pack(fill="x")
        actions = self.dashboard_actions
        self.manual_student_button = self._action_button(actions, "Öğrenci zilini çal", lambda: self._manual_play("ogrenci"), primary=True, icon_name="zil")
        self.manual_lesson_button = self._action_button(actions, "Öğretmen zilini çal", lambda: self._manual_play("ogretmen"), primary=True, icon_name="zil")
        self.manual_break_button = self._action_button(actions, "Teneffüs zilini çal", lambda: self._manual_play("teneffus"), primary=True, icon_name="zil")
        self.run_button = self._action_button(actions, "Zilleri duraklat", self._toggle_scheduler, icon_name="duraklat")
        self.defer_button = self._action_button(actions, "Sonraki zili 5 dk ertele", self._defer_next, icon_name="ertele")
        self.mute_button = self._action_button(actions, "Bugün zil çalma", self._toggle_mute_today, icon_name="sessiz")
        self.dashboard_action_buttons = (
            self.manual_student_button,
            self.manual_lesson_button,
            self.manual_break_button,
            self.run_button,
            self.defer_button,
            self.mute_button,
        )
        for button in self.dashboard_action_buttons:
            button.configure(height=42)
        self._build_dashboard_operations()

        self.dashboard_today = card(grid)
        today_header = ctk.CTkFrame(self.dashboard_today, fg_color="transparent")
        today_header.pack(fill="x", padx=16, pady=(9, 0))
        section_title(today_header, "Bugünün zilleri").pack(side="left")
        self.today_count_label = ctk.CTkLabel(today_header, text="", height=22, text_color=MUTED, font=ui_font(12))
        self.today_count_label.pack(side="right")
        self.today_table = self._add_table(
            self.dashboard_today,
            (("time", "Saat", 56, False), ("label", "Zil", 170, True), ("status", "Durum", 86, False)),
            style="Compact.Treeview",
            height=6,
            border=False,
        )
        self.today_table.pack(fill="both", expand=True, padx=(12, 6), pady=(0, 10))
        self.today_tree = self.today_table.tree
        self.today_tree.bind("<Configure>", self._show_next_bell, add="+")
        self._today_key: object = None
        self._ribbon_key: object = None

        self.dashboard.bind("<Configure>", self._schedule_dashboard_layout, add="+")
        self.dashboard._parent_canvas.bind(
            "<Configure>", lambda _event: self.root.after_idle(self._update_dashboard_scrollbar), add="+"
        )
        self.root.after_idle(lambda: self._layout_dashboard(self.dashboard.winfo_width()))

    def _build_dashboard_operations(self) -> None:
        self.dashboard_operations = ctk.CTkFrame(self.dashboard_left, fg_color="transparent")
        self.dashboard_operations.pack(fill="x", pady=(12, 0))
        self.dashboard_ceremony = card(self.dashboard_operations)
        ceremony_buttons = self._operation_row(
            self.dashboard_ceremony,
            "Tören provası",
            "Yayından önce onay istenir",
            (
                ("Saygı + marş", lambda: self._confirm_ceremony_sound("saygi_1dk_istiklal", "Saygı duruşu ve İstiklâl Marşı")),
                ("MEB sözlü", lambda: self._confirm_ceremony_sound("istiklal_sozlu", "MEB sözlü İstiklâl Marşı")),
                ("MEB bando", lambda: self._confirm_ceremony_sound("istiklal_sozsuz", "MEB bando İstiklâl Marşı")),
                ("CB sözlü", lambda: self._confirm_ceremony_sound("istiklal_cb_orijinal", "Cumhurbaşkanlığı sözlü İstiklâl Marşı")),
                ("10 Kasım", self._confirm_november_sequence),
            ),
        )
        self.dashboard_drills = card(self.dashboard_operations)
        self.dashboard_drill_buttons = self._operation_row(
            self.dashboard_drills,
            "Tatbikat ve ikaz",
            "Alarm yalnız onayla çalar",
            (
                ("Sarı ikaz", lambda: self._play_drill("afad_sari_ikaz")),
                ("Kırmızı alarm", lambda: self._play_drill("afad_kirmizi_alarm")),
                ("KBRN", lambda: self._play_drill("afad_kbrn_alarm")),
            ),
            destructive=True,
        )
        self.dashboard_ceremony.pack(fill="x")
        self.dashboard_drills.pack(fill="x", pady=(8, 0))
        self.dashboard_operational_buttons = [*ceremony_buttons, *self.dashboard_drill_buttons]

    def _operation_row(
        self,
        parent: ctk.CTkFrame,
        title: str,
        note: str,
        entries: tuple[tuple[str, Callable[[], None]], ...],
        *,
        destructive: bool = False,
    ) -> list[ctk.CTkButton]:
        """Başlık ve kısa açıklama solda, eşit genişlikte düğmeler sağda."""
        label = ctk.CTkFrame(parent, fg_color="transparent", width=168, height=40)
        label.pack(side="left", padx=(16, 6), pady=8)
        label.pack_propagate(False)
        ctk.CTkLabel(label, text=title, height=20, text_color=INK, font=ui_font(13, "bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(label, text=note, height=18, text_color=MUTED, font=ui_font(11), anchor="w").pack(fill="x")
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=8)
        buttons: list[ctk.CTkButton] = []
        for column, (text, command) in enumerate(entries):
            row.columnconfigure(column, weight=1)
            button = self._action_button(row, text, command, width=60, destructive=destructive)
            button.configure(height=36)
            button.grid(row=0, column=column, sticky="ew", padx=3)
            buttons.append(button)
        # Çok düğmeli satır dar pencerede iki katlı olur; düğme yazıları kesilmez.
        needed = 190 + 96 * len(entries)
        stacked = False

        def arrange(event: tk.Event) -> None:
            nonlocal stacked
            narrow = event.width / scaling_of(self.root) < needed
            if narrow == stacked:
                return
            stacked = narrow
            row.pack_forget()
            if narrow:
                label.pack_configure(side="top", anchor="w", pady=(8, 0))
                row.pack(side="top", fill="x", padx=10, pady=(4, 10))
            else:
                label.pack_configure(side="left", anchor="center", pady=8)
                row.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=8)

        parent.bind("<Configure>", arrange)
        return buttons

    def _add_table(self, parent: tk.Misc, columns: tuple[tuple[str, str, int, bool], ...], **options: object) -> DataTable:
        table = DataTable(parent, columns, **options)  # type: ignore[arg-type]
        self._tables = [*getattr(self, "_tables", ()), table]
        return table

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
        # Tk genişliği fiziksel pikseldir; eşikler CTk birimindedir. Ölçek
        # hesaba katılmazsa %125–150 Windows ölçeğinde dar ekran "geniş" sayılır.
        logical = int(width / scaling_of(self.root))
        wide, action_columns = self._dashboard_layout_spec(logical)
        grid = self.dashboard_overview
        parts = (self.dashboard_hero, self.dashboard_health, self.dashboard_flow, self.dashboard_left, self.dashboard_today)
        for part in parts:
            part.grid_forget()
        grid.columnconfigure(0, weight=2, uniform="pano" if wide else "")
        grid.columnconfigure(1, weight=1 if wide else 0, uniform="pano" if wide else "")
        if wide:
            self.dashboard_hero.grid(row=0, column=0, sticky="nsew")
            self.dashboard_health.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
            self.dashboard_flow.grid(row=1, column=0, columnspan=2, sticky="ew", pady=12)
            self.dashboard_left.grid(row=2, column=0, sticky="nsew")
            self.dashboard_today.grid(row=2, column=1, sticky="nsew", padx=(12, 0))
        else:
            # Tek sütunda zil düğmeleri, kaydırmadan ulaşılacak kadar yukarıdadır.
            for row, part in enumerate((self.dashboard_hero, self.dashboard_health, self.dashboard_left, self.dashboard_flow, self.dashboard_today)):
                part.grid(row=row, column=0, sticky="ew", pady=(0, 12))
        self.dashboard_health.configure(height=148 if wide else 104)
        hero_text = max(110, int(logical * (0.655 if wide else 1.0) * 4 / 13) - 32)
        for label in (self.next_detail, self.period_detail, self.period_label):
            label.configure(wraplength=hero_text)

        for column in range(3):
            used = column < action_columns
            self.dashboard_actions.columnconfigure(column, weight=1 if used else 0, uniform="eylem" if used else "")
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
        self.root.after_idle(self._update_dashboard_scrollbar)

    def _update_dashboard_scrollbar(self) -> None:
        """Show dashboard scrolling only when the content genuinely overflows."""
        self._fit_today_table()
        self._hide_idle_scrollbar(self.dashboard)

    def _fit_today_table(self) -> None:
        """Yüksek ekranda bugünün zil listesi boş kalan alana doğru uzar."""
        if not self.root.winfo_exists():
            return
        scale = scaling_of(self.root)
        # 560: hiçbir kart uzamadan geniş yerleşimin yüksekliği (CTk birimi).
        spare = self.dashboard._parent_canvas.winfo_height() / scale - 560
        rows = 6 + max(0, min(14, int(spare // 30)))
        if int(self.today_tree.cget("height")) != rows:
            self.today_tree.configure(height=rows)

    def _hide_idle_scrollbar(self, page: ctk.CTkScrollableFrame) -> None:
        if not self.root.winfo_exists():
            return
        canvas = page._parent_canvas
        scrollbar = page._scrollbar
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
    def _action_button(
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        primary: bool = False,
        danger: bool = False,
        width: int = 110,
        destructive: bool = False,
        icon_name: str | None = None,
    ) -> ctk.CTkButton:
        # destructive: çerçeveli kırmızı düğme; yanlışlıkla basılmaması gereken
        # (sil, sıfırla, tatbikat) eylemler. Dolu kırmızı, o anda gerçekten süren
        # bir duruma (çalan ses, duraklatılmış zil) ayrılmıştır.
        if destructive:
            fill, hover, ink, border = SURFACE, CRITICAL_BG, CRITICAL, CRITICAL
        elif danger:
            fill, hover, ink, border = DANGER, DANGER_HOVER, "#FFFFFF", None
        elif primary:
            fill, hover, ink, border = ACCENT, ACCENT_HOVER, ACCENT_INK, None
        else:
            fill, hover, ink, border = SURFACE, HOVER, INK_SUBTLE, BORDER
        button = ctk.CTkButton(
            parent, text=text, command=command, width=width, height=38, corner_radius=9,
            image=icon(icon_name, ink, 17) if icon_name else None,
            fg_color=fill, hover_color=hover, text_color=ink, text_color_disabled=DISABLED_INK,
            border_width=1 if border else 0, border_color=border or BORDER,
            font=ui_font(13, "bold"),
        )
        # Yetki ya da seçim değişince özgün görünüme dönülür (_set_button_enabled).
        button.okul_zili_look = (fill, border or BORDER, icon_name, ink)  # type: ignore[attr-defined]
        return button

    @staticmethod
    def _set_button_enabled(button: ctk.CTkButton, enabled: bool) -> None:
        """Devre dışı düğmenin zemini, çerçevesi ve simgesi de sönükleşir; etkin sanılmaz."""
        look = getattr(button, "okul_zili_look", None)
        options: dict[str, object] = {"state": "normal" if enabled else "disabled"}
        if look is not None:
            fill, border, icon_name, ink = look
            options.update(fg_color=fill if enabled else SURFACE_ALT, border_color=border if enabled else BORDER)
            if icon_name:
                options["image"] = icon(icon_name, ink if enabled else DISABLED_INK, 17)
        button.configure(**options)

    def _build_schedule(self) -> None:
        # Gün seçimi: haftanın yedi günü tek tıkla, açılır liste yok.
        self.day_var = tk.StringVar(value=WEEKDAYS[date.today().weekday()])
        self._loaded_day = self.day_var.get()
        self.day_selector = self._segmented(self.schedule_page, list(WEEKDAYS), self.day_var, lambda _value: self._on_day_changed())
        self.day_selector.configure(height=38, font=ui_font(13, "bold"))
        self.day_selector.pack(fill="x", pady=(0, 12))

        workspace = ctk.CTkFrame(self.schedule_page, fg_color="transparent")
        workspace.pack(fill="both", expand=True)
        self.schedule_workspace = workspace
        form = card(workspace)
        self.schedule_form = form
        section_title(form, "Ders akışı", 16).pack(fill="x", padx=18, pady=(12, 4))
        self.education_mode_var = tk.StringVar(value=MODE_FULL_DAY)
        self.session_var = tk.StringVar(value=SESSION_NAME_FULL_DAY)
        # Formda düzenlenen oturumlar, kaydedilene kadar burada tutulur; böylece
        # sabah oturumunda yapılan değişiklik öğleden sonra oturumuna geçildiğinde
        # kaybolmaz ve öğleden sonra başlangıcı güncel sabah bitişine göre önerilir.
        self._draft_sessions: list[SessionSchedule] = []
        self._loaded_sessions: tuple[SessionSchedule, ...] = ()
        self._editing_session_name: str | None = None
        self._schedule_preview_after_id: str | None = None
        self._schedule_wide: bool | None = None
        mode_row = ctk.CTkFrame(form, fg_color="transparent")
        mode_row.pack(fill="x", padx=18, pady=(0, 6))
        mode_row.columnconfigure(0, weight=1)
        ctk.CTkLabel(mode_row, text="Eğitim modeli", height=20, text_color=MUTED, font=ui_font(12, "bold"), anchor="w").grid(row=0, column=0, sticky="ew")
        self.education_mode_box = self._segmented(mode_row, list(EDUCATION_MODES), self.education_mode_var, self._on_education_mode_changed)
        self.education_mode_box.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.session_label = ctk.CTkLabel(mode_row, text="Düzenlenen oturum", height=20, text_color=MUTED, font=ui_font(12, "bold"), anchor="w")
        self.session_label.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.session_box = self._segmented(mode_row, list(DUAL_SESSION_NAMES), self.session_var, self._on_session_changed)
        self.session_box.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self.day_form_vars = {
            "first_lesson": tk.StringVar(), "lesson_count": tk.StringVar(), "lesson_minutes": tk.StringVar(),
            "break_minutes": tk.StringVar(), "lunch_after": tk.StringVar(), "lunch_minutes": tk.StringVar(),
            "student_bell_minutes": tk.StringVar(), "block_sizes": tk.StringVar(),
        }
        fields_grid = ctk.CTkFrame(form, fg_color="transparent")
        fields_grid.pack(fill="x", padx=13, pady=(2, 0))
        fields_grid.columnconfigure((0, 1), weight=1, uniform="alan")
        for index, (key, label) in enumerate((
            ("first_lesson", "İlk ders (SS:DD)"), ("lesson_count", "Ders sayısı"),
            ("lesson_minutes", "Ders süresi (dk)"), ("break_minutes", "Teneffüs (dk)"),
            ("lunch_after", "Uzun ara kaçıncı dersten sonra?"), ("lunch_minutes", "Uzun ara (dk)"),
            ("block_sizes", "Blok düzeni"),
        )):
            field = ctk.CTkFrame(fields_grid, fg_color="transparent")
            field.grid(row=index // 2, column=index % 2, sticky="ew", padx=5, pady=3)
            ctk.CTkLabel(field, text=label, height=20, text_color=MUTED, font=ui_font(12, "bold"), anchor="w").pack(fill="x")
            ctk.CTkEntry(field, textvariable=self.day_form_vars[key], height=36, corner_radius=8, border_width=1, fg_color=INPUT, border_color=BORDER, text_color=INK, font=ui_font(13)).pack(fill="x")
        ctk.CTkLabel(fields_grid, text="Uzun ara yoksa 0 yazın.\nBlok örneği: 2+2+1+1; blok\nyoksa boş bırakın.", height=54, text_color=MUTED, justify="left", anchor="sw", font=ui_font(12)).grid(row=3, column=1, sticky="sew", padx=5, pady=3)
        self.student_bell_var = tk.BooleanVar(value=True)
        bell_row = ctk.CTkFrame(form, fg_color=SURFACE_ALT, corner_radius=10)
        bell_row.pack(fill="x", padx=18, pady=(8, 0))
        self._switch(bell_row, "Öğrenci / öğretmen zili", self.student_bell_var, self._toggle_student_offset).pack(side="left", padx=12, pady=8)
        self.student_offset_label = ctk.CTkLabel(bell_row, text="dk önce", text_color=MUTED, font=ui_font(12))
        self.student_offset_label.pack(side="right", padx=(6, 12))
        self.student_offset_entry = ctk.CTkEntry(bell_row, textvariable=self.day_form_vars["student_bell_minutes"], width=52, height=32, corner_radius=8, border_width=1, justify="center", fg_color=INPUT, border_color=BORDER, text_color=INK, font=ui_font(13))
        self.student_offset_entry.pack(side="right", pady=6)
        self.block_transition_bell_var = tk.BooleanVar(value=True)
        block_bell_row = ctk.CTkFrame(form, fg_color=SURFACE_ALT, corner_radius=10)
        block_bell_row.pack(fill="x", padx=18, pady=(8, 0))
        self._switch(block_bell_row, "Blok içi sınıf değişim zili", self.block_transition_bell_var).pack(side="left", padx=12, pady=8)
        ctk.CTkLabel(block_bell_row, text="5 sn kısa zil", text_color=MUTED, font=ui_font(12)).pack(side="right", padx=12)
        self.schedule_state_label = ctk.CTkLabel(form, text="", text_color=MUTED, font=ui_font(12), anchor="w", justify="left", wraplength=380)
        save_row = ctk.CTkFrame(form, fg_color="transparent")
        save_row.pack(fill="x", padx=18, pady=(12, 14))
        self.schedule_save_row = save_row
        self.calculate_button = self._action_button(save_row, "Oturumu hesapla ve kaydet", self._regenerate_schedule, primary=True, width=210)
        self.calculate_button.pack(side="right")
        # Yalnız kaydedilmemiş değişiklik varken görünür (_refresh_schedule).
        self.schedule_revert_button = self._action_button(save_row, "Vazgeç", self._revert_schedule_form, width=86)

        table_card = card(workspace)
        self.schedule_table_card = table_card
        table_header = ctk.CTkFrame(table_card, fg_color="transparent")
        table_header.pack(fill="x", padx=18, pady=(14, 0))
        self.schedule_title_label = section_title(table_header, "", 16)
        self.schedule_title_label.pack(side="left")
        self.schedule_preview_badge = ctk.CTkLabel(table_header, text="Önizleme · kaydedilmedi", height=24, corner_radius=8, padx=8, fg_color=WARNING_BG, text_color=WARNING_TEXT, font=ui_font(12, "bold"))
        self.schedule_summary_label = ctk.CTkLabel(table_card, text="", height=20, text_color=MUTED, font=ui_font(12), anchor="w")
        self.schedule_summary_label.pack(fill="x", padx=18)
        # Sayfanın kendisi kayar; tablo bütün satırları gösterir, ikinci bir
        # kaydırma alanı oluşturmaz.
        self.schedule_table = self._add_table(
            table_card,
            (("lesson", "Ders", 132, True), ("student", "Öğrenci", 74, True), ("teacher", "Öğretmen", 82, True), ("transition", "Kısa zil", 82, True), ("end", "Bitiş", 66, True), ("break", "Sonraki ara", 118, True)),
            style="Schedule.Treeview",
            scroll=False,
            border=False,
            centered=("student", "teacher", "transition", "end"),
        )
        self.schedule_table.pack(fill="x", padx=14, pady=(2, 0))
        self.schedule_tree = self.schedule_table.tree
        self.schedule_tree.bind("<Double-1>", lambda event: self._edit_lesson_events())
        ctk.CTkLabel(table_card, text="Bir derse çift tıklayarak yalnız o dersin saatlerini elle düzeltebilirsiniz.", text_color=MUTED, font=ui_font(12), anchor="w").pack(fill="x", padx=18, pady=(6, 8))
        toolbar = ctk.CTkFrame(table_card, fg_color="transparent")
        toolbar.pack(fill="x", padx=18, pady=(0, 16))
        self.copy_schedule_button = self._action_button(toolbar, "Günlere uygula", self._copy_schedule, width=124)
        self.copy_schedule_button.pack(side="left")
        self.advanced_add_button = self._action_button(toolbar, "Ek olaylar", self._add_event, width=104)
        self.advanced_add_button.pack(side="left", padx=8)
        # Varsayılan ya da elde kalmış zil saatlerini tümüyle silip yeniden
        # kurmanın tek yeri; ikili eğitime geçen okulların ihtiyacı.
        self.reset_schedule_button = self._action_button(toolbar, "Sıfırla ve yeniden oluştur", self._reset_schedule, width=200, destructive=True)
        self.reset_schedule_button.pack(side="right")
        self.schedule_admin_buttons = [self.copy_schedule_button, self.advanced_add_button, self.reset_schedule_button, self.calculate_button]
        for variable in (*self.day_form_vars.values(), self.student_bell_var, self.block_transition_bell_var):
            variable.trace_add("write", lambda *_args: self._schedule_form_changed())
        self.schedule_page.bind("<Configure>", lambda event: self._layout_schedule(event.width), add="+")
        self._layout_schedule(self.schedule_page.winfo_width())
        self._load_day_form()

    def _layout_schedule(self, width: int) -> None:
        """Geniş pencerede form ile sonuç yan yana, dar pencerede alt altadır."""
        wide = width / scaling_of(self.root) >= 900
        self.root.after_idle(lambda: self._hide_idle_scrollbar(self.schedule_page))
        if wide == self._schedule_wide:
            return
        self._schedule_wide = wide
        self.schedule_form.grid_forget()
        self.schedule_table_card.grid_forget()
        self.schedule_workspace.columnconfigure(0, weight=2 if wide else 1, uniform="program" if wide else "")
        self.schedule_workspace.columnconfigure(1, weight=3 if wide else 0, uniform="program" if wide else "")
        self.schedule_form.grid(row=0, column=0, sticky="new")
        if wide:
            self.schedule_table_card.grid(row=0, column=1, sticky="new", padx=(12, 0))
        else:
            self.schedule_table_card.grid(row=1, column=0, sticky="ew", pady=(12, 0))

    @staticmethod
    def _segmented(parent: tk.Misc, values: list[str], variable: tk.StringVar, command: Callable[[str], None]) -> ctk.CTkSegmentedButton:
        control = ctk.CTkSegmentedButton(
            parent, values=values, variable=variable, command=command, height=36, corner_radius=9, border_width=3,
            fg_color=SURFACE_ALT, selected_color=ACCENT_STRONG, selected_hover_color=ACCENT_STRONG_HOVER,
            unselected_color=SURFACE_ALT, unselected_hover_color=HOVER, text_color=INK_SUBTLE, font=ui_font(12, "bold"),
        )
        # CTk tek yazı rengi tanır; koyu zeminli seçili bölümde yazı okunmuyordu.
        def tint(*_args: object) -> None:
            for value, button in control._buttons_dict.items():
                button.configure(text_color="#FFFFFF" if value == variable.get() else INK_SUBTLE)
        variable.trace_add("write", tint)
        tint()
        return control

    @staticmethod
    def _switch(parent: tk.Misc, text: str, variable: tk.BooleanVar, command: Callable[[], None] | None = None) -> ctk.CTkSwitch:
        return ctk.CTkSwitch(parent, text=text, variable=variable, command=command, progress_color=ACCENT_STRONG, fg_color=("#B7C6CF", "#3A5666"), button_color=("#334A58", "#EDF6F9"), button_hover_color=("#0F2733", "#FFFFFF"), text_color=INK_SUBTLE, font=ui_font(13, "bold"))

    def _build_calendar(self) -> None:
        body = ctk.CTkFrame(self.calendar_page, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        year_card = card(body)
        year_card.grid(row=0, column=0, sticky="nsew")
        legend(year_card, DAY_KINDS.items()).pack(anchor="w", padx=18, pady=(14, 6))
        self.day_info_label = ctk.CTkLabel(year_card, text="Bir güne tıklayın: o gün ne çalacağını burada görürsünüz.", height=34, corner_radius=8, padx=12, fg_color=SURFACE_ALT, text_color=INK_SUBTLE, font=ui_font(13, "bold"), anchor="w", justify="left")
        self.day_info_label.pack(side="bottom", fill="x", padx=14, pady=(4, 14))
        self.year_calendar = YearCalendar(year_card, self._show_day_info)
        self.year_calendar.pack(fill="both", expand=True, padx=14, pady=(0, 4))
        self._calendar_stale = True
        side = card(body, width=292)
        side.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        side.pack_propagate(False)
        self.calendar_title_label = ctk.CTkLabel(side, text="", text_color=INK, font=display_font(18), anchor="w", justify="left", wraplength=250)
        self.calendar_title_label.pack(fill="x", padx=18, pady=(16, 4))
        self.calendar_edit_button = self._action_button(side, "Takvimi düzenle", self._edit_academic_calendar, width=140)
        self.calendar_edit_button.pack(side="bottom", fill="x", padx=18, pady=(8, 16))
        # Takvim yokken ya da ders yılı bitmişken görünür (_refresh_calendar).
        self.calendar_template_button = self._action_button(side, "MEB takvim şablonunu yükle", self._load_calendar_template, primary=True, width=230)
        self.calendar_detail_label = ctk.CTkTextbox(side, wrap="word", state="disabled", fg_color="transparent", text_color=INK_SUBTLE, border_width=0, corner_radius=0, font=ui_font(13))
        self.calendar_detail_label.pack(fill="both", expand=True, padx=(12, 6))

        def arrange(event: tk.Event) -> None:
            # Dar pencerede yer takvimindir: yan bilgi kartı daralır.
            side.configure(width=292 if event.width / scaling_of(self.root) >= 880 else 200)

        body.bind("<Configure>", arrange)
        year_card.bind("<Configure>", lambda event: self.day_info_label.configure(wraplength=max(200, round(event.width / scaling_of(self.root)) - 60)))
        self._refresh_calendar()

    def _show_day_info(self, info: DayInfo) -> None:
        day = info.day
        self.day_info_label.configure(text=f"{day.day} {MONTHS[day.month - 1]} {day.year} {WEEKDAYS[day.weekday()]}  —  {info.title}")

    def _render_year_calendar(self) -> None:
        """Yıl takvimini yalnız sayfa açıkken ve ayar değiştiğinde hesaplar."""
        today = date.today()
        if self._active_page != "takvim" or not (self._calendar_stale or self._calendar_day != today):
            return
        self._calendar_stale = False
        self._calendar_day = today
        calendar = self.config.academic_calendar
        if calendar is not None:
            start, end = calendar.teaching_start, calendar.teaching_end
        else:
            year = today.year if today.month >= 7 else today.year - 1
            start, end = date(year, 9, 1), date(year + 1, 6, 30)
        months = academic_months(start, end)
        first = date(*months[0], 1)
        last_year, last_month = months[-1]
        after = date(last_year + last_month // 12, last_month % 12 + 1, 1)
        days = {
            day: describe_day(self.config, self.engine, day)
            for day in (first + timedelta(days=offset) for offset in range((after - first).days))
        }
        self.year_calendar.show(months, days, today)

    def _build_preflight(self) -> None:
        toolbar = ctk.CTkFrame(self.preflight_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.preflight_summary_label = ctk.CTkLabel(toolbar, text="", text_color=INK, font=display_font(16), anchor="w")
        self.preflight_summary_label.pack(side="left")
        ctk.CTkLabel(toolbar, text="Beş dakikada bir kendiliğinden yenilenir", text_color=MUTED, font=ui_font(12)).pack(side="left", padx=(14, 0))
        self._action_button(toolbar, "Yeniden denetle", self._refresh_preflight, primary=True, width=150, icon_name="yenile").pack(side="right")
        # Yalnız otomatik başlatma eksik/bozukken görünür (_render_preflight).
        self.autostart_repair_button = self._action_button(toolbar, "Otomatik başlatmayı onar", self._repair_autostart, width=196)
        self._autostart_status: autostart.AutostartStatus | None = None
        self._autostart_repair_running = False
        self.preflight_table = self._add_table(
            self.preflight_page,
            (("status", "Durum", 100, False), ("title", "Kontrol", 230, False), ("detail", "Açıklama", 540, True)),
        )
        self.preflight_table.pack(fill="both", expand=True)
        self.preflight_tree = self.preflight_table.tree
        # Uzun açıklama tabloda kesilir; seçilen satırın tam metni burada okunur.
        self.preflight_detail_label = self._detail_label(self.preflight_page)
        self.preflight_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_row_detail(self.preflight_tree, self.preflight_detail_label))

    def _detail_label(self, parent: tk.Misc) -> ctk.CTkLabel:
        label = ctk.CTkLabel(parent, text="Tam metni okumak için bir satır seçin.", corner_radius=10, padx=14, pady=8, fg_color=SURFACE_ALT, text_color=INK_SUBTLE, font=ui_font(13), anchor="w", justify="left")
        label.pack(fill="x", pady=(10, 0))
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(200, int(event.width / scaling_of(self.root)) - 40)))
        return label

    @staticmethod
    def _show_row_detail(tree: ttk.Treeview, label: ctk.CTkLabel) -> None:
        selected = tree.selection()
        if selected:
            label.configure(text=" · ".join(str(value) for value in tree.item(selected[0], "values")))

    def _build_rules(self) -> None:
        toolbar = ctk.CTkFrame(self.rules_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.rule_admin_buttons = [
            self._action_button(toolbar, "İstisna ekle", self._add_rule, primary=True, width=130, icon_name="arti"),
            self._action_button(toolbar, "Tören planla", self._add_ceremony, primary=True, width=134, icon_name="bayrak"),
            self._action_button(toolbar, "Sınav planla", self._add_exam, primary=True, width=134, icon_name="saat"),
        ]
        for index, button in enumerate(self.rule_admin_buttons):
            button.pack(side="left", padx=(0 if index == 0 else 8, 0))
        # Seçime bağlı düğmeler: bir satır seçilmeden etkinleşmez (_update_rule_buttons).
        self.rule_delete_button = self._action_button(toolbar, "Sil", self._delete_rule, width=76, destructive=True)
        self.rule_delete_button.pack(side="right", padx=(8, 0))
        self.rule_edit_button = self._action_button(toolbar, "Düzenle", self._edit_rule, width=96)
        self.rule_edit_button.pack(side="right")
        self.rules_table = self._add_table(
            self.rules_page,
            (("name", "Ad", 260, True), ("type", "Tür", 150, True), ("start", "Başlangıç", 110, False), ("end", "Bitiş", 110, False), ("target", "Uygulanacak gün", 140, True), ("when", "Zaman", 120, False)),
        )
        self.rules_table.pack(fill="both", expand=True)
        self.rules_tree = self.rules_table.tree
        self.rules_tree.bind("<Double-1>", lambda event: self._edit_rule() if self.rules_tree.identify_row(event.y) else None)
        self.rules_tree.bind("<<TreeviewSelect>>", lambda event: self._update_rule_buttons())
        ctk.CTkLabel(self.rules_page, text="İlk ve son gün kapsama dâhildir. Resmî tatiller ve ara tatiller Akademik takvim sayfasından gelir.", text_color=MUTED, font=ui_font(12), anchor="w").pack(fill="x", pady=(8, 0))

    def _build_sounds(self) -> None:
        toolbar = ctk.CTkFrame(self.sounds_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        self.play_sound_button = self._action_button(toolbar, "Seçili sesi dene", self._play_selected_sound, primary=True, width=154, icon_name="oynat")
        self.play_sound_button.pack(side="left")
        self.sound_admin_buttons = [
            self._action_button(toolbar, "Dosya seç", self._assign_selected_sound),
            self._action_button(toolbar, "Varsayılana döndür", self._download_selected_sound, width=160),
            self._action_button(toolbar, "Kaynağı aç", self._open_selected_source),
        ]
        for button in self.sound_admin_buttons:
            button.pack(side="left", padx=(8, 0))
        self.sound_selection_label = ctk.CTkLabel(toolbar, text="", text_color=MUTED, font=ui_font(12), anchor="e")
        self.sound_selection_label.pack(side="right", fill="x", expand=True, padx=(12, 0))

        # Alt kartlar önce yerleşir: pencere alçaldığında tablo kısalır, düğmeler kaybolmaz.
        scenarios = ctk.CTkFrame(self.sounds_page, fg_color="transparent")
        scenarios.pack(side="bottom", fill="x", pady=(12, 0))
        ceremony = card(scenarios)
        self.sound_ceremony_buttons = self._operation_row(
            ceremony,
            "Tören provası",
            "Yayından önce onay istenir",
            (
                ("Sözlü marş", lambda: self._confirm_ceremony_sound("istiklal_sozlu", "Sözlü İstiklâl Marşı")),
                ("Bando", lambda: self._confirm_ceremony_sound("istiklal_sozsuz", "Bando İstiklâl Marşı")),
                ("10 Kasım", self._confirm_november_sequence),
            ),
        )
        drills = card(scenarios)

        def arrange(event: tk.Event) -> None:
            # Dar pencerede kartlar alt alta gelir; düğme yazıları kesilmez.
            side_by_side = event.width / scaling_of(self.root) >= 880
            if side_by_side == getattr(self, "_scenarios_wide", None):
                return
            self._scenarios_wide = side_by_side
            if side_by_side:
                self.sound_selection_label.pack(side="right", fill="x", expand=True, padx=(12, 0))
            else:
                self.sound_selection_label.pack_forget()
            # Müzik düzeyi dar pencerede kendi satırına iner.
            if side_by_side:
                self._recess_volume_box.pack(side="left", pady=0, after=self.recess_music_menu)
            else:
                self._recess_volume_box.pack(side="bottom", anchor="w", padx=4, pady=(0, 10), before=self.recess_music_switch)
            scenarios.columnconfigure(0, weight=1)
            scenarios.columnconfigure(1, weight=1 if side_by_side else 0)
            ceremony.grid(row=0, column=0, sticky="ew")
            drills.grid(row=0 if side_by_side else 1, column=1 if side_by_side else 0, sticky="ew", padx=(12 if side_by_side else 0, 0), pady=(0 if side_by_side else 8, 0))

        ceremony.grid(row=0, column=0, sticky="ew")
        self.drill_buttons = self._operation_row(
            drills,
            "Tatbikat",
            "Alarm yalnız onayla çalar",
            (
                ("Deprem", lambda: self._play_drill("tatbikat_deprem")),
                ("Tahliye", lambda: self._play_drill("tatbikat_tahliye")),
                ("Yangın", lambda: self._play_drill("tatbikat_yangin")),
            ),
            destructive=True,
        )

        music_card = card(self.sounds_page)
        music_card.pack(side="bottom", fill="x", pady=(12, 0))
        self.recess_music_enabled_var = tk.BooleanVar(value=self.config.recess_music_enabled)
        self.recess_music_volume_var = tk.IntVar(value=self.config.recess_music_volume)
        self.recess_music_labels = {
            "Bach — Do Majör Prelüd": "muzik_bach_prelud",
            "Beethoven — Neşeye Övgü": "muzik_ode_to_joy",
        }
        self.recess_music_track_var = tk.StringVar()
        self.recess_music_switch = self._switch(music_card, "Teneffüste hafif müzik", self.recess_music_enabled_var)
        self.recess_music_switch.pack(side="left", padx=(16, 10), pady=12)
        self.recess_music_menu = ctk.CTkOptionMenu(music_card, variable=self.recess_music_track_var, values=list(self.recess_music_labels), width=200, height=36, corner_radius=8, fg_color=SURFACE_ALT, button_color=SURFACE_ALT, button_hover_color=HOVER, text_color=INK_SUBTLE, dropdown_fg_color=SURFACE, dropdown_text_color=INK_SUBTLE, dropdown_hover_color=HOVER, font=ui_font(13), dropdown_font=ui_font(13))
        self.recess_music_menu.pack(side="left", padx=6, pady=10)
        self.recess_music_save_button = self._action_button(music_card, "Müzik ayarını kaydet", self._save_recess_music_settings, primary=True, width=164)
        self.recess_music_save_button.pack(side="right", padx=12, pady=10)
        volume_box = self._recess_volume_box = ctk.CTkFrame(music_card, fg_color="transparent")
        volume_box.pack(side="left")
        self.recess_music_volume_label = ctk.CTkLabel(volume_box, text="", width=62, text_color=INK_SUBTLE, font=ui_font(13, "bold"), anchor="w")
        # Üst sınır (%40) çubuğun kendisindedir; aşan değer girilemez.
        ctk.CTkSlider(volume_box, from_=0, to=40, number_of_steps=40, variable=self.recess_music_volume_var, width=110, progress_color=ACCENT_STRONG, button_color=ACCENT_STRONG, button_hover_color=ACCENT_STRONG_HOVER, fg_color=("#CBD8DF", "#2A4858")).pack(side="left", padx=(12, 8))
        self.recess_music_volume_label.pack(side="left")
        self.recess_music_volume_var.trace_add("write", lambda *_args: self.recess_music_volume_label.configure(text=f"Ses %{self.recess_music_volume_var.get()}"))
        self._load_recess_music_form()
        scenarios.bind("<Configure>", arrange)

        self.sound_table = self._add_table(
            self.sounds_page,
            (("category", "Grup", 170, True), ("label", "Ses", 300, True), ("file", "Dosya", 130, True), ("source", "Kaynak", 250, True)),
            height=4,
        )
        self.sound_table.pack(fill="both", expand=True)
        self.sound_tree = self.sound_table.tree
        self.sound_tree.bind("<Double-1>", lambda event: self._play_selected_sound() if self.sound_tree.identify_row(event.y) else None)
        self.sound_tree.bind("<<TreeviewSelect>>", lambda _event: self._update_sound_buttons())

    def _load_recess_music_form(self) -> None:
        """Müzik kartını etkin ayardan doldurur (açılışta ve yedek geri yüklenince)."""
        self.recess_music_enabled_var.set(self.config.recess_music_enabled)
        self.recess_music_volume_var.set(self.config.recess_music_volume)
        self.recess_music_track_var.set(
            next(
                (label for label, sound_id in self.recess_music_labels.items() if sound_id == self.config.recess_music_track),
                next(iter(self.recess_music_labels)),
            )
        )

    def _update_sound_buttons(self) -> None:
        """Sese bağlı düğmeler bir ses seçilince etkinleşir."""
        selected = self.sound_tree.selection()
        self._set_button_enabled(self.play_sound_button, bool(selected) and self.role != "goruntuleme")
        for button in self.sound_admin_buttons:
            self._set_button_enabled(button, bool(selected) and self.role == "yonetici")
        self.sound_selection_label.configure(text=SOUND_BY_ID[selected[0]].label if selected else "Listeden bir ses seçin")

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
            volume = int(self.recess_music_volume_var.get())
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
        self._notify_done("Müzik ayarları kaydedildi.")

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
            self._notify_done("Çevrimdışı paket varsayılanı yeniden üretildi.")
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
            self._notify_done("Paketle gelen kayıt yeniden etkinleştirildi.")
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
        self._notify_done("MEB kaynağındaki ses indirildi, doğrulandı ve seçilen yuvaya atandı.")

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
        admin = self.role == "yonetici"
        for button in (
            self.profile_button,
            self.settings_button,
            self.backup_button,
            *self.schedule_admin_buttons,
            self.calendar_edit_button,
            self.calendar_template_button,
            *self.rule_admin_buttons,
            self.autostart_repair_button,
            self.recess_music_save_button,
            # Panel şeridi (K8): kapatma ve oturum düğmeleri ayar değişikliğidir.
            self.panel_close_button,
            self.panel_sessions_button,
        ):
            self._set_button_enabled(button, admin)
        operator = self.role != "goruntuleme"
        for button in (
            self.header_stop_button,
            self.manual_student_button,
            self.manual_lesson_button,
            self.manual_break_button,
            self.run_button,
            self.defer_button,
            self.mute_button,
            self.status_resume_button,
            self.status_unmute_button,
            self.status_stop_button,
            self.clear_alerts_button,
            *self.drill_buttons,
            *self.sound_ceremony_buttons,
            *self.dashboard_operational_buttons,
        ):
            self._set_button_enabled(button, operator)
        # Duruma göre renklenen düğmeler sonraki turda yeniden biçimlenir.
        self._action_buttons_key = None
        self._stop_button_playing = None
        self._update_sound_buttons()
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
        self.role_label.configure(text=f"{ROLE_LABELS.get(role, role)} profili")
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
        toolbar = ctk.CTkFrame(self.logs_page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(0, 12))
        # textvariable verilirse CTkEntry ipucu metnini hiç göstermez; giriş
        # doğrudan dinlenir. İpucu etkinken get() "" döndürür.
        self.log_search_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Günlükte ara…",
            width=230,
            height=38,
            corner_radius=9,
            border_width=1,
            fg_color=INPUT,
            border_color=BORDER,
            text_color=INK,
            placeholder_text_color=MUTED,
            font=ui_font(13),
        )
        self.log_search_entry.pack(side="left")
        self.log_search_entry.bind("<KeyRelease>", lambda _event: self._apply_log_filter(), add="+")
        # X11'de orta tıkla yapıştırma tuş olayı üretmez; metin sınıf
        # bağlamasıyla eklendikten sonra süzmek için after_idle kullanılır.
        self.log_search_entry.bind(
            "<<PasteSelection>>", lambda _event: self.root.after_idle(self._apply_log_filter), add="+"
        )
        self.log_filter_var = tk.StringVar(value="Tümü")
        self._log_filter_codes = {"Tümü": "tumu", "Uyarılar": "uyari", "Kritik": "kritik", "Panel": "panel"}
        self._segmented(toolbar, list(self._log_filter_codes), self.log_filter_var, lambda _value: self._apply_log_filter()).pack(side="left", padx=(10, 0))
        self._action_button(toolbar, "Yenile", self._refresh_logs, width=98, icon_name="yenile").pack(side="right")
        self._action_button(toolbar, "Dışa aktar", self._export_logs, width=100).pack(side="right", padx=8)
        self._action_button(toolbar, "Pilot denetimi", self._analyze_pilot_logs, width=120).pack(side="right")
        self._log_records: list[LogRecord] = []
        self.log_table = self._add_table(
            self.logs_page,
            (("time", "Zaman", 150, False), ("level", "Düzey", 74, False), ("event", "Olay", 210, False), ("detail", "Ayrıntı", 460, True)),
        )
        self.log_table.pack(fill="both", expand=True)
        self.log_tree = self.log_table.tree
        self.log_detail_label = self._detail_label(self.logs_page)
        self.log_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_row_detail(self.log_tree, self.log_detail_label))

    def _build_about(self) -> None:
        page = self.about_page
        self._about_wrapped: list[ctk.CTkLabel] = []

        def paragraph(parent: tk.Misc, text: str, *, color: Color = INK_SUBTLE, size: int = 13, weight: str = "normal", padx: int = 22, pady: tuple[int, int] = (0, 0)) -> ctk.CTkLabel:
            label = ctk.CTkLabel(parent, text=text, text_color=color, font=ui_font(size, weight), anchor="w", justify="left", wraplength=800)
            label.pack(fill="x", padx=padx, pady=pady)
            self._about_wrapped.append(label)
            return label

        identity = card(page)
        identity.pack(fill="x", pady=(0, 12))
        self._about_brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(72, 72))
        ctk.CTkLabel(identity, text="", image=self._about_brand_image, width=72, height=72).pack(side="left", padx=(22, 16), pady=18)
        identity_text = ctk.CTkFrame(identity, fg_color="transparent")
        identity_text.pack(side="left", fill="both", expand=True, pady=20)
        ctk.CTkLabel(identity_text, text="Okul Zili", text_color=INK, font=display_font(24), anchor="w").pack(fill="x")
        ctk.CTkLabel(identity_text, text=f"Sürüm {__version__} · Çevrimdışı okul zili ve anons sistemi", text_color=MUTED, font=ui_font(13), anchor="w").pack(fill="x", pady=(2, 0))

        updates = card(page)
        updates.pack(fill="x", pady=(0, 12))
        section_title(updates, "Güncellemeler", 16).pack(fill="x", padx=22, pady=(16, 4))
        self.update_status_label = paragraph(updates, "", color=INK, size=14, weight="bold")
        update_row = ctk.CTkFrame(updates, fg_color="transparent")
        update_row.pack(fill="x", padx=22, pady=(10, 6))
        self.update_check_button = self._action_button(update_row, "Şimdi denetle", self._check_updates_now, primary=True, width=140, icon_name="yenile")
        self.update_check_button.pack(side="left")
        self._action_button(update_row, "İndirme sayfası", lambda: webbrowser.open(DOWNLOAD_PAGE), width=150, icon_name="disari").pack(side="left", padx=8)
        paragraph(
            updates,
            "Denetim yalnız okulapp.org'dan en son sürümün numarasını okur; okul, kişi ya da bilgisayar bilgisi "
            "gönderilmez ve hiçbir şey kendiliğinden indirilip kurulmaz. Haftalık otomatik denetim Yönetim → "
            "Okul ve cihaz ayarları'ndan kapatılabilir.",
            color=MUTED,
            pady=(4, 16),
        )
        self._render_update_status()

        developer = card(page)
        developer.pack(fill="x", pady=(0, 12))
        section_title(developer, "Geliştirici", 16).pack(fill="x", padx=22, pady=(16, 2))
        ctk.CTkLabel(developer, text=DEVELOPER_NAME, text_color=INK, font=ui_font(15, "bold"), anchor="w").pack(fill="x", padx=22)
        paragraph(developer, "Talep, öneri, hata bildirimi ve şikâyetlerinizi bu e-posta adresine iletebilirsiniz.", color=MUTED)
        self._action_button(developer, DEVELOPER_EMAIL, lambda: webbrowser.open(f"mailto:{DEVELOPER_EMAIL}"), width=230, icon_name="disari").pack(anchor="w", padx=22, pady=(10, 16))

        license_card = card(page)
        license_card.pack(fill="x", pady=(0, 12))
        section_title(license_card, "Ücretsiz ve ticari olmayan kullanım", 16).pack(fill="x", padx=22, pady=(16, 6))
        paragraph(license_card, f"Bu sürüm {LICENSE_NAME} ile sunulur. Eğitim kurumları, kamu kurumları, kâr amacı gütmeyen kuruluşlar ve bireyler programı ticari olmayan amaçlarla kullanabilir, değiştirebilir ve lisans koşullarına uyarak dağıtabilir.")
        warning = ctk.CTkFrame(license_card, fg_color=WARNING_BG, corner_radius=10)
        warning.pack(fill="x", padx=22, pady=14)
        paragraph(warning, "Program ücretle dağıtılamaz veya ücretli bir ürünün, teknik destek paketinin, barındırılan ya da yönetilen hizmetin parçası olarak sunulamaz. Ticari kullanım için geliştiriciden ayrıca yazılı ticari lisans alınmalıdır.", color=WARNING_TEXT, padx=16, pady=(12, 12))
        link_row = ctk.CTkFrame(license_card, fg_color="transparent")
        link_row.pack(fill="x", padx=22, pady=(0, 12))
        self._action_button(link_row, "Lisansın resmî metni", lambda: webbrowser.open(LICENSE_URL), width=184, icon_name="disari").pack(side="left")
        ctk.CTkLabel(link_row, text="Bağlayıcı koşullar aşağıdaki İngilizce metindir.", text_color=MUTED, font=ui_font(12)).pack(side="left", padx=14)
        license_text = ctk.CTkTextbox(license_card, height=290, wrap="word", fg_color=SURFACE_ALT, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, corner_radius=10, font=mono_font(12))
        license_text.pack(fill="x", padx=22, pady=(0, 20))
        license_text.insert("1.0", _read_primary_license())
        license_text.configure(state="disabled")

        third_party = card(page)
        third_party.pack(fill="x", pady=(0, 16))
        section_title(third_party, "Üçüncü taraf bileşenleri", 16).pack(fill="x", padx=22, pady=(16, 6))
        paragraph(third_party, "Pillow, CustomTkinter, miniaudio, six ve pystray kendi lisans koşullarıyla dağıtılır. İlgili lisans metinleri kurulum paketindeki Belgeler/Lisanslar klasöründe korunur. Sınav anonslarının sesi: ElevenLabs (elevenlabs.io), ticari olmayan kullanım; ayrıntı Belgeler/SES-KAYNAKLARI.md ve NOTICE.", pady=(0, 16))
        page.bind("<Configure>", lambda event: self._fit_about_text(event.width), add="+")

    def _fit_about_text(self, width: int) -> None:
        """Metinler pencere genişliğine göre kaydırılır; dar pencerede kesilmez."""
        available = max(320, int(width / scaling_of(self.root)) - 96)
        for label in self._about_wrapped:
            label.configure(wraplength=available)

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
            self.clock_label.configure(text=now.strftime("%H:%M:%S"))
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
            headline_size = 20
            header_hint = "Planlanmış zil yok"
            if paused:
                self.next_heading_label.configure(text="ZİLLER DURAKLATILDI", text_color="#FFB4AC")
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
                header_hint = "Ziller duraklatıldı"
            elif muted:
                self.next_heading_label.configure(text="BUGÜN SESSİZDE", text_color="#FFE6A3")
                self.next_label.configure(text="Zil çalmayacak")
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
                header_hint = "Bugün sessizde"
            elif next_event:
                self.next_heading_label.configure(text="Sonraki zil", text_color=HERO_MUTED)
                headline_size = 32
                self.next_label.configure(text=next_event.scheduled_at.strftime("%H:%M"))
                countdown = format_countdown((next_event.scheduled_at - now).total_seconds())
                weekday = WEEKDAYS[next_event.scheduled_at.weekday()]
                when_text = (
                    countdown
                    if next_is_today
                    else f"{weekday}, {next_event.scheduled_at.strftime('%d.%m.%Y')} ({countdown})"
                )
                self.next_detail.configure(text=f"{next_event.label}\n{when_text}")
                tray_title = f"Okul Zili — Sonraki: {next_when} {next_event.label}"
                header_hint = (
                    f"Sıradaki {next_when}"
                    if next_is_today
                    else f"Sıradaki {weekday} {next_event.scheduled_at.strftime('%H:%M')}"
                )
            else:
                self.next_heading_label.configure(text="Sonraki zil", text_color=HERO_MUTED)
                self.next_label.configure(text="Planlanmış zil yok")
                self.next_detail.configure(text="Önümüzdeki yedi gün içinde etkin olay bulunamadı.")
                tray_title = "Okul Zili — Planlanmış zil yok"
            if headline_size != self._next_headline_size:
                self._next_headline_size = headline_size
                self.next_label.configure(font=display_font(headline_size))
            self.header_next_label.configure(text=header_hint)
            self._refresh_today(now, next_event.event_id if next_is_today and next_event else None, silenced=paused or muted)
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
            if self.role != "goruntuleme" and (paused, muted) != self._action_buttons_key:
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

    def _refresh_today(self, now: datetime, next_event_id: str | None, *, silenced: bool) -> None:
        """Şu anki ders, gün şeridi ve bugünün zil listesi.

        Her saniye çağrılır; şerit dakikada bir, liste yalnız içeriği
        değişince yeniden çizilir.
        """
        source_key = (now.date(), id(self.engine))
        if source_key != self._today_source_key:
            if self._today_source_key is not None and self._today_source_key[0] != now.date():
                self._bell_outcomes.clear()
                self._calendar_stale = True
                self._render_year_calendar()
                self._refresh_rules()
            self._today_source_key = source_key
            self._today_events = self.scheduler.events_for(now.date())
            self._today_periods = day_periods(self._today_events)
            self._today_info = describe_day(self.config, self.engine, now.date())
            self._ribbon_key = None
            self.flow_source_label.configure(text=self._today_info.title)
        progress = period_progress(self._today_periods, now)
        if progress is None:
            self.period_label.configure(text="Ders yok")
            self.period_detail.configure(text=self._today_info.title)
            self.period_bar.set(0)
        else:
            self.period_label.configure(text=progress.label)
            self.period_detail.configure(text=progress.detail)
            self.period_bar.set(progress.fraction)
        ribbon_key = (now.hour, now.minute)
        if ribbon_key != self._ribbon_key:
            self._ribbon_key = ribbon_key
            marks = tuple(
                (self.scheduler.effective_time(event), event.label)
                for event in self._today_events
                if event.event_type in (EventType.ANNOUNCEMENT, EventType.CEREMONY, EventType.MANUAL)
            )
            self.day_ribbon.show(self._today_periods, marks, now, self._today_info.title)
        rows = bell_rows(
            self._today_events,
            now,
            effective_time=self.scheduler.effective_time,
            outcomes=self._bell_outcomes,
            next_event_id=next_event_id,
            silenced=silenced,
        )
        if rows == self._today_key:
            return
        self._today_key = rows
        tones = {"past": "soluk", "next": "siradaki", "problem": "uyarı"}
        self.today_table.set_rows(
            [(row.event_id, (row.time_text, row.label, row.status), tones.get(row.tone, "")) for row in rows],
            empty="Bugün için planlı zil yok.",
        )
        remaining = sum(row.tone in ("next", "future") for row in rows)
        held = sum(row.status == "Çalmayacak" for row in rows)
        if held:
            summary = f"{held} zil çalmayacak"
        elif remaining:
            summary = f"{remaining} zil kaldı"
        else:
            summary = "Bugünlük bitti" if rows else ""
        self.today_count_label.configure(text=summary)
        focus = next((index for index, row in enumerate(rows) if row.tone in ("next", "future") or row.status == "Çalmayacak"), len(rows) - 1)
        self._today_focus = (rows[min(len(rows) - 1, focus + 3)].event_id, rows[max(0, focus - 1)].event_id) if rows else ()
        self._show_next_bell()

    def _show_next_bell(self, _event: object = None) -> None:
        """Sıradaki zil, liste yenilenince ve yüksekliği değişince de görünür kalır."""
        for row_id in getattr(self, "_today_focus", ()):
            if self.today_tree.exists(row_id):
                self.today_tree.see(row_id)

    def _style_action_buttons(self, *, paused: bool, muted: bool) -> None:
        if paused:
            self.run_button.configure(
                text="Zilleri sürdür",
                image=icon("oynat", "#FFFFFF", 17),
                fg_color=DANGER,
                hover_color=DANGER_HOVER,
                text_color="#FFFFFF",
                border_width=0,
            )
        else:
            self.run_button.configure(
                text="Zilleri duraklat",
                image=icon("duraklat", INK_SUBTLE, 17),
                fg_color=SURFACE,
                hover_color=HOVER,
                text_color=INK_SUBTLE,
                border_width=1,
                border_color=BORDER,
            )
        if muted:
            self.mute_button.configure(
                text="Bugünkü sessize almayı kaldır",
                image=icon("hoparlor", WARNING_TEXT, 17),
                fg_color=WARNING_BG,
                hover_color=HOVER,
                text_color=WARNING_TEXT,
                border_width=1,
                border_color=WARNING,
            )
        else:
            self.mute_button.configure(
                text="Bugün zil çalma",
                image=icon("sessiz", INK_SUBTLE, 17),
                fg_color=SURFACE,
                hover_color=HOVER,
                text_color=INK_SUBTLE,
                border_width=1,
                border_color=BORDER,
            )

    def _style_stop_button(self, playing: bool) -> None:
        """Üst çubuktaki durdurma düğmesi yalnız ses çalarken dolu kırmızıdır."""
        if self.role == "goruntuleme":
            return
        if playing == self._stop_button_playing:
            return
        self._stop_button_playing = playing
        ink: Color = "#FFFFFF" if playing else CRITICAL
        self.header_stop_button.configure(
            fg_color=DANGER if playing else SURFACE,
            hover_color=DANGER_HOVER if playing else CRITICAL_BG,
            text_color=ink,
            image=icon("dur", ink, 17),
            border_width=0 if playing else 1,
        )

    def _schedule_form_changed(self) -> None:
        """Form değerleri değişince önizlemeyi kısa bir gecikmeyle yeniler."""
        if self._loading_day_form:
            return
        if self._schedule_preview_after_id is not None:
            self.root.after_cancel(self._schedule_preview_after_id)
        self._schedule_preview_after_id = self.root.after(250, self._run_schedule_preview)

    def _run_schedule_preview(self) -> None:
        self._schedule_preview_after_id = None
        self._refresh_schedule()

    def _current_draft(self) -> tuple[SessionSchedule, ...]:
        """Taslak oturumlar, formdaki kaydedilmemiş değerler işlenmiş olarak."""
        if self._editing_session_name is None:
            return tuple(self._draft_sessions)
        edited = self._session_from_form(self._editing_session_name)
        return tuple(edited if item.name == edited.name else item for item in self._draft_sessions)

    def _schedule_dirty(self) -> bool:
        """Formda kaydedilmemiş değişiklik var mı (geçersiz değer de değişikliktir)."""
        try:
            return self._current_draft() != self._loaded_sessions
        except ValueError:
            return True

    def _refresh_schedule(self) -> None:
        weekday = WEEKDAYS.index(self.day_var.get())
        events = tuple(self.config.weekly_schedule.get(weekday, ()))
        settings = self.config.day_schedules.get(weekday)
        preview = False
        note, tone = "", MUTED
        dirty = True
        try:
            draft = self._current_draft()
            dirty = draft != self._loaded_sessions
            if dirty:
                schedule = self._draft_day_schedule(draft)
                errors = schedule.validate()
                if errors:
                    raise ValueError("\n".join(errors))
                events, settings, preview = tuple(generate_from_day_schedule(schedule)), schedule, True
                note, tone = "Tablo yeni saatleri gösteriyor. Kaydedene kadar kayıtlı ziller çalar.", WARNING_TEXT
        except ValueError as exc:
            note, tone = f"{exc}\nTablo kayıtlı programı gösteriyor.", CRITICAL
        if not dirty and self._has_manual_times(weekday):
            note = "Bu günde elle düzeltilmiş saatler var; yeniden hesaplamak onları siler."
        self.schedule_state_label.configure(text=note, text_color=tone)
        if note and not self.schedule_state_label.winfo_manager():
            self.schedule_state_label.pack(fill="x", padx=18, pady=(10, 0), before=self.schedule_save_row)
        elif not note and self.schedule_state_label.winfo_manager():
            self.schedule_state_label.pack_forget()
        if dirty and not self.schedule_revert_button.winfo_manager():
            self.schedule_revert_button.pack(side="right", padx=(0, 8))
        elif not dirty and self.schedule_revert_button.winfo_manager():
            self.schedule_revert_button.pack_forget()
        if preview and not self.schedule_preview_badge.winfo_manager():
            self.schedule_preview_badge.pack(side="right")
        elif not preview and self.schedule_preview_badge.winfo_manager():
            self.schedule_preview_badge.pack_forget()
        self.schedule_title_label.configure(text=f"{self.day_var.get()} zilleri")

        slots = lesson_slots(events)
        # The whole page owns vertical scrolling.  Keep every result row visible
        # so the table never creates a second, hard-to-reach scroll region.
        self.schedule_tree.configure(height=max(4, len(slots)))
        clock = lambda position: "—" if position is None else events[position].at.strftime("%H:%M")  # noqa: E731
        session_settings = {item.session_id: item for item in settings.effective_sessions} if settings else {}
        rows: list[tuple[str, tuple[str, ...], str]] = []
        for index, slot in enumerate(slots):
            start, position = events[slot.start], slot.position
            student, end = clock(slot.student), clock(slot.end)
            transition = ", ".join(clock(item) for item in slot.transitions) or "—"
            session = session_settings.get(start.session)
            if session is None or position >= len(session.effective_blocks) - 1:
                next_break = "—"
            else:
                completed = sum(session.effective_blocks[: position + 1])
                next_break = (
                    f"Uzun ara · {session.lunch_minutes} dk"
                    if completed == session.lunch_after
                    else f"{session.break_minutes} dk"
                )
            row_label = start.label.removesuffix(" öğretmen zili")
            rows.append((str(index), (row_label, student, start.at.strftime("%H:%M"), transition, end, next_break), ""))
        self.schedule_table.set_rows(rows, empty="Bu gün için ders programı yok.\nSoldaki değerlerle “Oturumu hesapla ve kaydet”e basın.")
        if slots:
            times = [item.at for item in events]
            extra_count = len(self.config.extra_events.get(weekday, ()))
            summary = f"{len(slots)} ders · ilk zil {min(times):%H:%M} · son zil {max(times):%H:%M} · {len(events)} zil"
            if extra_count:
                summary += f" · {extra_count} ek olay"
        else:
            summary = "Zil çalmaz"
        self.schedule_summary_label.configure(text=summary)
        self.root.after_idle(lambda: self._hide_idle_scrollbar(self.schedule_page))

    def _has_manual_times(self, weekday: int) -> bool:
        """Kayıtlı ziller, kayıtlı ders akışından üretilenden farklı mı (elle düzeltme)."""
        schedule = self.config.day_schedules.get(weekday)
        saved = self.config.weekly_schedule.get(weekday, ())
        if schedule is None or not saved:
            return False
        return sort_specs(saved) != sort_specs(generate_from_day_schedule(schedule))

    def _on_day_changed(self) -> None:
        target = self.day_var.get()
        if target == self._loaded_day:
            return
        # Kaydedilmemiş form değerleri gün değişince sorulmadan silinmez.
        if self._schedule_dirty() and not messagebox.askyesno(
            "Kaydedilmemiş değişiklik",
            f"{self._loaded_day} için yaptığınız değişiklikler kaydedilmedi.\n\nVazgeçip {target} gününe geçilsin mi?",
            parent=self.root,
        ):
            self.day_var.set(self._loaded_day)
            return
        self._load_day_form()
        self._refresh_schedule()

    def _revert_schedule_form(self) -> None:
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
        self._refresh_schedule()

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
        session = replace(session, first_lesson=parse_clock(session.first_lesson).strftime("%H:%M"))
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
        self._loading_day_form = True
        try:
            self._editing_session_name = session.name
            for key in ("first_lesson", "lesson_count", "lesson_minutes", "break_minutes", "lunch_after", "lunch_minutes", "student_bell_minutes"):
                self.day_form_vars[key].set(str(getattr(session, key)))
            self.day_form_vars["block_sizes"].set(
                "+".join(str(item) for item in session.block_sizes)
            )
            self.student_bell_var.set(session.student_bell_enabled)
            self.block_transition_bell_var.set(session.block_transition_bell_enabled)
        finally:
            self._loading_day_form = False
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
        self._loaded_day = self.day_var.get()
        try:
            self._loaded_sessions = self._current_draft()
        except ValueError:
            # Kayıtlı değer bugünkü sınırların dışında kalmış olabilir; form yine açılır.
            self._loaded_sessions = tuple(sessions)

    def _set_session_picker(self, dual: bool) -> None:
        """Oturum seçici yalnız ikili eğitimde anlamlıdır; tam günde gizlenir."""
        for widget in (self.session_label, self.session_box):
            if dual:
                widget.grid()
            else:
                widget.grid_remove()

    def _toggle_student_offset(self) -> None:
        state = "normal" if self.student_bell_var.get() else "disabled"
        self.student_offset_entry.configure(state=state)
        self.student_offset_label.configure(text_color=MUTED if state == "normal" else BORDER)

    def _draft_day_schedule(self, sessions: tuple[SessionSchedule, ...] | None = None) -> DaySchedule:
        sessions = tuple(self._draft_sessions) if sessions is None else sessions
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
        if self._has_manual_times(weekday) and not messagebox.askyesno(
            "Elle düzeltilmiş saatler",
            f"{self.day_var.get()} gününde elle düzelttiğiniz zil saatleri var.\n\n"
            "Yeniden hesaplama bu düzeltmeleri siler. Devam edilsin mi?",
            parent=self.root,
        ):
            return
        schedules = dict(self.config.day_schedules)
        schedules[weekday] = schedule
        weekly = dict(self.config.weekly_schedule)
        # İskelet ayarlardan türetilir; elle eklenen olaylar extra_events'te
        # ayrı durduğundan burada koruma filtresi gerekmez.
        weekly[weekday] = generate_from_day_schedule(schedule)
        saved = self._apply_config(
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
        if not saved:
            # Yazılamadı: form değerleri durur, kullanıcı yeniden deneyebilir.
            return
        self._load_day_form()
        self._refresh_schedule()
        self._notify_done(f"{self.day_var.get()} zilleri kaydedildi.")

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
    ) -> bool:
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
            return False
        if not self._apply_config(updated):
            return False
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
        self._refresh_schedule()
        self._notify_done("Seçilen günlerin zilleri yeniden oluşturuldu.")
        return True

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
        slots = lesson_slots(day_events)
        if lesson_index >= len(slots):
            return
        slot = slots[lesson_index]
        teacher_index, end_index, student_index = slot.start, slot.end, slot.student
        teacher = day_events[teacher_index]
        lesson_end = day_events[end_index] if end_index is not None else None
        student = day_events[student_index] if student_index is not None else None
        # Komşu derslerin sınırları: bu ders onların içine taşınamaz.
        same_session = [item for item in slots if item.session == slot.session]
        earlier = same_session[slot.position - 1] if slot.position else None
        later = same_session[slot.position + 1] if slot.position + 1 < len(same_session) else None
        not_before = day_events[earlier.end if earlier.end is not None else earlier.start].at if earlier else None
        not_after = day_events[later.student if later.student is not None else later.start].at if later else None

        def save(new_student: EventSpec | None, new_teacher: EventSpec, new_end: EventSpec | None) -> bool:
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
            return self._apply_config(replace(self.config, weekly_schedule=weekly))

        def normalize_student(new_student: EventSpec | None, new_teacher: EventSpec, new_end: EventSpec | None) -> bool:
            if new_student is None and student is None:
                student_text = dialog.student_var.get().strip()
                if student_text:
                    new_student = EventSpec(
                        parse_clock(student_text), EventType.PREPARATION,
                        teacher.label.replace("öğretmen zili", "öğrenci zili"),
                        "ogrenci", session=teacher.session,
                    )
            if new_end is None and lesson_end is None:
                end_text = dialog.end_var.get().strip()
                if end_text:
                    new_end = EventSpec(
                        parse_clock(end_text), EventType.LESSON_END,
                        teacher.label.replace("öğretmen zili", "bitişi"),
                        "teneffus", session=teacher.session,
                    )
            return save(new_student, new_teacher, new_end)

        dialog = LessonTimesDialog(self.root, lesson_index + 1, student, teacher, lesson_end, normalize_student, not_before, not_after)

    def _refresh_calendar(self) -> None:
        if not hasattr(self, "calendar_title_label"):
            return
        self._calendar_stale = True
        self._render_year_calendar()
        calendar = self.config.academic_calendar
        expired = calendar is not None and date.today() > calendar.teaching_end
        if calendar is None or expired:
            if not self.calendar_template_button.winfo_manager():
                self.calendar_template_button.pack(side="bottom", fill="x", padx=18, pady=(8, 0), before=self.calendar_detail_label)
        elif self.calendar_template_button.winfo_manager():
            self.calendar_template_button.pack_forget()
        if calendar is None:
            self.calendar_title_label.configure(text="Akademik takvim henüz oluşturulmadı")
            self._set_text(self.calendar_detail_label, (
                "Takvim tanımlanmadığı için haftalık program her hafta içi uygulanır: resmî tatillerde ve ara "
                "tatillerde de ders zilleri çalar.\n\nMEB çalışma takvimi şablonunu yükleyin, tarihleri denetleyip kaydedin."
            ))
            return

        def span(start: date, end: date) -> str:
            return f"{start.strftime('%d.%m.%Y')} – {end.strftime('%d.%m.%Y')}"

        lines = [
            "Ders yılı", span(calendar.teaching_start, calendar.teaching_end), "",
            "1. dönem", span(calendar.term1_start, calendar.term1_end), "",
            "2. dönem", span(calendar.term2_start, calendar.term2_end), "",
        ]
        for item in calendar.breaks:
            lines += [item.name, span(item.start, item.end), ""]
        if not calendar.breaks:
            lines += ["Ara tatil tanımlanmadı", ""]
        if calendar.ramadan_start and calendar.ramadan_end:
            lines += ["Ramazan Bayramı", span(calendar.ramadan_start, calendar.ramadan_end), ""]
        if calendar.sacrifice_start and calendar.sacrifice_end:
            lines += ["Kurban Bayramı", span(calendar.sacrifice_start, calendar.sacrifice_end), ""]
        lines.append(f"Sabit Türkiye resmî tatilleri: {'Etkin' if calendar.official_holidays_enabled else 'Kapalı'}")
        if expired:
            lines = [
                "Bu ders yılı bitti. Yeni ders yılının takvimini girin; girilmezse yeni dönemde ders zilleri çalmaz.",
                "",
                *lines,
            ]
        self.calendar_title_label.configure(text=calendar.label)
        self._set_text(self.calendar_detail_label, "\n".join(lines))

    @staticmethod
    def _set_text(box: ctk.CTkTextbox, text: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.configure(state="disabled")

    def _load_calendar_template(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        today = date.today()
        year = today.year if today.month >= 7 else today.year - 1
        def save(calendar: AcademicCalendar) -> bool:
            return self._apply_config(replace(self.config, academic_calendar=calendar))
        # Şablon doğrudan kaydedilmez: kullanıcı tarihleri düzenleme penceresinde görüp onaylar.
        AcademicCalendarDialog(self.root, academic_calendar_template(year), save)

    def _edit_academic_calendar(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(calendar: AcademicCalendar) -> bool:
            return self._apply_config(replace(self.config, academic_calendar=calendar))
        AcademicCalendarDialog(self.root, self.config.academic_calendar, save)

    def _refresh_sounds(self) -> None:
        rows: list[tuple[str, tuple[str, ...], str]] = []
        for definition in SOUND_DEFINITIONS:
            relative = self.config.sounds.get(definition.sound_id)
            path = self.data_dir / relative if relative else None
            ready = bool(path and path.is_file())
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
            status = "Hazır" if ready else "Eksik — yedek bip kullanılacak"
            rows.append((definition.sound_id, (definition.category, definition.label, status, source), "" if ready else "uyarı"))
        self.sound_table.set_rows(rows)
        self._update_sound_buttons()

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
        try:
            results = self._run_preflight_checks()
        except Exception as exc:
            # Tek bir denetimin hatası açılışı ve zilleri durduramaz; kritik
            # satır olarak görünür.
            log_event(self.logger, "on_kontrol_hatasi", level="uyarı", hata=repr(exc))
            results = [CheckResult("preflight", "kritik", "Sistem kontrolü", f"Denetim tamamlanamadı: {exc or type(exc).__name__}")]
        self._render_preflight(results)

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
        order = {"kritik": 0, "uyarı": 1, "iyi": 2}
        display = {"iyi": "Uygun", "uyarı": "Uyarı", "kritik": "KRİTİK"}
        # Uygun ses dosyaları tek satırda toplanır; sorunlar listenin başındadır.
        healthy_sounds = [item for item in results if item.key.startswith("sound:") and item.level == "iyi"]
        shown = [item for item in results if item not in healthy_sounds]
        if healthy_sounds:
            shown.append(CheckResult("sounds", "iyi", "Ses dosyaları", f"{len(healthy_sounds)} ses dosyası denetlendi; hepsi çalınabilir durumda."))
        shown.sort(key=lambda item: order[item.level])
        self.preflight_table.set_rows(
            [(str(index), (display[item.level], item.title, item.detail), item.level if item.level != "iyi" else "") for index, item in enumerate(shown)]
        )
        problems = [item for item in results if item.level != "iyi"]
        critical_count = sum(item.level == "kritik" for item in problems)
        if problems:
            parts = [f"{critical_count} kritik"] if critical_count else []
            if len(problems) > critical_count:
                parts.append(f"{len(problems) - critical_count} uyarı")
            self.preflight_summary_label.configure(text=" · ".join(parts), text_color=CRITICAL if critical_count else WARNING)
            self.nav_alert_badge.configure(text=str(len(problems)), fg_color=DANGER if critical_count else WARNING_DOT)
            self.nav_alert_badge.place(relx=1.0, rely=0.5, x=-10, anchor="e")
        else:
            self.preflight_summary_label.configure(text="Bütün kontroller uygun", text_color=SUCCESS)
            self.nav_alert_badge.place_forget()
        status = self._autostart_status
        if status is not None and not status.ok and status.repairable:
            if not self.autostart_repair_button.winfo_manager():
                self.autostart_repair_button.pack(side="right", padx=(0, 8))
        elif self.autostart_repair_button.winfo_manager():
            self.autostart_repair_button.pack_forget()
        self._last_alerts = problems
        self._show_alerts(problems)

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
        today = date.today()
        rows: list[tuple[str, tuple[str, ...], str]] = []
        for index, rule in enumerate(self.config.date_rules):
            if rule.exam_plan is not None:
                target = _weekday_summary(rule.exam_plan.weekdays)
            else:
                target = WEEKDAYS[rule.target_weekday] if rule.target_weekday is not None else "—"
            kind_label = "Sınav planı" if rule.is_planned_exam else RULE_LABELS.get(rule.kind, rule.kind.value)
            when = relative_when(rule.start, rule.end, today)
            tone = "soluk" if rule.end < today else ("vurgu" if rule.start <= today else "")
            rows.append((str(index), (rule.name, kind_label, rule.start.strftime("%d.%m.%Y"), rule.end.strftime("%d.%m.%Y"), target, when), tone))
        self.rules_table.set_rows(
            rows,
            empty="Henüz istisna yok.\nTatil, tören ya da sınav eklemek için yukarıdaki düğmeleri kullanın.",
        )
        self._update_rule_buttons()

    def _update_rule_buttons(self) -> None:
        enabled = self.role == "yonetici" and bool(self.rules_tree.selection())
        self._set_button_enabled(self.rule_edit_button, enabled)
        self._set_button_enabled(self.rule_delete_button, enabled)

    def _show_alerts(self, alerts: list[CheckResult]) -> None:
        label, level = self.alerts.status(alerts)
        color = {"kritik": CRITICAL, "uyarı": WARNING}.get(level, SUCCESS)
        self.health_status_label.configure(text=label, text_color=color)
        lines = self.alerts.lines(alerts)
        self._set_text(
            self.alert_text,
            READY_TEXT if lines == [READY_TEXT] else "\n".join(f"• {line}" for line in lines),
        )
        # Onaylanacak kayıt yokken düğme görünmez: basınca hiçbir şey olmayan düğme kalmaz.
        pending = self.alerts.has_critical or self.alerts.has_warning
        if pending and not self.clear_alerts_button.winfo_manager():
            self.clear_alerts_button.pack(side="right")
        elif not pending and self.clear_alerts_button.winfo_manager():
            self.clear_alerts_button.pack_forget()

    def _render_operational_status(self, *, paused: bool, muted: bool) -> None:
        """Duraklatma, bugün sessize alma ve canlı yayın şeridini günceller."""
        info = self.playback.current()
        recess_music_active = bool(getattr(self, "recess_music", None) and self.recess_music.active)
        self._style_stop_button(info is not None or recess_music_active)
        banner = operational_banner(
            paused=paused,
            muted=muted,
            playing_label=(info.label if info is not None else None),
            playing_elapsed_seconds=(self.playback.busy_seconds() if info is not None else None),
            recess_music_active=recess_music_active,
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
            self._fit_status_label()
        if not self.status_badge.winfo_manager():
            self.status_badge.pack(side="left", padx=(8, 0))
        if not self.status_strip.winfo_manager():
            anchor = self.panel_strip if self.panel_strip.winfo_manager() else self.page_host
            self.status_strip.pack(fill="x", padx=24, pady=(0, 10), before=anchor)

    def _refresh_logs(self) -> None:
        path = self.data_dir / "gunlukler" / "okul-zili.jsonl"
        try:
            # errors="replace": elektrik kesintisiyle yarım kalan çok baytlı
            # karakter tüm günlük görünümünü düşürmesin. split("\n"): kayıt
            # içindeki U+2028 gibi ayraçlar satırı bölmesin.
            lines = path.read_text(encoding="utf-8", errors="replace").rstrip("\n").split("\n")[-300:]
        except (OSError, ValueError):
            lines = []
        records: list[LogRecord] = []
        for line in filter(None, lines):
            try:
                item = json.loads(line)
            except ValueError:
                item = None
            if isinstance(item, dict):
                records.append(
                    (
                        str(item.get("seviye", "")),
                        str(item.get("olay", "")),
                        str(item.get("kaynak") or ""),
                        format_log_line(item),
                        log_columns(item),
                    )
                )
            else:
                records.append(("", "", "", line, ("", "", "Okunamayan satır", line)))
        self._log_records = records
        self._apply_log_filter()

    def _apply_log_filter(self) -> None:
        if not hasattr(self, "log_table"):
            return
        category = self._log_filter_codes.get(self.log_filter_var.get(), "tumu")
        query = self.log_search_entry.get()
        # En yeni kayıt en üstte: bakılan şey hemen her zaman son olandır.
        self.log_table.set_rows(
            [
                (str(index), row, level if level in ("uyarı", "kritik") else "")
                for index, (level, code, origin, text, row) in reversed(list(enumerate(self._log_records)))
                if matches_log_filter(level, code, origin, text, category=category, query=query)
            ],
            empty="Seçili filtreye uyan günlük kaydı yok.",
        )

    def _fit_status_label(self, _event: object = None) -> None:
        """Durum şeridinin metni düğmelerden kalan genişliğe göre alt satıra kayar."""
        width = self.status_strip.winfo_width()
        used = sum(
            button.winfo_reqwidth() + 16
            for button in (self.status_resume_button, self.status_unmute_button, self.status_stop_button)
            if button.winfo_manager()
        )
        if width > 80:
            self.status_strip_label.configure(wraplength=max(180, int((width - used) / scaling_of(self.root)) - 40))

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
        # Yedek geri yükleme ya da toplu değişiklik, formlarda eski değer bırakmasın:
        # kalan eski değer sonraki kayıtta yeni ayarın üzerine yazılırdı.
        weekday = WEEKDAYS.index(self.day_var.get())
        if previous.day_schedules.get(weekday) != new_config.day_schedules.get(weekday):
            self._load_day_form()
        if (previous.recess_music_enabled, previous.recess_music_volume, previous.recess_music_track) != (
            new_config.recess_music_enabled, new_config.recess_music_volume, new_config.recess_music_track
        ):
            self._load_recess_music_form()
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
    ) -> bool:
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
            return False
        if updated.time_check_enabled:
            self._start_time_check_worker()
            # Aynı oturumda kapatılıp yeniden açıldıysa altı saat beklenmesin.
            self._time_check_wake.set()
        if updated.update_check_enabled:
            self._start_update_check_worker()
        self._notify_done("Ayarlar kaydedildi.")
        return True

    def _backup_menu(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        ChoiceDialog(
            self.root,
            "Yedekleme",
            "Ayarlar, zil programı ve ses dosyaları tek dosyada saklanır. PIN'ler ve günlükler yedeğe girmez.",
            (
                ("arsiv", "Yedek oluştur", "Paylaşılabilir bir .okulzili dosyası kaydedin", self._export_backup),
                ("yenile", "Yedekten geri yükle", "Geçerli program seçtiğiniz yedekle değiştirilir", self._import_backup),
            ),
        )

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
        self._notify_done("Yedek hazır: program ve ses dosyaları kaydedildi.")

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
        self._notify_done("Program ve ses dosyaları denetlenerek yedekten geri yüklendi.")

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
        def save(rule: DateRule) -> bool:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            return self._apply_config(replace(self.config, date_rules=rules))
        RuleEditor(self.root, None, {day: self.config.combined_weekly(day) for day in range(7)}, save)

    def _add_exam(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(rule: DateRule) -> bool:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            return self._apply_config(replace(self.config, date_rules=rules))
        ExamDialog(self.root, None, self.config.combined_weekly, save, other_rules=tuple(self.config.date_rules))

    def _add_ceremony(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        def save(rule: DateRule) -> bool:
            rules = [*self.config.date_rules, rule]
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            return self._apply_config(replace(self.config, date_rules=rules))
        CeremonyDialog(self.root, save)

    def _edit_rule(self) -> None:
        if not self._require_permission("yapilandir"):
            return
        selected = self._selected_rule()
        if not selected:
            return
        index, existing = selected
        def save(rule: DateRule) -> bool:
            rules = list(self.config.date_rules)
            rules[index] = rule
            rules.sort(key=lambda item: (item.start, item.end, item.name))
            return self._apply_config(replace(self.config, date_rules=rules))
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
            on_stop=self._stop_audio,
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
        self._notify_done(result.message)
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
            self.update_nav_button.configure(text=f"Yeni sürüm {newer}")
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
                outcome = notice_outcome(notice)
                if outcome is not None and notice.event is not None:
                    self._bell_outcomes[notice.event.event_id] = outcome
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
    ttk.Label(startup, text="Okul Zili", font=(font_family(), 18, "bold")).pack(anchor="w")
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
        except OSError as exc:
            messagebox.showerror("PIN kaydedilemedi", f"Diske yazılamadı: {exc}", parent=root)
            return False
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

        # Debian'da ayrı paket (python3-pil.imagetk): yoksa pencere hiç açılmaz.
        from PIL import ImageTk

        from .audio import validate_wave
        from .defaults import default_config
        from .sound_assets import BUNDLED_SOUND_ASSETS

        if not hasattr(ImageTk, "PhotoImage"):
            return 8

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
        # Yalnız yedeği kalmış ayar ilk kurulum sayılmaz: depo onu geri yükler,
        # kurulum sihirbazı ise okulun programının üzerine yazardı.
        first_run = not config_path.exists() and not config_path.with_suffix(".json.bak").exists()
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
