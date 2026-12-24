from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sys
import tkinter
import tkinter.font
from typing import Iterable
import unicodedata

from .toolkit import ctk


Color = str | tuple[str, str]

CANVAS: Color = ("#F3F6F8", "#08151D")
SURFACE: Color = ("#FFFFFF", "#0F212C")
SURFACE_ALT: Color = ("#EEF3F6", "#152C39")
ROW_ALT: Color = ("#F8FAFB", "#122632")
INPUT: Color = ("#FFFFFF", "#0B1A23")
INK: Color = ("#0F2733", "#EDF6F9")
INK_SUBTLE: Color = ("#334A58", "#C8DAE3")
MUTED: Color = ("#566D7B", "#93AEBC")
BORDER: Color = ("#D5E0E6", "#24404F")
HOVER: Color = ("#E3ECF0", "#1A3543")
# Ana düğme ve seçim rengi: üstündeki yazıyla WCAG AA (4,5:1) kontrastı sağlar.
ACCENT: Color = ("#0F766E", "#36D6CE")
ACCENT_HOVER: Color = ("#0B5D57", "#6BE3DD")
ACCENT_INK: Color = ("#FFFFFF", "#032C31")
# Her iki temada da beyaz yazı taşıyan koyu vurgu zemini ve üzerine gelme rengi.
ACCENT_STRONG: Color = ("#0F766E", "#0E6F73")
ACCENT_STRONG_HOVER: Color = ("#0B5D57", "#0B5A5D")
ACCENT_SOFT: Color = ("#DDF3F0", "#12393F")
ACCENT_SOFT_INK: Color = ("#0B5D57", "#8FEDE6")
NAV_BG: Color = ("#0A2433", "#050F16")
NAV_ACTIVE: Color = ("#16394B", "#132E3C")
NAV_HOVER: Color = ("#102E3F", "#0D222D")
NAV_TEXT: Color = "#D6E8EF"
NAV_MUTED: Color = "#8EADBC"
NAV_ACCENT = "#36D6CE"
# Genel durumun ana kartı iki temada da koyudur; saat uzaktan okunur.
HERO_BG: Color = ("#0D3143", "#0F2A38")
HERO_TEXT = "#FFFFFF"
HERO_MUTED = "#A9C6D3"
HERO_TRACK: Color = ("#1D475C", "#1D4052")
DANGER: Color = ("#D92D20", "#F04438")
DANGER_HOVER: Color = ("#B42318", "#D92D20")
CRITICAL_BG: Color = ("#FEE4E2", "#4A151B")
CRITICAL_TEXT: Color = ("#912018", "#FDA29B")
WARNING_BG: Color = ("#FFF4D6", "#5A3500")
WARNING_TEXT: Color = ("#7A4600", "#FFE6A3")
INFO_BG: Color = ("#EAF6FF", "#0B3045")
INFO_TEXT: Color = ("#175CD3", "#84CAFF")
SUCCESS_BG: Color = ("#ECFDF3", "#073D2B")
SUCCESS: Color = ("#067647", "#32D583")
WARNING: Color = ("#B54708", "#FDB022")
CRITICAL: Color = ("#B42318", "#F97066")

# Platforma göre merkezi yazı tipi adları: Windows'ta Segoe UI Variable,
# Pardus/Ubuntu'da sistemde bulunan sans/mono aileleri kullanılır.
UI_FONT_FAMILY = "Segoe UI Variable Text" if sys.platform == "win32" else "Noto Sans"
DISPLAY_FONT_FAMILY = "Segoe UI Variable Display" if sys.platform == "win32" else "Noto Sans"
MONO_FONT_FAMILY = "Cascadia Mono" if sys.platform == "win32" else "DejaVu Sans Mono"

# Segoe UI Variable ve Cascadia Mono Windows 11 ile gelir; Windows 10'da
# yoktur ve Tk eksik aileyi habersizce başka bir yazı tipine düşürür. Yerine
# geçecek aile burada bilinçli seçilir.
_FONT_FALLBACKS: dict[str, tuple[str, ...]] = {
    UI_FONT_FAMILY: ("Segoe UI",) if sys.platform == "win32" else ("DejaVu Sans", "Liberation Sans"),
    DISPLAY_FONT_FAMILY: ("Segoe UI",) if sys.platform == "win32" else ("DejaVu Sans", "Liberation Sans"),
    MONO_FONT_FAMILY: ("Consolas",) if sys.platform == "win32" else ("Noto Sans Mono", "Liberation Mono"),
}
_installed_families: frozenset[str] | None = None


