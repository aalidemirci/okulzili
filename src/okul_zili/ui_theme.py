from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Iterable

import customtkinter as ctk


Color = str | tuple[str, str]

CANVAS: Color = ("#F3F7F9", "#061721")
SURFACE: Color = ("#FFFFFF", "#0A202C")
SURFACE_ALT: Color = ("#EDF4F6", "#0D2836")
ROW_ALT: Color = ("#F7FAFB", "#0C2533")
INPUT: Color = ("#FFFFFF", "#0B2431")
INK: Color = ("#102A38", "#ECF7FA")
INK_SUBTLE: Color = ("#344B59", "#C7DCE5")
MUTED: Color = ("#617886", "#8EABBA")
BORDER: Color = ("#CFDDE3", "#284756")
HOVER: Color = ("#E6F0F3", "#123342")
ACCENT: Color = ("#14B8B2", "#36D6CE")
ACCENT_HOVER: Color = ("#0E938F", "#20BEB8")
ACCENT_INK: Color = ("#FFFFFF", "#032C31")
ACCENT_STRONG: Color = ("#0F766E", "#0E6F73")
NAV_BG: Color = ("#082333", "#061721")
NAV_HOVER: Color = ("#12394C", "#102F3E")
NAV_TEXT: Color = "#D6E8EF"
NAV_MUTED: Color = "#8EADBC"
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


def ui_font(size: int = 12, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(UI_FONT_FAMILY, size, weight)


def display_font(size: int = 18, weight: str = "bold") -> ctk.CTkFont:
    return ctk.CTkFont(DISPLAY_FONT_FAMILY, size, weight)


def mono_font(size: int = 11, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(MONO_FONT_FAMILY, size, weight)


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


def filter_log_records(
    records: Iterable[tuple[str, str, str, str]],
    *,
    category: str = "tumu",
    query: str = "",
) -> list[str]:
    """Olay günlüğü satırlarını kategori ve arama metnine göre süzer (saf işlev).

    ``records`` her satır için ``(seviye, olay_kodu, kaynak, bicimlenmis_satir)``
    dörtlüsüdür. "Panel" kategorisi ``panel_*`` olaylarını ve uzaktan yapılan
    eylemleri (olay ``eylem``, kaynak dolu ve "yerel" değil) gösterir; ölçüt
    denetim izindeki ``_is_remote_action`` ile aynıdır.
    """
    needle = query.strip().casefold()
    result: list[str] = []
    for level, code, origin, rendered in records:
        if category == "kritik" and level != "kritik":
            continue
        if category == "uyari" and level not in ("uyarı", "kritik"):
            continue
        remote_action = code == "eylem" and bool(origin) and origin != LOCAL_ACTION_ORIGIN
        if category == "panel" and not (code.startswith("panel_") or remote_action):
            continue
        if needle and needle not in rendered.casefold():
            continue
        result.append(rendered)
    return result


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