def pick_font_family(preferred: str, installed: Iterable[str]) -> str:
    """Kurulu aileler içinden tercih edileni, yoksa yedeğini seçer (saf işlev)."""
    available = {name.casefold() for name in installed}
    for family in (preferred, *_FONT_FALLBACKS.get(preferred, ())):
        if family.casefold() in available:
            return family
    return preferred


def font_family(preferred: str = UI_FONT_FAMILY) -> str:
    global _installed_families
    if _installed_families is None:
        try:
            _installed_families = frozenset(tkinter.font.families())
        except (RuntimeError, tkinter.TclError):
            # Ana pencere henüz yok: karar ilk pencereden sonra verilir.
            return preferred
    return pick_font_family(preferred, _installed_families)


def ui_font(size: int = 12, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(font_family(UI_FONT_FAMILY), size, weight)


def use_ui_font_by_default() -> None:
    """Yazı tipi ayrıca verilmeyen CTk öğeleri de (alanlar, anahtarlar) arayüz yazı tipini kullanır."""
    default = ctk.ThemeManager.theme.get("CTkFont")
    if isinstance(default, dict):
        default["family"] = font_family()
        default["size"] = 13


def display_font(size: int = 18, weight: str = "bold") -> ctk.CTkFont:
    return ctk.CTkFont(font_family(DISPLAY_FONT_FAMILY), size, weight)


def mono_font(size: int = 11, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(font_family(MONO_FONT_FAMILY), size, weight)


def native_font(size: int, weight: str = "normal", scaling: float = 1.0) -> tuple[str, int, str]:
    """ttk ve Canvas için yazı tipi; CTk ile aynı piksel boyutunda.

    CTk boyutu piksel sayar, ttk ise pozitif boyutu punto (96 dpi'da 1,33 kat
    büyük) yorumlar; bu yüzden boyut eksi (piksel) ve ekran ölçeğiyle verilir.
    """
    return (font_family(UI_FONT_FAMILY), -max(1, round(size * scaling)), weight)


@dataclass(frozen=True, slots=True)
class OperationalBanner:
    """Üst çubuk rozeti ve sayfalar üstü kalıcı durum şeridi (saf, Tk'siz).

    Ziller duraklatıldığında, bugün sessize alındığında veya uzun bir yayın
    sürerken kullanıcının bu durumu unutmaması için tüm sayfalarda görünür.
    """

    tone: str  # "critical" | "warning" | "playing"
    badge_text: str
    message: str
    show_resume: bool = False
    show_unmute: bool = False
    show_stop: bool = False


def format_elapsed(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    total = int(seconds)
    minutes, secs = divmod(total, 60)
    return f"{minutes:02d}:{secs:02d}"


def format_countdown(seconds: float) -> str:
    """Kalan süreyi kısa Türkçe geri sayıma çevirir."""
    total = int(seconds)
    if total <= 0:
        return "şimdi"
    if total < 60:
        return f"{total} sn sonra"
    if total < 3600:
        minutes, secs = divmod(total, 60)
        return f"{minutes} dk {secs:02d} sn sonra"
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    return f"{hours} sa {minutes} dk sonra" if minutes else f"{hours} sa sonra"


def operational_banner(
    *,
    paused: bool,
    muted: bool,
    playing_label: str | None = None,
    playing_elapsed_seconds: float | None = None,
    recess_music_active: bool = False,
) -> OperationalBanner | None:
    """Unutulabilen kritik durumlar (duraklatma, sessize alma, canlı yayın) için şerit."""
    if paused and muted:
        return OperationalBanner(
            tone="critical",
            badge_text="‖  ZİLLER DURAKLATILDI · SESSİZ",
            message=(
                "Ziller duraklatıldı ve “Bugün zil çalma” açık — planlı zil, anons ve "
                "törenler çalmayacak! Sürdürmeyi unutmayın."
            ),
            show_resume=True,
            show_unmute=True,
        )
    if paused:
        return OperationalBanner(
            tone="critical",
            badge_text="‖  ZİLLER DURAKLATILDI",
            message=(
                "Ziller duraklatıldı — planlı zil, anons ve törenler şu an çalmıyor! "
                "İşiniz bittiğinde “Zilleri sürdür”e basmayı unutmayın."
            ),
            show_resume=True,
        )
    if muted:
        return OperationalBanner(
            tone="warning",
            badge_text="BUGÜN ZİL ÇALMA AÇIK",
            message=(
                "“Bugün zil çalma” açık — gün sonuna kadar planlı zil, anons ve "
                "törenler çalmayacak."
            ),
            show_unmute=True,
        )
    if playing_label:
        elapsed = format_elapsed(playing_elapsed_seconds)
        suffix = f" ({elapsed})" if elapsed else ""
        return OperationalBanner(
            tone="playing",
            badge_text="♪  YAYIN SÜRÜYOR",
            message=f"Şu an çalıyor: {playing_label}{suffix}",
            show_stop=True,
        )
    if recess_music_active:
        return OperationalBanner(
            tone="playing",
            badge_text="♪  TENEFFÜS MÜZİĞİ",
            message="Teneffüs müziği çalıyor (sıradaki zilden önce kendiliğinden kesilir).",
            show_stop=True,
        )
    return None


# Hizmet katmanının bu bilgisayardaki pencere/tepsi eylemlerine yazdığı
# kaynak (audit_trail.LOCAL_ORIGIN ile aynı değer; Tk'siz modül bağımlılığı
# eklememek için burada tekrarlanır, test_ui_theme eşitliği denetler).
LOCAL_ACTION_ORIGIN = "yerel"


def fold_search_text(text: str) -> str:
    """Arama için sadeleştirir: büyük/küçük harf, Türkçe i/ı ve şapka farkı kalmaz.

    ``str.casefold`` "İ" harfini iki karaktere çevirir; "istiklal" araması
    "İstiklâl Marşı"nı bu yüzden bulamıyordu.
    """
    lowered = text.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()
    return "".join(char for char in unicodedata.normalize("NFD", lowered) if not unicodedata.combining(char))


def matches_log_filter(level: str, code: str, origin: str, text: str, *, category: str = "tumu", query: str = "") -> bool:
    """Tek günlük kaydı seçili kategoriye ve arama metnine uyuyor mu (saf işlev).

    "Panel" kategorisi ``panel_*`` olaylarını ve uzaktan yapılan eylemleri (olay
    ``eylem``, kaynak dolu ve "yerel" değil) gösterir; ölçüt denetim izindeki
    ``_is_remote_action`` ile aynıdır.
    """
    if category == "kritik" and level != "kritik":
        return False
    if category == "uyari" and level not in ("uyarı", "kritik"):
        return False
    remote_action = code == "eylem" and bool(origin) and origin != LOCAL_ACTION_ORIGIN
    if category == "panel" and not (code.startswith("panel_") or remote_action):
        return False
    needle = fold_search_text(query.strip())
    return not needle or needle in fold_search_text(text)


def filter_log_records(
    records: Iterable[tuple[str, str, str, str]],
    *,
    category: str = "tumu",
    query: str = "",
) -> list[str]:
    """``(seviye, olay_kodu, kaynak, biçimlenmiş_satır)`` kayıtlarından uyanların satırları."""
    return [
        rendered
        for level, code, origin, rendered in records
        if matches_log_filter(level, code, origin, rendered, category=category, query=query)
    ]


def resolve(color: Color) -> str:
    if isinstance(color, str):
        return color
    return color[1] if ctk.get_appearance_mode() == "Dark" else color[0]


def load_appearance(path: Path) -> str:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        value = str(raw.get("appearance", "light")).lower()
        return value if value in {"light", "dark"} else "light"
    except (OSError, ValueError, TypeError):
        return "light"


def save_appearance(path: Path, appearance: str) -> None:
    if appearance not in {"light", "dark"}:
        raise ValueError("Görünüm light veya dark olmalıdır.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"appearance": appearance}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)
