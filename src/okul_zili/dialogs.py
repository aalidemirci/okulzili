"""Okul Zili diyalog pencereleri.

app.py'den kademeli bölme (O10, adım 1): SafeModalToplevel tabanı, ortak
diyalog yardımcıları, Türkçe etiket sözlükleri ve tüm modal pencereler
burada yaşar. Bu modül app.py'yi import etmez.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Callable


from .academic_defaults import academic_calendar_template
from .auth import AuthRepository, LoginThrottle, ROLE_LABELS
from .branding import apply_window_icon, load_brand_image
from .ceremonies import CEREMONY_SCENARIOS, ceremony_events
from .config import ConfigError
from .defaults import build_dual_sessions, build_school_config, suggest_next_session_start
from .domain import (
    AcademicCalendar,
    DateRange,
    DateRule,
    DaySchedule,
    EventSpec,
    EventType,
    ExamPlan,
    ExamSlot,
    ExceptionKind,
    SchoolConfig,
    SessionSchedule,
    exam_window_conflicts,
    parse_clock,
    shift_time,
    sort_specs,
)
from .exams import exam_events
from .icons import icon
from .panel_control import (
    ALLOWLIST_HINT,
    ALLOWLIST_IGNORED_NOTICE,
    ALLOWLIST_TITLE,
    FIREWALL_UAC_NOTE,
    FIREWALL_WINDOWS_ALERT_NOTE,
    PASSWORD_REQUIRED_HINT,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_OPTIONS,
    consent_summary,
    interface_choices,
    open_confirmation,
    panel_address,
    plan_access,
    risk_notice,
)
from .sound_catalog import SOUND_BY_ID, SOUND_DEFINITIONS
from .toolkit import ctk
from .ui_theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_INK,
    ACCENT_STRONG,
    BORDER,
    CANVAS,
    CRITICAL,
    HOVER,
    INFO_BG,
    INFO_TEXT,
    INK,
    INK_SUBTLE,
    INPUT,
    MUTED,
    SUCCESS,
    SUCCESS_BG,
    SURFACE,
    SURFACE_ALT,
    WARNING_BG,
    WARNING_TEXT,
    display_font,
    mono_font,
    resolve,
    ui_font,
    use_ui_font_by_default,
)
from .widgets import DataTable, scaling_of


WEEKDAYS = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
MONTHS = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")

EVENT_LABELS = {
    EventType.PREPARATION: "Hazırlık",
    EventType.LESSON_START: "Ders başlangıcı",
    EventType.BLOCK_TRANSITION: "Blok içi sınıf değişimi",
    EventType.LESSON_END: "Ders bitişi",
    EventType.BREAK_END: "Teneffüs bitişi",
    EventType.ANNOUNCEMENT: "Anons",
    EventType.CEREMONY: "Tören",
    EventType.MANUAL: "Manuel",
}
EVENT_TYPES_BY_LABEL = {label: item for item, label in EVENT_LABELS.items()}
SESSION_LABELS = {
    "normal": "Normal (tek öğretim)",
    "sabah": "Sabah",
    "ogle": "Öğleden sonra",
    "ortak": "Ortak (her iki oturum)",
}
SESSIONS_BY_LABEL = {label: item for item, label in SESSION_LABELS.items()}

# Ders zilleri sayfası ile sıfırlama penceresi aynı etiketleri kullanır;
# eğitim modeli adları tek yerde tanımlıdır.
MODE_FULL_DAY = "Tam gün"
MODE_DUAL = "İkili eğitim"
EDUCATION_MODES = (MODE_FULL_DAY, MODE_DUAL)
SESSION_NAME_FULL_DAY = "Normal"
SESSION_NAME_MORNING = "Sabah"
SESSION_NAME_AFTERNOON = "Öğleden sonra"
DUAL_SESSION_NAMES = (SESSION_NAME_MORNING, SESSION_NAME_AFTERNOON)
SESSION_ID_BY_NAME = {
    SESSION_NAME_FULL_DAY: "normal",
    SESSION_NAME_MORNING: "sabah",
    SESSION_NAME_AFTERNOON: "ogle",
}


def _parse_turkish_date(text: str) -> date:
    """gg.aa.yyyy biçimini kabul eder; eski kayıtlar için ISO'ya da izin verir."""
    cleaned = text.strip()
    try:
        return datetime.strptime(cleaned, "%d.%m.%Y").date()
    except ValueError:
        return date.fromisoformat(cleaned)



def _parse_whole_number(label: str, text: str) -> int:
    """Dakika/saniye alanı; hata iletisi hangi alanın yanlış olduğunu söyler."""
    try:
        return int(text.strip())
    except ValueError:
        raise ValueError(f"{label}: yalnız tam sayı yazın.") from None


RULE_LABELS = {
    ExceptionKind.HOLIDAY: "Tatil / zil yok",
    ExceptionKind.MAKEUP: "Telafi günü",
    ExceptionKind.CEREMONY: "Tören programı",
    ExceptionKind.SHORTENED: "Kısaltılmış gün",
    ExceptionKind.EXAM: "Sınav günü",
    ExceptionKind.DATE_SCHEDULE: "Tarihe özel program",
}
RULES_BY_LABEL = {label: item for item, label in RULE_LABELS.items()}


TEAL = ACCENT
TEAL_HOVER = ACCENT_HOVER


def _dialog_card(window: ctk.CTkToplevel, width: int, height: int) -> ctk.CTkFrame:
    screen_width = max(640, window.winfo_screenwidth())
    screen_height = max(480, window.winfo_screenheight())
    actual_width = min(width, screen_width - 64)
    actual_height = min(height, screen_height - 96)
    window.geometry(f"{actual_width}x{actual_height}")
    window.minsize(min(420, actual_width), min(320, actual_height))
    window.resizable(True, True)
    window.configure(fg_color=CANVAS)
    window.grid_columnconfigure(0, weight=1)
    window.grid_rowconfigure(0, weight=1)
    card = ctk.CTkFrame(window, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
    card.grid(row=0, column=0, sticky="nsew", padx=24, pady=24)
    card.grid_columnconfigure(0, weight=1)
    return card


def _dialog_title(card: ctk.CTkFrame, title: str, description: str = "") -> None:
    ctk.CTkLabel(card, text=title, anchor="w", text_color=INK, font=display_font(22)).pack(fill="x", padx=26, pady=(24, 2))
    if description:
        ctk.CTkLabel(card, text=description, anchor="w", justify="left", wraplength=520, text_color=MUTED, font=ui_font(12)).pack(fill="x", padx=26, pady=(0, 18))


class _PrimaryButton(ctk.CTkButton):
    """Devre dışıyken dolgusu da solan ana düğme; CTk yalnız yazıyı soldurur."""

    def configure(self, require_redraw: bool = False, **kwargs: object) -> None:
        if "state" in kwargs and "fg_color" not in kwargs:
            kwargs["fg_color"] = HOVER if kwargs["state"] == "disabled" else ACCENT
        super().configure(require_redraw=require_redraw, **kwargs)


def _primary_button(parent: tk.Misc, text: str, command: Callable[[], None], width: int = 120) -> ctk.CTkButton:
    return _PrimaryButton(parent, text=text, command=command, width=width, height=42, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ACCENT_INK, text_color_disabled=MUTED, font=ui_font(12, "bold"))


def _secondary_button(parent: tk.Misc, text: str, command: Callable[[], None], width: int = 100) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, width=width, height=42, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, font=ui_font(12, "bold"))


class SafeModalToplevel(tk.Toplevel):
    """Native modal window that cannot be hidden by CTk title-bar callbacks.

    ``CTkToplevel`` withdraws and remaps itself while recoloring the Windows
    title bar.  On some Windows 11 systems that asynchronous cycle leaves the
    window withdrawn while it still owns Tk's input grab.  Dialog shells stay
    native here; CustomTkinter is used only for their child widgets.
    """

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.withdraw()
        use_ui_font_by_default()
        self._modal_parent = parent
        self._modal_grab_attempts = 0
        self._modal_ready = False
        self._requested_size = (0, 0)
        # Açılınca imlecin duracağı alan. focus_set() burada işe yaramaz: Tk,
        # gösterilmemiş pencerede verilen odağı saklamaz.
        self._first_field: tk.Misc | None = None
        self._close_handler: Callable[[], None] = self.destroy
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        # Esc, çarpı düğmesiyle aynı işi yapar.
        self.bind("<Escape>", self._on_escape)
        # after_idle değil: CTkScrollableFrame kurulurken bekleyen idle işleri
        # çalıştırır ve pencere, içeriği daha eklenmeden ölçülüp küçük açılırdı.
        self.after(10, self._activate_modal)

    def protocol(self, name: str | None = None, func: Callable[[], None] | None = None) -> object:  # type: ignore[override]
        if name == "WM_DELETE_WINDOW" and callable(func):
            self._close_handler = func
        return super().protocol(name, func)

    def geometry(self, new_geometry: str | None = None) -> str:  # type: ignore[override]
        size = (new_geometry or "").split("+", 1)[0]
        if not self._modal_ready and size.count("x") == 1:
            width, height = size.split("x")
            if width.isdigit() and height.isdigit():
                # Hiç gösterilmemiş pencere winfo_width() için 1 döndürür;
                # istenen boyut bu yüzden ayrıca tutulur.
                self._requested_size = (int(width), int(height))
        return super().geometry(new_geometry)

    def _on_escape(self, _event: object = None) -> str:
        self._close_handler()
        return "break"

    def _bind_submit(self, command: Callable[[], None]) -> None:
        """Enter, pencerenin ana düğmesiyle aynı işi yapar."""

        def submit(_event: object = None) -> str:
            command()
            return "break"

        self.bind("<Return>", submit)
        self.bind("<KP_Enter>", submit)

    def configure(self, cnf: dict[str, object] | None = None, **kwargs: object) -> object:
        if "fg_color" in kwargs:
            kwargs["background"] = resolve(kwargs.pop("fg_color"))
        return super().configure(cnf, **kwargs)

    config = configure

    def _activate_modal(self) -> None:
        if not self.winfo_exists():
            return
        self.update_idletasks()
        # İstenen boyut CTk birimidir; ekran ölçeğiyle içerik kadar büyür.
        scale = scaling_of(self)
        width = max(self.winfo_reqwidth(), round(self._requested_size[0] * scale))
        height = max(self.winfo_reqheight(), round(self._requested_size[1] * scale))
        # Pencere, görev çubuğu payı bırakılarak ekrana kırpılır; 1366x768 gibi
        # yaygın okul ekranlarında alt düğmeler görünür kalır.
        width = min(width, max(320, self.winfo_screenwidth() - 16))
        height = min(height, max(320, self.winfo_screenheight() - 96))
        parent = self._modal_parent
        try:
            parent_visible = bool(parent.winfo_exists() and parent.winfo_viewable())
        except tk.TclError:
            parent_visible = False
        if parent_visible:
            x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
            y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        else:
            x = (self.winfo_screenwidth() - width) // 2
            y = (self.winfo_screenheight() - height) // 2
        x = max(0, min(x, max(0, self.winfo_screenwidth() - width)))
        # Alt düğmeler görev çubuğunun arkasında kalmasın.
        y = max(0, min(y, max(0, self.winfo_screenheight() - 72 - height)))
        super().geometry(f"{width}x{height}+{x}+{y}")
        self.deiconify()
        self.lift()
        self.after_idle(self._take_modal_grab)
        self.after(250, self._verify_modal_visible)

    def _take_modal_grab(self) -> None:
        if not self.winfo_exists():
            return
        if self.winfo_viewable():
            try:
                self.grab_set()
                # PIN ve parola pencerelerinde tıklamadan yazılabilir; alt
                # pencere kapanınca imleç kaldığı alana döner.
                first, self._first_field = self._first_field, None
                target = first or self.focus_lastfor()
                self.focus_force()
                if target is not None and target is not self:
                    target.focus_set()
                self._modal_ready = True
            except tk.TclError:
                pass
            return
        self._modal_grab_attempts += 1
        if self._modal_grab_attempts < 10:
            self.after(50, self._take_modal_grab)

    def _verify_modal_visible(self) -> None:
        if not self.winfo_exists() or self._modal_ready:
            return
        if not self.winfo_viewable():
            self.deiconify()
            self.lift()
        self._take_modal_grab()

    def destroy(self) -> None:
        parent = getattr(self, "_modal_parent", None)
        try:
            if self.grab_current() is self:
                self.grab_release()
        except tk.TclError:
            pass
        super().destroy()
        if isinstance(parent, SafeModalToplevel):
            try:
                parent.after(20, parent._take_modal_grab)
            except tk.TclError:
                pass


class ChoiceDialog(SafeModalToplevel):
    """Başlık, kısa açıklama ve her satırı bir işe götüren seçim penceresi."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        description: str,
        choices: tuple[tuple[str, str, str, Callable[[], None]], ...],
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.configure(fg_color=CANVAS)
        self.resizable(False, False)
        body = _dialog_card(self, 520, 0)
        _dialog_title(body, title, description)
        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=26, pady=(10, 20))
        for icon_name, label, note, command in choices:
            self._choice_row(body, icon_name, label, note, command)
        _secondary_button(footer, "Kapat", self.destroy).pack(side="right")

    def _choice_row(self, parent: tk.Misc, icon_name: str, label: str, note: str, command: Callable[[], None]) -> None:
        row = ctk.CTkFrame(parent, fg_color=SURFACE_ALT, corner_radius=12, border_width=1, border_color=BORDER)
        row.pack(fill="x", padx=26, pady=4)
        ctk.CTkLabel(row, text="", image=icon(icon_name, ACCENT, 22), width=30).pack(side="left", padx=(14, 6), pady=9)
        texts = ctk.CTkFrame(row, fg_color="transparent")
        texts.pack(side="left", fill="both", expand=True, pady=6)
        ctk.CTkLabel(texts, text=label, height=22, anchor="w", text_color=INK, font=ui_font(14, "bold")).pack(fill="x")
        ctk.CTkLabel(texts, text=note, height=18, anchor="w", text_color=MUTED, font=ui_font(12)).pack(fill="x")

        def choose(_event: object = None) -> None:
            self.destroy()
            command()

        button = _secondary_button(row, "Aç", choose, width=64)
        button.pack(side="right", padx=12)
        # Satırın tamamı tıklanabilir; düğme klavyeyle de ulaşılan yoldur.
        for widget in (row, texts, *row.winfo_children(), *texts.winfo_children()):
            if widget is not button:
                widget.bind("<Button-1>", choose)
        row.bind("<Enter>", lambda _event: row.configure(fg_color=HOVER, border_color=ACCENT))
        row.bind("<Leave>", lambda _event: row.configure(fg_color=SURFACE_ALT, border_color=BORDER))


def _event_rows(events: list[EventSpec]) -> list[tuple[str, tuple[str, ...], str]]:
    return [
        (
            str(index),
            (
                event.at.strftime("%H:%M"),
                EVENT_LABELS[event.event_type],
                event.label,
                SOUND_BY_ID[event.sound_id].label if event.sound_id in SOUND_BY_ID else event.sound_id,
            ),
            "",
        )
        for index, event in enumerate(events)
    ]


class EventEditor(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, event: EventSpec | None, on_save: Callable[[EventSpec], None]) -> None:
        super().__init__(parent)
        self.title("Zil düzenle" if event else "Zil ekle")
        self.geometry("620x590")
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.on_save = on_save
        self.sequence = event.sequence if event else 0
        self.time_var = tk.StringVar(value=event.at.strftime("%H:%M") if event else "08:20")
        event_type = event.event_type if event else EventType.LESSON_START
        self.type_var = tk.StringVar(value=EVENT_LABELS[event_type])
        self.label_var = tk.StringVar(value=event.label if event else "Yeni zil")
        # O16: kullanıcı ham kimlik değil katalog etiketi görür; katalogda
        # olmayan (elle düzenlenmiş) kimlik olduğu gibi listeye eklenir.
        sound_id = event.sound_id if event else "ogretmen"
        self._sound_options = [item.label for item in SOUND_DEFINITIONS]
        if sound_id in SOUND_BY_ID:
            initial_sound = SOUND_BY_ID[sound_id].label
        else:
            initial_sound = sound_id
            self._sound_options.append(sound_id)
        self.sound_var = tk.StringVar(value=initial_sound)
        session = event.session if event else "normal"
        self.session_var = tk.StringVar(value=SESSION_LABELS.get(session, session))

        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=24, pady=24)
        _dialog_title(card, "Zili düzenle" if event else "Yeni zil", "Saat, zil türü ve kullanılacak sesi belirleyin.")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=26)
        form.grid_columnconfigure(1, weight=1)
        fields = (
            ("Saat (SS:DD)", ctk.CTkEntry(form, textvariable=self.time_var, width=400, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Tür", ctk.CTkComboBox(form, variable=self.type_var, values=[EVENT_LABELS[item] for item in EventType], state="readonly", width=400, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
            ("Açıklama", ctk.CTkEntry(form, textvariable=self.label_var, width=400, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Ses", ctk.CTkComboBox(form, variable=self.sound_var, values=self._sound_options, state="readonly", width=400, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
            ("Oturum", ctk.CTkComboBox(form, variable=self.session_var, values=[SESSION_LABELS[item] for item in ("normal", "sabah", "ogle", "ortak")], state="readonly", width=400, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
        )
        for row, (label, widget) in enumerate(fields):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="w", pady=9, padx=(0, 18))
            widget.grid(row=row, column=1, sticky="ew", pady=9)
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(14, 24))
        _primary_button(buttons, "Kaydet", self._save, 120).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy, 100).pack(side="right", padx=(0, 10))
        self._bind_submit(self._save)
        self._first_field = fields[0][1]

    def _save(self) -> None:
        try:
            parsed_time = parse_clock(self.time_var.get())
            sound_label = self.sound_var.get().strip()
            sound_id = next(
                (item.sound_id for item in SOUND_DEFINITIONS if item.label == sound_label),
                sound_label,
            )
            item = EventSpec(
                at=parsed_time,
                event_type=EVENT_TYPES_BY_LABEL[self.type_var.get()],
                label=self.label_var.get().strip(),
                sound_id=sound_id,
                session=SESSIONS_BY_LABEL.get(self.session_var.get(), self.session_var.get()),
                sequence=self.sequence,
            )
            if not item.label or not item.sound_id:
                raise ValueError("Açıklama ve ses boş bırakılamaz.")
        except (KeyError, ValueError) as exc:
            messagebox.showerror("Geçersiz bilgi", str(exc), parent=self)
            return
        if self.on_save(item) is False:
            return
        self.destroy()


class RuleEditor(SafeModalToplevel):
    def __init__(
        self,
        parent: tk.Misc,
        rule: DateRule | None,
        weekly_schedule: dict[int, tuple[EventSpec, ...]],
        on_save: Callable[[DateRule], None],
    ) -> None:
        super().__init__(parent)
        self.title("İstisna düzenle" if rule else "Tatil veya istisna ekle")
        self.on_save = on_save
        self.weekly_schedule = weekly_schedule
        self.events = list(rule.events if rule else ())
        self.enabled = rule.enabled if rule else True
        self.name_var = tk.StringVar(value=rule.name if rule else "Yeni tatil")
        initial_kind = rule.kind if rule else ExceptionKind.HOLIDAY
        self.kind_var = tk.StringVar(value=RULE_LABELS[initial_kind])
        self.start_var = tk.StringVar(value=(rule.start if rule else date.today()).strftime("%d.%m.%Y"))
        self.end_var = tk.StringVar(value=(rule.end if rule else date.today()).strftime("%d.%m.%Y"))
        self.target_var = tk.StringVar(value=WEEKDAYS[rule.target_weekday] if rule and rule.target_weekday is not None else WEEKDAYS[0])

        card = _dialog_card(self, 680, 760)
        _dialog_title(
            card,
            "İstisnayı düzenle" if rule else "Tatil veya istisna ekle",
            "Tatil, tören, sınav, kısaltılmış gün veya telafi gününü tanımlayın. Tarihleri gg.aa.yyyy biçiminde yazın.",
        )
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=26, pady=(10, 22))
        _primary_button(buttons, "Kaydet", self._save, 120).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy, 100).pack(side="right", padx=(0, 10))

        self._bind_submit(self._save)

        # Küçük ekranda gövde kayar; Kaydet ve İptal her zaman görünür.
        body = ctk.CTkScrollableFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14)
        form = ctk.CTkFrame(body, fg_color="transparent")
        form.pack(fill="x", padx=12)
        form.grid_columnconfigure((1, 3), weight=1, uniform="alan")
        fields = (
            ("Ad", ctk.CTkEntry(form, textvariable=self.name_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Tür", ctk.CTkComboBox(form, variable=self.kind_var, values=[RULE_LABELS[item] for item in ExceptionKind], state="readonly", command=lambda _selected: self._render_kind(), height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
            ("Başlangıç", ctk.CTkEntry(form, textvariable=self.start_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Bitiş", ctk.CTkEntry(form, textvariable=self.end_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Telafi günü", ctk.CTkComboBox(form, variable=self.target_var, values=list(WEEKDAYS), state="readonly", height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
        )
        # Tarihler ve tür/telafi günü yan yana: olay listesi küçük ekranda da görünür.
        for (label, widget), (row, column) in zip(fields, ((0, 0), (1, 0), (2, 0), (2, 2), (1, 2))):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=column, sticky="w", pady=5, padx=(18 if column else 0, 12))
            widget.grid(row=row, column=column + 1, columnspan=3 if row == 0 else 1, sticky="ew", pady=5)
        self.target_box = fields[-1][1]
        self.kind_note = ctk.CTkLabel(
            form,
            text="",
            anchor="w",
            justify="left",
            wraplength=520,
            text_color=MUTED,
            font=ui_font(12),
        )
        self.kind_note.grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))

        events_card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=12, border_width=1, border_color=BORDER)
        events_card.pack(fill="both", expand=True, padx=12, pady=(14, 6))
        ctk.CTkLabel(events_card, text="Özel gün olayları", anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).pack(fill="x", padx=14, pady=(12, 4))
        toolbar = ctk.CTkFrame(events_card, fg_color="transparent")
        toolbar.pack(fill="x", padx=14, pady=(0, 8))
        self.event_buttons = (
            _secondary_button(toolbar, "Olay ekle", self._add_event, 100),
            _secondary_button(toolbar, "Düzenle", self._edit_event, 90),
            _secondary_button(toolbar, "Sil", self._delete_event, 64),
            _secondary_button(toolbar, "Haftalık günü kopyala", self._copy_weekday, 172),
        )
        for index, button in enumerate(self.event_buttons):
            button.pack(side="left" if index < 3 else "right", padx=(0, 8) if index < 3 else 0)
        self.event_table = DataTable(
            events_card,
            (("time", "Saat", 60, False), ("type", "Tür", 140, True), ("label", "Açıklama", 190, True), ("sound", "Ses", 150, True)),
            style="Compact.Treeview",
            height=6,
            border=False,
        )
        self.event_table.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.event_tree = self.event_table.tree
        self.event_tree.bind("<Double-1>", lambda event: self._edit_event() if self.event_tree.identify_row(event.y) else None)
        self._refresh_events()
        self._render_kind()

    def _kind(self) -> ExceptionKind:
        return RULES_BY_LABEL[self.kind_var.get()]

    def _render_kind(self) -> None:
        """Türe göre yalnız anlamlı alanlar etkindir: tatil ve telafi günü olay taşımaz."""
        kind = self._kind()
        takes_events = kind not in (ExceptionKind.HOLIDAY, ExceptionKind.MAKEUP)
        for button in self.event_buttons:
            button.configure(state="normal" if takes_events else "disabled")
        self.target_box.configure(state="readonly" if kind is ExceptionKind.MAKEUP else "disabled")
        self.kind_note.configure(
            text={
                ExceptionKind.HOLIDAY: "Bu tarihlerde hiç zil çalmaz; aşağıdaki olaylar kullanılmaz.",
                ExceptionKind.MAKEUP: "Bu tarihlerde, seçtiğiniz hafta gününün programı uygulanır; aşağıdaki olaylar kullanılmaz.",
            }.get(kind, "Bu tarihlerde haftalık program yerine yalnız aşağıdaki olaylar çalar.")
        )

    def _save(self) -> None:
        try:
            kind = RULES_BY_LABEL[self.kind_var.get()]
            try:
                start = _parse_turkish_date(self.start_var.get())
                end = _parse_turkish_date(self.end_var.get())
            except ValueError:
                raise ValueError("Tarihleri gg.aa.yyyy biçiminde yazın (ör. 23.04.2027).")
            if end < start:
                raise ValueError("Bitiş tarihi başlangıçtan önce olamaz.")
            if not self.name_var.get().strip():
                raise ValueError("İstisna adı boş bırakılamaz.")
            target = WEEKDAYS.index(self.target_var.get()) if kind is ExceptionKind.MAKEUP else None
            takes_events = kind not in (ExceptionKind.HOLIDAY, ExceptionKind.MAKEUP)
            events = sort_specs(self.events) if takes_events else ()
            if takes_events and not events:
                raise ValueError("Bu istisna türü için en az bir olay ekleyin veya haftalık günü kopyalayın.")
            if not takes_events and self.events and not messagebox.askyesno(
                "Olaylar silinecek",
                f"“{RULE_LABELS[kind]}” türünde özel gün olayı bulunmaz; eklediğiniz {len(self.events)} olay kaydedilmeyecek.\n\nDevam edilsin mi?",
                parent=self,
            ):
                return
            item = DateRule(self.name_var.get().strip(), kind, start, end, events, target, enabled=self.enabled)
        except (KeyError, ValueError) as exc:
            messagebox.showerror("Geçersiz bilgi", str(exc), parent=self)
            return
        if self.on_save(item) is False:
            return
        self.destroy()

    def _refresh_events(self) -> None:
        self.events = list(sort_specs(self.events))
        self.event_table.set_rows(_event_rows(self.events), empty="Henüz olay yok.")

    def _selected_event_index(self) -> int | None:
        selected = self.event_tree.selection()
        if not selected:
            messagebox.showinfo("Seçim gerekli", "Önce özel gün olayını seçin.", parent=self)
            return None
        return int(selected[0])

    def _add_event(self) -> None:
        def save(event: EventSpec) -> None:
            self.events.append(event)
            self._refresh_events()
        EventEditor(self, None, save)

    def _edit_event(self) -> None:
        index = self._selected_event_index()
        if index is None:
            return
        def save(event: EventSpec) -> None:
            self.events[index] = event
            self._refresh_events()
        EventEditor(self, self.events[index], save)

    def _delete_event(self) -> None:
        index = self._selected_event_index()
        if index is None:
            return
        del self.events[index]
        self._refresh_events()

    def _copy_weekday(self) -> None:
        try:
            day = _parse_turkish_date(self.start_var.get())
        except ValueError:
            messagebox.showerror("Geçersiz tarih", "Önce geçerli başlangıç tarihini gg.aa.yyyy biçiminde yazın.", parent=self)
            return
        copied = list(self.weekly_schedule.get(day.weekday(), ()))
        if not copied:
            messagebox.showinfo("Kopyalanacak zil yok", f"{WEEKDAYS[day.weekday()]} gününün haftalık programında zil yok; liste değiştirilmedi.", parent=self)
            return
        if self.events and not messagebox.askyesno(
            "Olaylar değiştirilecek",
            f"Listedeki {len(self.events)} olay silinip {WEEKDAYS[day.weekday()]} programıyla değiştirilsin mi?",
            parent=self,
        ):
            return
        self.events = copied
        self._refresh_events()


class ExtraEventsDialog(SafeModalToplevel):
    """Ders akışı dışındaki elle eklenen olayları listeler, ekler ve siler."""

    def __init__(
        self,
        parent: tk.Misc,
        weekday_name: str,
        events: tuple[EventSpec, ...],
        on_change: Callable[[tuple[EventSpec, ...]], bool],
    ) -> None:
        super().__init__(parent)
        self.title(f"Ek olaylar — {weekday_name}")
        self.on_change = on_change
        self.events = list(events)
        card = _dialog_card(self, 660, 540)
        _dialog_title(
            card,
            f"Ek olaylar — {weekday_name}",
            "Anons, tören ve özel ziller burada yönetilir; ders akışı yeniden "
            "üretildiğinde bu olaylar korunur.",
        )
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=26, pady=(10, 22))
        _secondary_button(buttons, "Kapat", self.destroy, 100).pack(side="right")
        toolbar = ctk.CTkFrame(card, fg_color="transparent")
        toolbar.pack(fill="x", padx=26, pady=(0, 8))
        _primary_button(toolbar, "Olay ekle", self._add, 110).pack(side="left")
        _secondary_button(toolbar, "Düzenle", self._edit, 96).pack(side="left", padx=8)
        _secondary_button(toolbar, "Sil", self._delete, 70).pack(side="left")
        self.table = DataTable(
            card,
            (("time", "Saat", 60, False), ("type", "Tür", 140, True), ("label", "Açıklama", 200, True), ("sound", "Ses", 160, True)),
            style="Compact.Treeview",
            height=8,
        )
        self.table.pack(fill="both", expand=True, padx=26, pady=(0, 6))
        self.tree = self.table.tree
        self.tree.bind("<Double-1>", lambda event: self._edit() if self.tree.identify_row(event.y) else None)
        self._refresh()

    def _refresh(self) -> None:
        self.events = list(sort_specs(self.events))
        self.table.set_rows(_event_rows(self.events), empty="Bu gün için ek olay yok.")

    def _selected_index(self) -> int | None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Seçim gerekli", "Önce listeden bir olay seçin.", parent=self)
            return None
        return int(selected[0])

    def _apply(self, updated: list[EventSpec]) -> bool:
        saved = bool(self.on_change(sort_specs(updated)))
        if saved:
            self.events = list(updated)
        self._refresh()
        return saved

    def _add(self) -> None:
        EventEditor(self, None, lambda event: self._apply([*self.events, event]))

    def _edit(self) -> None:
        index = self._selected_index()
        if index is None:
            return

        def save(event: EventSpec) -> bool:
            updated = list(self.events)
            updated[index] = event
            return self._apply(updated)

        EventEditor(self, self.events[index], save)

    def _delete(self) -> None:
        index = self._selected_index()
        if index is None:
            return
        updated = list(self.events)
        del updated[index]
        self._apply(updated)


class InitialSetupDialog(SafeModalToplevel):
    """İlk açılışta yalnız okul kimliğini ve ses çıkışını sorar.

    Zil saatleri burada sorulmaz: ders akışı, "Ders zilleri" sayfasında tam gün
    ya da ikili eğitim seçilerek kurulur. İlk kurulumda hem okul bilgisi hem
    zil düzeni istendiğinde, sonradan ikili eğitime geçen okullarda varsayılan
    saatler kalıyor ve oturumlar çakışıyordu.
    """

    def __init__(self, parent: tk.Misc, devices: tuple[str, ...]) -> None:
        super().__init__(parent)
        self.title("Okul Zili — İlk kurulum")
        apply_window_icon(self)
        self.geometry("640x620")
        self.minsize(520, 560)
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.result: SchoolConfig | None = None
        self.school_var = tk.StringVar(value="Okulumuz")
        self.device_var = tk.StringVar(value="varsayilan")

        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=24, pady=24)
        self._brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(52, 52))
        ctk.CTkLabel(card, text="", image=self._brand_image, width=52, height=52).pack(pady=(26, 8))
        _dialog_title(
            card,
            "Okulunuzu tanıyalım",
            "Şimdilik yalnız okul bilgisi yeterli. Zil saatlerini az sonra "
            "\"Ders zilleri\" sayfasından tam gün veya ikili eğitim seçerek "
            "oluşturacaksınız.",
        )
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=26, pady=(12, 24))
        _primary_button(buttons, "Kurulumu tamamla", self._save, 170).pack(side="right")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=26)
        form.grid_columnconfigure(1, weight=1)
        fields = (
            (
                "Okul adı",
                ctk.CTkEntry(form, textvariable=self.school_var, height=42, corner_radius=10, fg_color=INPUT, border_color=BORDER),
            ),
            (
                "Zil ses çıkışı",
                ctk.CTkComboBox(
                    form,
                    variable=self.device_var,
                    values=list(("varsayilan", *devices)),
                    state="readonly",
                    height=42,
                    corner_radius=10,
                    fg_color=INPUT,
                    border_color=BORDER,
                    button_color=TEAL,
                ),
            ),
        )
        for row, (label, widget) in enumerate(fields):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(
                row=row, column=0, sticky="w", padx=(0, 16), pady=8
            )
            widget.grid(row=row, column=1, sticky="ew", pady=8)
        self._first_field = fields[0][1]
        info = ctk.CTkFrame(card, fg_color=INFO_BG, corner_radius=12)
        info.pack(fill="x", padx=26, pady=(18, 0))
        ctk.CTkLabel(
            info,
            text=(
                "Başlangıç için 08:20'de başlayan 8 derslik hafta içi programı "
                "kurulur. Ders zilleri sayfasındaki “Sıfırla ve yeniden oluştur” "
                "düğmesi bu saatleri tümüyle silip okulunuza göre yeniden kurar."
            ),
            text_color=INFO_TEXT,
            justify="left",
            anchor="w",
            wraplength=470,
            font=ui_font(12),
        ).pack(fill="x", padx=14, pady=12)
        self.protocol("WM_DELETE_WINDOW", self._use_defaults)
        self.bind("<Return>", lambda event: self._save())

    def _new_config(self, school_name: str, device: str) -> SchoolConfig:
        year = date.today().year if date.today().month >= 7 else date.today().year - 1
        config = build_school_config(school_name=school_name, selected_device=device)
        return replace(config, academic_calendar=academic_calendar_template(year))

    def _use_defaults(self) -> None:
        # Pencere çarpıyla kapatılırsa kurulum durmaz: girilmiş okul adı varsa
        # korunur, yoksa varsayılan bilgiyle devam edilir.
        self.result = self._new_config(
            self.school_var.get().strip() or "Okulumuz",
            self.device_var.get().strip() or "varsayilan",
        )
        self.destroy()

    def _save(self) -> None:
        school_name = self.school_var.get().strip()
        if not school_name:
            messagebox.showerror(
                "Geçersiz okul bilgisi", "Okul adı boş bırakılamaz.", parent=self
            )
            return
        self.result = self._new_config(
            school_name, self.device_var.get().strip() or "varsayilan"
        )
        self.destroy()


class PinDialog(SafeModalToplevel):
    """PIN oluşturma/değiştirme penceresi.

    Eski ``simpledialog`` kutularının yerini alır: tek pencerede iki alan,
    satır içi doğrulama ve uygulamanın geri kalanıyla aynı kart tasarımı.
    """

    def __init__(
        self,
        parent: tk.Misc,
        role: str = "yonetici",
        *,
        first_run: bool = False,
    ) -> None:
        super().__init__(parent)
        self.role = role
        self.minimum = 6 if role == "yonetici" else 4
        self.result: str | None = None
        self.title("Okul Zili — PIN")
        apply_window_icon(self)
        self.geometry("520x610")
        self.minsize(460, 560)
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.pin_var = tk.StringVar()
        self.repeat_var = tk.StringVar()

        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=20, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=30, pady=30)
        self._brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(52, 52))
        ctk.CTkLabel(card, text="", image=self._brand_image, width=52, height=52).pack(pady=(26, 10))
        heading = (
            "Yönetici PIN'i oluşturun"
            if first_run
            else f"{ROLE_LABELS.get(role, role)} PIN'i"
        )
        description = (
            "Zil programını yalnız PIN bilen kişiler değiştirebilir. "
            "PIN bu bilgisayarda şifrelenerek saklanır, hiçbir yere gönderilmez."
            if first_run
            else "Yeni PIN'i iki kez girin. PIN bu bilgisayarda şifrelenerek saklanır."
        )
        ctk.CTkLabel(card, text=heading, text_color=INK, font=display_font(22)).pack()
        ctk.CTkLabel(
            card,
            text=description,
            text_color=MUTED,
            justify="left",
            wraplength=360,
            font=ui_font(12),
        ).pack(pady=(6, 18))
        ctk.CTkLabel(card, text="PIN", text_color=INK_SUBTLE, anchor="w", font=ui_font(12, "bold")).pack(fill="x", padx=28)
        pin_entry = ctk.CTkEntry(
            card,
            textvariable=self.pin_var,
            show="●",
            height=44,
            corner_radius=10,
            fg_color=INPUT,
            border_color=BORDER,
        )
        pin_entry.pack(fill="x", padx=28, pady=(5, 12))
        ctk.CTkLabel(card, text="PIN (tekrar)", text_color=INK_SUBTLE, anchor="w", font=ui_font(12, "bold")).pack(fill="x", padx=28)
        repeat_entry = ctk.CTkEntry(
            card,
            textvariable=self.repeat_var,
            show="●",
            height=44,
            corner_radius=10,
            fg_color=INPUT,
            border_color=BORDER,
        )
        repeat_entry.pack(fill="x", padx=28, pady=(5, 8))
        self.message_label = ctk.CTkLabel(
            card,
            text=f"PIN yalnızca rakamlardan oluşur ve {self.minimum}–12 hane uzunluğundadır.",
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=380,
            font=ui_font(12),
        )
        self.message_label.pack(fill="x", padx=28, pady=(0, 14))
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=28, pady=(0, 26))
        ctk.CTkButton(
            buttons,
            text="Vazgeç",
            command=self.destroy,
            height=44,
            corner_radius=10,
            fg_color=SURFACE,
            hover_color=HOVER,
            text_color=INK_SUBTLE,
            border_width=1,
            border_color=BORDER,
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        ctk.CTkButton(
            buttons,
            text="PIN'i kaydet",
            command=self._save,
            height=44,
            corner_radius=10,
            fg_color=ACCENT_STRONG,
            hover_color=ACCENT_HOVER,
            text_color="#FFFFFF",
        ).pack(side="left", fill="x", expand=True, padx=(5, 0))
        self.bind("<Return>", lambda event: self._save())
        self._first_field = pin_entry

    def _warn(self, message: str) -> None:
        self.message_label.configure(text=message, text_color=CRITICAL)

    def _save(self) -> None:
        pin = self.pin_var.get().strip()
        repeat = self.repeat_var.get().strip()
        if not pin.isdigit() or not self.minimum <= len(pin) <= 12:
            self._warn(f"PIN {self.minimum}–12 rakamdan oluşmalıdır.")
            return
        if pin != repeat:
            self._warn("Girilen iki PIN aynı değil. Lütfen yeniden deneyin.")
            self.repeat_var.set("")
            return
        self.result = pin
        self.destroy()


class LoginDialog(SafeModalToplevel):
    def __init__(
        self,
        parent: tk.Misc,
        auth: AuthRepository,
        throttle: LoginThrottle | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Okul Zili — Giriş")
        # The action row used to fall below the fixed 410 px client area on
        # Windows systems using display scaling.  Keep enough intrinsic room
        # for the complete form and still allow the user to enlarge it.
        self.geometry("500x540")
        self.minsize(460, 510)
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.auth = auth
        self.throttle = throttle
        self.result: str | None = None
        roles = auth.configured_roles()
        # Kullanıcı ham kimlik değil profil adını görür.
        self._roles_by_label = {ROLE_LABELS.get(role, role): role for role in roles}
        self.role_var = tk.StringVar(value=next(iter(self._roles_by_label)))
        self.pin_var = tk.StringVar()
        form = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=20, border_width=1, border_color=BORDER)
        form.pack(fill="both", expand=True, padx=34, pady=34)
        self._brand_image = ctk.CTkImage(light_image=load_brand_image(), dark_image=load_brand_image(), size=(56, 56))
        ctk.CTkLabel(form, text="", image=self._brand_image, width=56, height=56).pack(pady=(28, 12))
        ctk.CTkLabel(form, text="Tekrar hoş geldiniz", text_color=INK, font=display_font(22)).pack()
        ctk.CTkLabel(form, text="Devam etmek için profilinizi seçip PIN'inizi girin.", text_color=MUTED, font=ui_font(12), wraplength=320).pack(pady=(4, 18))
        ctk.CTkLabel(form, text="Profil", text_color=INK_SUBTLE, anchor="w", font=ui_font(12, "bold")).pack(fill="x", padx=28)
        ctk.CTkComboBox(form, variable=self.role_var, values=list(self._roles_by_label), state="readonly", height=44, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=ACCENT_STRONG).pack(fill="x", padx=28, pady=(5, 12))
        ctk.CTkLabel(form, text="PIN", text_color=INK_SUBTLE, anchor="w", font=ui_font(12, "bold")).pack(fill="x", padx=28)
        pin_entry = ctk.CTkEntry(form, textvariable=self.pin_var, show="●", height=44, corner_radius=10, fg_color=SURFACE, border_color=BORDER)
        pin_entry.pack(fill="x", padx=28, pady=(5, 16))
        buttons = ctk.CTkFrame(form, fg_color="transparent")
        buttons.pack(fill="x", padx=28, pady=(0, 24))
        ctk.CTkButton(buttons, text="Kapat", command=self.destroy, height=42, corner_radius=10, fg_color=SURFACE, hover_color=HOVER, text_color=INK_SUBTLE, border_width=1, border_color=BORDER).pack(side="left", fill="x", expand=True, padx=(0, 5))
        ctk.CTkButton(buttons, text="Giriş yap", command=self._login, height=44, corner_radius=10, fg_color=ACCENT_STRONG, hover_color=ACCENT_HOVER, text_color="#FFFFFF").pack(side="left", fill="x", expand=True, padx=(5, 0))
        self.bind("<Return>", lambda event: self._login())
        self._first_field = pin_entry

    def _login(self) -> None:
        role = self._roles_by_label[self.role_var.get()]
        pin = self.pin_var.get()
        if self.throttle is not None:
            # Bekleme denetimi, doğrulama ve sonucun kaydı tek atomik adımdır (U1).
            verified, wait = self.throttle.attempt(role, lambda: self.auth.verify(role, pin))
            if wait > 0:
                messagebox.showwarning(
                    "Bekleme süresi",
                    f"Çok sayıda hatalı deneme yapıldı. {wait} saniye sonra yeniden deneyin.",
                    parent=self,
                )
                return
        else:
            verified = self.auth.verify(role, pin)
        if not verified:
            messagebox.showerror("Giriş başarısız", "Profil veya PIN yanlış.", parent=self)
            self.pin_var.set("")
            return
        self.result = role
        self.destroy()


class ProfileManager(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, auth: AuthRepository) -> None:
        super().__init__(parent)
        self.title("PIN profilleri")
        self.geometry("620x420")
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.auth = auth
        self.frame = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        self.frame.pack(fill="both", expand=True, padx=24, pady=24)
        self._render()

    def _render(self) -> None:
        for child in self.frame.winfo_children():
            child.destroy()
        self.frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.frame, text="PIN profilleri", text_color=INK, font=display_font(22)).grid(row=0, column=0, columnspan=3, sticky="w", padx=24, pady=(22, 2))
        ctk.CTkLabel(self.frame, text="Yetki düzeylerinin giriş kodlarını buradan yönetin.", text_color=MUTED, font=ui_font(12)).grid(row=1, column=0, columnspan=3, sticky="w", padx=24, pady=(0, 16))
        for row, (role, label) in enumerate(ROLE_LABELS.items(), start=1):
            configured = self.auth.profiles[role].configured
            actual_row = row + 1
            ctk.CTkLabel(self.frame, text=label, text_color=INK, font=ui_font(12, "bold")).grid(row=actual_row, column=0, sticky="w", padx=(24, 12), pady=9)
            ctk.CTkLabel(self.frame, text="●  PIN ayarlı" if configured else "○  PIN ayarlanmamış", text_color=TEAL if configured else MUTED).grid(row=actual_row, column=1, sticky="w", padx=12)
            _secondary_button(self.frame, "PIN değiştir" if configured else "PIN ayarla", lambda selected=role: self._set_pin(selected), 120).grid(row=actual_row, column=2, padx=(12, 24), pady=7)
        _primary_button(self.frame, "Kapat", self.destroy, 110).grid(row=6, column=0, columnspan=3, sticky="e", padx=24, pady=(16, 22))

    def _set_pin(self, role: str) -> None:
        dialog = PinDialog(self, role)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        try:
            self.auth.set_pin(role, dialog.result)
        except ValueError as exc:
            messagebox.showerror("Geçersiz PIN", str(exc), parent=self)
            return
        except OSError as exc:
            messagebox.showerror("PIN kaydedilemedi", f"Diske yazılamadı; önceki PIN geçerli kaldı.\n\n{exc}", parent=self)
            return
        self._render()


class SoundTestDialog(SafeModalToplevel):
    # Önce her gün çalan ziller; tatbikat ve ikaz sesleri listenin sonundadır.
    FIRST_SOUNDS = ("ogrenci", "ogretmen", "teneffus")

    def __init__(
        self,
        parent: tk.Misc,
        sound_ids: list[str],
        on_play: Callable[[str], None],
        on_complete: Callable[[], None],
        on_stop: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Kurulum sonrası ses testi")
        self.geometry("650x650")
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.on_complete = on_complete
        frame = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        frame.pack(fill="both", expand=True, padx=24, pady=24)
        _dialog_title(frame, "Ses testi", "Her zil türünü sırayla dinleyin. Amplifikatör seviyesini düşükten başlayarak ayarlayın.")
        footer = ctk.CTkFrame(frame, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=26, pady=(0, 24))
        _primary_button(footer, "Testi tamamla", self._complete, 145).pack(side="right")
        if on_stop is not None:
            # Kipli pencere ana penceredeki düğmeyi kilitler; ses buradan da kesilebilmelidir.
            stop = _secondary_button(footer, "Sesi durdur", on_stop, 130)
            stop.configure(text_color=CRITICAL, border_color=CRITICAL)
            stop.pack(side="left")
        sounds = ctk.CTkScrollableFrame(frame, fg_color=SURFACE, corner_radius=12, border_width=1, border_color=BORDER)
        sounds.pack(fill="both", expand=True, padx=26, pady=(0, 16))
        sounds.grid_columnconfigure(0, weight=1)
        catalog = {item.sound_id: index for index, item in enumerate(SOUND_DEFINITIONS)}
        ordered = sorted(
            sound_ids,
            key=lambda item: (
                self.FIRST_SOUNDS.index(item) if item in self.FIRST_SOUNDS else len(self.FIRST_SOUNDS),
                catalog.get(item, len(catalog)),
                item,
            ),
        )
        for row, sound_id in enumerate(ordered):
            label = SOUND_BY_ID[sound_id].label if sound_id in SOUND_BY_ID else sound_id
            ctk.CTkLabel(sounds, text=label, anchor="w", text_color=INK, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="ew", padx=14, pady=8)
            _secondary_button(sounds, "Dinle", lambda selected=sound_id: on_play(selected), 105).grid(row=row, column=1, padx=14, pady=8)
        self.protocol("WM_DELETE_WINDOW", self._complete)

    def _complete(self) -> None:
        try:
            self.on_complete()
        except OSError as exc:
            # İşaret dosyası yazılamasa da pencere kapanır; aksi hâlde her
            # yönetici girişinde yeniden açılırdı (7.8).
            messagebox.showwarning("Ses testi", f"Test kaydı yazılamadı: {exc}", parent=self)
        self.destroy()


class SettingsDialog(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, config: SchoolConfig, devices: tuple[str, ...], on_save: Callable[[str, bool, str, str | None, int, int, bool, bool], None]) -> None:
        super().__init__(parent)
        self.title("Okul ve cihaz ayarları")
        self.geometry("690x780")
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.on_save = on_save
        self.school_var = tk.StringVar(value=config.school_name)
        self.preparation_var = tk.BooleanVar(value=config.preparation_enabled)
        self.time_check_var = tk.BooleanVar(value=config.time_check_enabled)
        self.update_check_var = tk.BooleanVar(value=config.update_check_enabled)
        self.device_var = tk.StringVar(value=config.selected_device)
        self.announcement_device_var = tk.StringVar(
            value=config.announcement_device or "zil ile aynı"
        )
        self.grace_var = tk.StringVar(value=str(config.grace_seconds))
        self.bell_volume_var = tk.DoubleVar(value=config.bell_volume)
        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=24, pady=24)
        _dialog_title(card, "Okul ve cihaz ayarları", "Okul kimliğini, zil davranışını ve kullanılacak ses çıkışlarını yönetin.")
        # Düğmeler önce yerleşir, gövde kayar: ekran ölçeği büyük ya da ekran
        # küçük olsa da Kaydet ve İptal görünür kalır.
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=26, pady=(12, 22))
        _primary_button(buttons, "Kaydet", self._save, 120).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy, 100).pack(side="right", padx=(0, 10))
        self._bind_submit(self._save)
        form = ctk.CTkScrollableFrame(card, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=(20, 14))
        form.grid_columnconfigure(1, weight=1)
        fields = (
            ("Okul adı", ctk.CTkEntry(form, textvariable=self.school_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            # Cihaz adları yalnız listeden seçilir: yazım hatası tüm zilleri
            # yedek bipe düşürürdü (7.5). Kayıtlı ad artık listede yoksa yine
            # de görüntülenir; kullanıcı yeni bir cihaz seçebilir.
            ("Zil ses çıkışı", ctk.CTkComboBox(form, variable=self.device_var, values=list(dict.fromkeys(("varsayilan", *devices, config.selected_device))), state="readonly", height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
            ("Anons ses çıkışı", ctk.CTkComboBox(form, variable=self.announcement_device_var, values=list(dict.fromkeys(("zil ile aynı", "varsayilan", *devices, *((config.announcement_device,) if config.announcement_device else ())))), state="readonly", height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
            ("Kaçırılan zil toleransı (sn)", ctk.CTkEntry(form, textvariable=self.grace_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
        )
        for row, (label, widget) in enumerate(fields):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=9)
            widget.grid(row=row, column=1, sticky="ew", pady=9)
        volume_row = ctk.CTkFrame(form, fg_color=SURFACE_ALT, corner_radius=10)
        volume_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 4))
        volume_row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(volume_row, text="Zil ses düzeyi", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=0, column=0, padx=(14, 12), pady=12)
        self.bell_volume_label = ctk.CTkLabel(volume_row, text=f"%{config.bell_volume}", width=46, text_color=INK, font=ui_font(12, "bold"))
        self.bell_volume_label.grid(row=0, column=2, padx=(10, 14), pady=12)
        ctk.CTkSlider(
            volume_row,
            from_=0,
            to=100,
            number_of_steps=20,
            variable=self.bell_volume_var,
            command=lambda value: self.bell_volume_label.configure(text=f"%{int(round(value))}"),
            progress_color=TEAL,
            button_color=ACCENT_STRONG,
            button_hover_color=ACCENT_HOVER,
        ).grid(row=0, column=1, sticky="ew", pady=12)
        ctk.CTkSwitch(form, text="Öğrenci ve öğretmen zili ayrı çalsın", variable=self.preparation_var, progress_color=TEAL, button_hover_color=TEAL_HOVER, text_color=INK).grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 4))
        ctk.CTkSwitch(form, text="İnternet varsa sistem saatini zaman sunucusuyla karşılaştır (yalnız uyarır)", variable=self.time_check_var, progress_color=TEAL, button_hover_color=TEAL_HOVER, text_color=INK).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 4))
        # Yalnız sürüm numarası okunur; okul/kişi bilgisi gönderilmez (update_check.py).
        ctk.CTkSwitch(form, text="Haftada bir okulapp.org'dan yeni sürüm olup olmadığını denetle", variable=self.update_check_var, progress_color=TEAL, button_hover_color=TEAL_HOVER, text_color=INK).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 8))
        info = ctk.CTkFrame(form, fg_color=SUCCESS_BG, corner_radius=10)
        info.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ctk.CTkLabel(info, text="USB ses kartını adına göre seçerseniz, çıkarıldığında sistem kontrolü kritik uyarı verir.", text_color=SUCCESS, justify="left", wraplength=550).pack(fill="x", padx=14, pady=12)

    def _save(self) -> None:
        try:
            grace = _parse_whole_number("Kaçırılan zil toleransı", self.grace_var.get())
            if not 0 <= grace <= 3600:
                raise ValueError("Tolerans 0–3600 saniye arasında olmalıdır.")
            school = self.school_var.get().strip()
            device = self.device_var.get().strip()
            announcement_device_text = self.announcement_device_var.get().strip()
            if not school or not device:
                raise ValueError("Okul adı ve ses çıkışı boş bırakılamaz.")
        except ValueError as exc:
            messagebox.showerror("Geçersiz ayar", str(exc), parent=self)
            return
        announcement_device = (
            None if announcement_device_text == "zil ile aynı" else announcement_device_text
        )
        saved = self.on_save(
            school,
            self.preparation_var.get(),
            device,
            announcement_device,
            grace,
            int(round(self.bell_volume_var.get())),
            self.time_check_var.get(),
            self.update_check_var.get(),
        )
        if saved is False:
            # Yazılamadı: girilen değerler kaybolmasın.
            return
        self.destroy()


class LessonTimesDialog(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, lesson_no: int, student: EventSpec | None, teacher: EventSpec, lesson_end: EventSpec | None, on_save: Callable[[EventSpec | None, EventSpec, EventSpec | None], object], not_before: time | None = None, not_after: time | None = None) -> None:
        super().__init__(parent)
        # Aynı oturumdaki komşu derslerin sınırları: ders, komşusunun içine taşınamaz.
        self.not_before = not_before
        self.not_after = not_after
        self.title(f"{lesson_no}. ders saatleri")
        self.resizable(True, True)
        self.student = student
        self.teacher = teacher
        self.lesson_end = lesson_end
        self.on_save = on_save
        self.student_var = tk.StringVar(value=student.at.strftime("%H:%M") if student else "")
        self.teacher_var = tk.StringVar(value=teacher.at.strftime("%H:%M"))
        self.end_var = tk.StringVar(value=lesson_end.at.strftime("%H:%M") if lesson_end else "")
        card = _dialog_card(self, 500, 410)
        _dialog_title(card, f"{lesson_no}. ders saatleri", "Bu değişiklik yalnızca seçili güne uygulanır. Otomatik hesaplama yeniden çalıştırılırsa üzerine yazılır.")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=26)
        form.grid_columnconfigure(1, weight=1)
        for row, (label, variable) in enumerate((("Öğrenci zili (SS:DD)", self.student_var), ("Öğretmen zili (SS:DD)", self.teacher_var), ("Ders bitişi (SS:DD)", self.end_var))):
            ctk.CTkLabel(form, text=label, text_color=INK, anchor="w").grid(row=row, column=0, sticky="w", padx=(0, 16), pady=8)
            ctk.CTkEntry(form, textvariable=variable, height=40, corner_radius=9, fg_color=INPUT, border_color=BORDER).grid(row=row, column=1, sticky="ew", pady=8)
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(12, 22))
        self._bind_submit(self._save)
        _primary_button(buttons, "Kaydet", self._save).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy).pack(side="right", padx=(0, 8))

    def _save(self) -> None:
        try:
            teacher_at = parse_clock(self.teacher_var.get())
            end_at = parse_clock(self.end_var.get()) if self.end_var.get().strip() else None
            student_at = parse_clock(self.student_var.get()) if self.student_var.get().strip() else None
            if end_at and end_at <= teacher_at:
                raise ValueError("Ders bitişi öğretmen zilinden sonra olmalıdır.")
            if student_at and student_at > teacher_at:
                raise ValueError("Öğrenci zili öğretmen zilinden sonra olamaz.")
            if self.not_before and (student_at or teacher_at) < self.not_before:
                raise ValueError(f"Bu ders, önceki dersin bitişinden ({self.not_before:%H:%M}) önce başlayamaz.")
            if self.not_after and (end_at or teacher_at) > self.not_after:
                raise ValueError(f"Bu ders, sonraki dersin zilinden ({self.not_after:%H:%M}) sonra bitemez.")
        except ValueError as exc:
            messagebox.showerror("Geçersiz saat", str(exc), parent=self)
            return
        student = replace(self.student, at=student_at) if self.student and student_at else None
        teacher = replace(self.teacher, at=teacher_at)
        lesson_end = replace(self.lesson_end, at=end_at) if self.lesson_end and end_at else None
        if self.on_save(student, teacher, lesson_end) is False:
            return
        self.destroy()


class CopyScheduleDialog(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, source_day: int, on_apply: Callable[[tuple[int, ...]], None]) -> None:
        super().__init__(parent)
        self.title("Programı günlere uygula")
        apply_window_icon(self)
        self.on_apply = on_apply
        self.variables: dict[int, tk.BooleanVar] = {}
        card = _dialog_card(self, 470, 450)
        _dialog_title(card, f"{WEEKDAYS[source_day]} programını uygula", "Hedef günlerdeki program ve hesaplama değerleri kaynak günle değiştirilecektir.")
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=26)
        for day in range(5):
            if day == source_day:
                continue
            variable = tk.BooleanVar(value=True)
            self.variables[day] = variable
            ctk.CTkCheckBox(body, text=WEEKDAYS[day], variable=variable, checkbox_width=20, checkbox_height=20, corner_radius=5, fg_color=TEAL, hover_color=TEAL_HOVER, text_color=INK).pack(anchor="w", pady=7)
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(12, 24))
        self._bind_submit(self._apply)
        _primary_button(buttons, "Seçilenlere uygula", self._apply, 160).pack(side="right")
        _secondary_button(buttons, "Tüm günlere uygula", self._apply_all, 145).pack(side="right", padx=(0, 8))
        _secondary_button(buttons, "İptal", self.destroy).pack(side="right", padx=(0, 8))

    def _run_apply(self, targets: tuple[int, ...]) -> None:
        try:
            self.on_apply(targets)
        except (ConfigError, ValueError) as exc:
            messagebox.showerror("Program uygulanamadı", str(exc), parent=self)
            self.lift()
            return
        self.destroy()

    def _apply(self) -> None:
        selected = tuple(day for day, variable in self.variables.items() if variable.get())
        if not selected:
            messagebox.showinfo("Gün seçilmedi", "En az bir hedef gün seçin.", parent=self)
            return
        self._run_apply(selected)

    def _apply_all(self) -> None:
        self._run_apply(tuple(self.variables))


class AcademicCalendarDialog(SafeModalToplevel):
    FIELD_LABELS = (
        ("label", "Ders yılı adı"),
        ("teaching_start", "Ders yılı başlangıcı"),
        ("teaching_end", "Ders yılı bitişi"),
        ("term1_start", "1. dönem başlangıcı"),
        ("term1_end", "1. dönem bitişi"),
        ("term2_start", "2. dönem başlangıcı"),
        ("term2_end", "2. dönem bitişi"),
        ("break1_start", "1. ara tatil başlangıcı"),
        ("break1_end", "1. ara tatil bitişi"),
        ("semester_start", "Yarıyıl tatili başlangıcı"),
        ("semester_end", "Yarıyıl tatili bitişi"),
        ("break2_start", "2. ara tatil başlangıcı"),
        ("break2_end", "2. ara tatil bitişi"),
        ("ramadan_start", "Ramazan Bayramı 1. günü"),
        ("ramadan_end", "Ramazan Bayramı son günü"),
        ("sacrifice_start", "Kurban Bayramı 1. günü"),
        ("sacrifice_end", "Kurban Bayramı son günü"),
    )

    def __init__(self, parent: tk.Misc, calendar: AcademicCalendar | None, on_save: Callable[[AcademicCalendar], None]) -> None:
        super().__init__(parent)
        self.title("Akademik takvim")
        self.geometry("820x760")
        self.minsize(760, 680)
        self.configure(fg_color=CANVAS)
        self.on_save = on_save
        if calendar is None:
            year = date.today().year if date.today().month >= 7 else date.today().year - 1
            calendar = academic_calendar_template(year)
        break_map = {item.name: item for item in calendar.breaks}
        # Diğer pencerelerle aynı biçim: gg.aa.yyyy (okurken ISO da kabul edilir).
        shown = lambda value: value.strftime("%d.%m.%Y") if value else ""  # noqa: E731
        values = {
            "label": calendar.label,
            "teaching_start": shown(calendar.teaching_start), "teaching_end": shown(calendar.teaching_end),
            "term1_start": shown(calendar.term1_start), "term1_end": shown(calendar.term1_end),
            "term2_start": shown(calendar.term2_start), "term2_end": shown(calendar.term2_end),
            "break1_start": shown(break_map["1. ara tatil"].start) if "1. ara tatil" in break_map else "",
            "break1_end": shown(break_map["1. ara tatil"].end) if "1. ara tatil" in break_map else "",
            "semester_start": shown(break_map["Yarıyıl tatili"].start) if "Yarıyıl tatili" in break_map else "",
            "semester_end": shown(break_map["Yarıyıl tatili"].end) if "Yarıyıl tatili" in break_map else "",
            "break2_start": shown(break_map["2. ara tatil"].start) if "2. ara tatil" in break_map else "",
            "break2_end": shown(break_map["2. ara tatil"].end) if "2. ara tatil" in break_map else "",
            "ramadan_start": shown(calendar.ramadan_start),
            "ramadan_end": shown(calendar.ramadan_end),
            "sacrifice_start": shown(calendar.sacrifice_start),
            "sacrifice_end": shown(calendar.sacrifice_end),
        }
        self.variables = {key: tk.StringVar(value=values[key]) for key, _ in self.FIELD_LABELS}
        self.official_var = tk.BooleanVar(value=calendar.official_holidays_enabled)
        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=24, pady=24)
        _dialog_title(card, "Akademik takvim", "Tarihleri gg.aa.yyyy biçiminde yazın (ör. 14.09.2026). Ramazan ve Kurban arifeleri ilk günden önceki gün saat 13.00'ten itibaren otomatik uygulanır.")
        form = ctk.CTkScrollableFrame(card, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=20)
        form.grid_columnconfigure(1, weight=1)
        for row, (key, label) in enumerate(self.FIELD_LABELS):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
            ctk.CTkEntry(form, textvariable=self.variables[key], height=36, corner_radius=9, fg_color=SURFACE, border_color=BORDER).grid(row=row, column=1, sticky="ew", pady=6)
        ctk.CTkSwitch(form, text="Türkiye'deki sabit resmî tatilleri otomatik uygula", variable=self.official_var, progress_color=TEAL, text_color=INK).grid(row=len(self.FIELD_LABELS), column=0, columnspan=2, sticky="w", pady=(14, 6))
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(14, 22))
        self._bind_submit(self._save)
        _primary_button(buttons, "Takvimi kaydet", self._save, 140).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy).pack(side="right", padx=(0, 8))

    @staticmethod
    def _optional_range(name: str, start_text: str, end_text: str) -> DateRange | None:
        if not start_text and not end_text:
            return None
        if not start_text or not end_text:
            raise ValueError(f"{name} için başlangıç ve bitiş birlikte girilmelidir.")
        return DateRange(name, AcademicCalendarDialog._parse(name, start_text), AcademicCalendarDialog._parse(name, end_text))

    @staticmethod
    def _parse(label: str, text: str) -> date:
        try:
            return _parse_turkish_date(text)
        except ValueError:
            raise ValueError(f"{label}: tarihi gg.aa.yyyy biçiminde yazın (ör. 14.09.2026).") from None

    def _save(self) -> None:
        try:
            value = lambda key: self.variables[key].get().strip()
            labels = dict(self.FIELD_LABELS)
            required = lambda key: self._parse(labels[key], value(key))
            breaks = tuple(item for item in (
                self._optional_range("1. ara tatil", value("break1_start"), value("break1_end")),
                self._optional_range("Yarıyıl tatili", value("semester_start"), value("semester_end")),
                self._optional_range("2. ara tatil", value("break2_start"), value("break2_end")),
            ) if item is not None)
            optional_date = lambda key: self._parse(labels[key], value(key)) if value(key) else None
            calendar = AcademicCalendar(
                value("label"), required("teaching_start"), required("teaching_end"),
                required("term1_start"), required("term1_end"),
                required("term2_start"), required("term2_end"), breaks,
                optional_date("ramadan_start"), optional_date("ramadan_end"),
                optional_date("sacrifice_start"), optional_date("sacrifice_end"), self.official_var.get(),
            )
            errors = calendar.validate()
            # Yalnız elle girişte denetlenir; kayıtlı eski takvimler açılmaya devam eder.
            if not calendar.label:
                errors.append("Ders yılı adı boş bırakılamaz.")
            if calendar.term2_start <= calendar.term1_end:
                errors.append("2. dönem, 1. dönem bittikten sonra başlamalıdır.")
            if errors:
                raise ValueError("\n".join(dict.fromkeys(errors)))
        except ValueError as exc:
            messagebox.showerror("Geçersiz takvim", str(exc), parent=self)
            return
        if self.on_save(calendar) is False:
            return
        self.destroy()


class CeremonyDialog(SafeModalToplevel):
    def __init__(self, parent: tk.Misc, on_save: Callable[[DateRule], None]) -> None:
        super().__init__(parent)
        self.title("Tören planla")
        self.geometry("650x510")
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.on_save = on_save
        self.date_var = tk.StringVar(value=date.today().strftime("%d.%m.%Y"))
        self.time_var = tk.StringVar(value="09:00")
        self.scenario_labels = {label: key for key, label in CEREMONY_SCENARIOS.items()}
        self.scenario_var = tk.StringVar(value=next(iter(self.scenario_labels)))
        card = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=24, pady=24)
        _dialog_title(card, "Tören planla", "Hazır bir tören akışını seçin; sesler doğru sırada otomatik oynatılır.")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=26)
        form.grid_columnconfigure(1, weight=1)
        fields = (
            ("Tarih (gg.aa.yyyy)", ctk.CTkEntry(form, textvariable=self.date_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Başlangıç saati (SS:DD)", ctk.CTkEntry(form, textvariable=self.time_var, height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER)),
            ("Senaryo", ctk.CTkComboBox(form, variable=self.scenario_var, values=list(self.scenario_labels), state="readonly", height=40, corner_radius=10, fg_color=SURFACE, border_color=BORDER, button_color=TEAL)),
        )
        for row, (label, widget) in enumerate(fields):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=9)
            widget.grid(row=row, column=1, sticky="ew", pady=9)
        note = ctk.CTkFrame(card, fg_color=INFO_BG, corner_radius=10)
        note.pack(fill="x", padx=26, pady=(16, 0))
        ctk.CTkLabel(note, text="10 Kasım akışı iki dakikalık saygı duruşunu tamamlar, ardından İstiklal Marşı'nı çalar.", text_color=INFO_TEXT, justify="left", wraplength=540).pack(fill="x", padx=14, pady=12)
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(18, 24))
        self._bind_submit(self._save)
        _primary_button(buttons, "Takvime ekle", self._save, 145).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy, 100).pack(side="right", padx=(0, 10))

    def _save(self) -> None:
        try:
            try:
                day = _parse_turkish_date(self.date_var.get())
            except ValueError:
                raise ValueError("Tarihi gg.aa.yyyy biçiminde yazın (ör. 10.11.2026).") from None
            if day < date.today():
                raise ValueError("Geçmiş bir tarihe tören planlanamaz; bu tören hiç çalmazdı.")
            at = parse_clock(self.time_var.get())
            scenario = self.scenario_labels[self.scenario_var.get()]
            events = ceremony_events(scenario, at)
            name = CEREMONY_SCENARIOS[scenario]
            rule = DateRule(name, ExceptionKind.CEREMONY, day, day, events)
        except (ValueError, KeyError) as exc:
            messagebox.showerror("Geçersiz tören bilgisi", str(exc), parent=self)
            return
        if self.on_save(rule) is False:
            return
        self.destroy()


WEEKDAY_SHORT = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")


class ExamDialog(SafeModalToplevel):
    """Sınav haftası planı: günler, oturum saatleri ve anonslar.

    Kaydedilen kural ``ExceptionKind.EXAM`` türündedir; olaylar planından
    ``exam_events`` ile türetilir ve plan yeniden düzenleme için saklanır.
    """

    MAX_SLOTS = 8

    def __init__(
        self,
        parent: tk.Misc,
        rule: DateRule | None,
        weekly_lookup: Callable[[int], tuple[EventSpec, ...]],
        on_save: Callable[[DateRule], None],
        other_rules: tuple[DateRule, ...] = (),
    ) -> None:
        super().__init__(parent)
        self.title("Sınavı düzenle" if rule else "Sınav planla")
        apply_window_icon(self)
        self.on_save = on_save
        self.weekly_lookup = weekly_lookup
        # Kaydetmede pencere çakışması denetlenecek diğer kurallar; düzenlenen
        # kuralın kendisi çağıran tarafından (liste konumuyla) dışarıda bırakılır.
        self.other_rules = tuple(other_rules)
        self.enabled = rule.enabled if rule else True
        plan = rule.exam_plan if rule and rule.exam_plan else ExamPlan((ExamSlot(time(9, 0), 40),))
        today = date.today()
        self.name_var = tk.StringVar(value=rule.name if rule else "Sınav haftası")
        self.start_var = tk.StringVar(value=(rule.start if rule else today).strftime("%d.%m.%Y"))
        self.end_var = tk.StringVar(value=(rule.end if rule else today).strftime("%d.%m.%Y"))
        self.lead_var = tk.StringVar(value=str(plan.lead_minutes))
        self.keep_var = tk.BooleanVar(value=plan.keep_lesson_bells)
        self.day_vars = [tk.BooleanVar(value=day in plan.weekdays) for day in range(7)]
        self.slot_rows: list[tuple[ctk.CTkFrame, tk.StringVar, tk.StringVar]] = []
        self._preview_after: str | None = None

        card = _dialog_card(self, 760, 860)
        _dialog_title(
            card,
            "Sınavı düzenle" if rule else "Sınav planla",
            "Sınav saatlerinde ders zili yerine anons çalar: hazırlık (yerlerinizi alınız), "
            "başladı (başarılar) ve süre bitti. Sesler “Sesler ve sirenler” sayfasından değiştirilebilir.",
        )
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=26, pady=(10, 22))
        _primary_button(buttons, "Kaydet" if rule else "Takvime ekle", self._save, 140).pack(side="right")
        _secondary_button(buttons, "İptal", self.destroy).pack(side="right", padx=(0, 10))

        # Küçük ekranda pencere kırpılır ve gövde kaydırılır.
        body = ctk.CTkScrollableFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16)
        form = ctk.CTkFrame(body, fg_color="transparent")
        form.pack(fill="x", padx=10)
        form.grid_columnconfigure(1, weight=1)
        for row, (label, variable) in enumerate((
            ("Ad", self.name_var),
            ("İlk sınav günü (gg.aa.yyyy)", self.start_var),
            ("Son sınav günü (gg.aa.yyyy)", self.end_var),
        )):
            ctk.CTkLabel(form, text=label, anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
            ctk.CTkEntry(form, textvariable=variable, height=38, corner_radius=10, fg_color=SURFACE, border_color=BORDER).grid(row=row, column=1, sticky="ew", pady=6)
        # Yedi gün kutusu dar form sütununa sığmaz; kendi satırındadır.
        days = ctk.CTkFrame(body, fg_color="transparent")
        days.pack(fill="x", padx=10, pady=(6, 0))
        ctk.CTkLabel(days, text="Sınav günleri", anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).pack(side="left", padx=(0, 14))
        for day, variable in enumerate(self.day_vars):
            ctk.CTkCheckBox(days, text=WEEKDAY_SHORT[day], variable=variable, width=58, checkbox_width=18, checkbox_height=18, corner_radius=5, fg_color=TEAL, hover_color=TEAL_HOVER, text_color=INK, command=self._schedule_preview).pack(side="left", padx=(0, 2))

        slots_card = ctk.CTkFrame(body, fg_color=SURFACE_ALT, corner_radius=12)
        slots_card.pack(fill="x", padx=10, pady=(12, 0))
        header = ctk.CTkFrame(slots_card, fg_color="transparent")
        header.pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkLabel(header, text="Sınav oturumları (her gün aynı saatlerde)", text_color=INK_SUBTLE, font=ui_font(12, "bold")).pack(side="left")
        self.add_slot_button = _secondary_button(header, "Oturum ekle", self._add_slot_from_button, 120)
        self.add_slot_button.pack(side="right")
        self.slots_frame = ctk.CTkFrame(slots_card, fg_color="transparent")
        self.slots_frame.pack(fill="x", padx=14, pady=(0, 12))
        for slot in plan.ordered_slots:
            self._add_slot(slot.start.strftime("%H:%M"), str(slot.minutes))

        options = ctk.CTkFrame(body, fg_color="transparent")
        options.pack(fill="x", padx=10, pady=(12, 0))
        lead_row = ctk.CTkFrame(options, fg_color="transparent")
        lead_row.pack(fill="x")
        ctk.CTkLabel(lead_row, text="Hazırlık anonsu sınavdan kaç dakika önce? (0 = yok)", text_color=INK_SUBTLE, font=ui_font(12, "bold")).pack(side="left")
        ctk.CTkEntry(lead_row, textvariable=self.lead_var, width=64, height=36, corner_radius=9, fg_color=SURFACE, border_color=BORDER).pack(side="left", padx=10)
        ctk.CTkSwitch(options, text="Sınav saatleri dışında ders zilleri çalmaya devam etsin", variable=self.keep_var, progress_color=TEAL, button_hover_color=TEAL_HOVER, text_color=INK, command=self._schedule_preview).pack(anchor="w", pady=(10, 0))

        ctk.CTkLabel(body, text="Önizleme", anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).pack(fill="x", padx=10, pady=(14, 4))
        self.preview = ctk.CTkTextbox(body, height=190, wrap="word", fg_color=SURFACE_ALT, text_color=INK_SUBTLE, border_width=1, border_color=BORDER, corner_radius=10, font=ui_font(12))
        self.preview.pack(fill="x", padx=10, pady=(0, 8))
        for variable in (self.start_var, self.end_var, self.lead_var):
            variable.trace_add("write", lambda *_: self._schedule_preview())
        self._render_preview()
        self._bind_submit(self._save)

    def _add_slot_from_button(self) -> None:
        last = self.slot_rows[-1] if self.slot_rows else None
        suggestion = "09:00"
        minutes = "40"
        if last is not None:
            try:
                previous_start = parse_clock(last[1].get())
                minutes = last[2].get().strip() or "40"
                following = shift_time(previous_start, int(minutes) + 30)
                suggestion = following.strftime("%H:%M") if following else suggestion
            except ValueError:
                pass
        self._add_slot(suggestion, minutes)
        self._schedule_preview()

    def _add_slot(self, start: str, minutes: str) -> None:
        if len(self.slot_rows) >= self.MAX_SLOTS:
            messagebox.showinfo("Sınır", f"Bir günde en çok {self.MAX_SLOTS} sınav oturumu tanımlanabilir.", parent=self)
            return
        row = ctk.CTkFrame(self.slots_frame, fg_color="transparent")
        row.pack(fill="x", pady=3)
        start_var = tk.StringVar(value=start)
        minutes_var = tk.StringVar(value=minutes)
        entry = (row, start_var, minutes_var)
        self.slot_rows.append(entry)
        ctk.CTkLabel(row, text="Başlangıç (SS:DD)", text_color=MUTED, font=ui_font(12, "bold")).pack(side="left")
        ctk.CTkEntry(row, textvariable=start_var, width=80, height=34, corner_radius=8, fg_color=SURFACE, border_color=BORDER).pack(side="left", padx=(6, 14))
        ctk.CTkLabel(row, text="Süre (dk)", text_color=MUTED, font=ui_font(12, "bold")).pack(side="left")
        ctk.CTkEntry(row, textvariable=minutes_var, width=64, height=34, corner_radius=8, fg_color=SURFACE, border_color=BORDER).pack(side="left", padx=(6, 14))
        _secondary_button(row, "Kaldır", lambda: self._remove_slot(entry), 80).pack(side="right")
        for variable in (start_var, minutes_var):
            variable.trace_add("write", lambda *_: self._schedule_preview())

    def _remove_slot(self, entry: tuple[ctk.CTkFrame, tk.StringVar, tk.StringVar]) -> None:
        if len(self.slot_rows) <= 1:
            messagebox.showinfo("En az bir oturum", "Sınav planında en az bir oturum bulunmalıdır.", parent=self)
            return
        self.slot_rows.remove(entry)
        entry[0].destroy()
        self._schedule_preview()

    def _read_plan(self) -> tuple[str, date, date, ExamPlan]:
        name = self.name_var.get().strip()
        if not name:
            raise ValueError("Sınav planına bir ad verin.")
        try:
            start = _parse_turkish_date(self.start_var.get())
            end = _parse_turkish_date(self.end_var.get())
        except ValueError:
            raise ValueError("Tarihleri gg.aa.yyyy biçiminde yazın (ör. 02.11.2026).") from None
        if end < start:
            raise ValueError("Son sınav günü ilk sınav gününden önce olamaz.")
        slots: list[ExamSlot] = []
        for index, (_frame, start_var, minutes_var) in enumerate(self.slot_rows, start=1):
            try:
                slot_start = parse_clock(start_var.get())
            except ValueError:
                raise ValueError(f"{index}. oturumun başlangıç saatini SS:DD biçiminde yazın.") from None
            try:
                minutes = int(minutes_var.get().strip())
            except ValueError:
                raise ValueError(f"{index}. oturumun süresini dakika olarak yazın.") from None
            slots.append(ExamSlot(slot_start, minutes))
        try:
            lead = int(self.lead_var.get().strip() or "0")
        except ValueError:
            raise ValueError("Hazırlık anonsu süresini dakika olarak yazın.") from None
        plan = ExamPlan(
            slots=tuple(slots),
            weekdays=tuple(day for day, variable in enumerate(self.day_vars) if variable.get()),
            lead_minutes=lead,
            keep_lesson_bells=self.keep_var.get(),
        )
        errors = plan.validate()
        if errors:
            raise ValueError("\n".join(errors))
        return name, start, end, plan

    def _schedule_preview(self) -> None:
        if self._preview_after is not None:
            self.after_cancel(self._preview_after)
        self._preview_after = self.after(250, self._render_preview)

    def _render_preview(self) -> None:
        self._preview_after = None
        try:
            _name, start, end, plan = self._read_plan()
            lines = ["Çalacak anonslar (her sınav günü):"]
            lines.extend(f"  {event.at.strftime('%H:%M')}  {event.label}" for event in exam_events(plan))
            first_day = next(
                (start + timedelta(days=offset) for offset in range((end - start).days + 1) if (start + timedelta(days=offset)).weekday() in plan.weekdays),
                None,
            )
            if first_day is None:
                lines.append("")
                lines.append("Dikkat: Seçili tarih aralığında seçili günlerden hiçbiri yok; sınav hiç çalmaz.")
            else:
                windows = plan.windows()
                base = self.weekly_lookup(first_day.weekday())
                silenced = [
                    event
                    for event in base
                    if not plan.keep_lesson_bells or any(opening <= event.at <= closing for opening, closing in windows)
                ]
                lines.append("")
                lines.append(f"{first_day.strftime('%d.%m.%Y')} {WEEKDAYS[first_day.weekday()]} günü susacak ziller (haftalık programa göre):")
                if silenced:
                    lines.extend(f"  {event.at.strftime('%H:%M')}  {event.label}" for event in silenced)
                else:
                    lines.append("  Yok — sınav saatlerinde programda zil bulunmuyor.")
        except ValueError as exc:
            lines = [str(exc)]
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", "\n".join(lines))
        self.preview.configure(state="disabled")

    def _save(self) -> None:
        try:
            name, start, end, plan = self._read_plan()
            if not any((start + timedelta(days=offset)).weekday() in plan.weekdays for offset in range(min(7, (end - start).days + 1))):
                raise ValueError("Seçtiğiniz tarih aralığında işaretli sınav günlerinden hiçbiri yok; sınav hiç çalmazdı.")
            rule = DateRule(name, ExceptionKind.EXAM, start, end, exam_events(plan), enabled=self.enabled, exam_plan=plan)
        except ValueError as exc:
            messagebox.showerror("Geçersiz sınav bilgisi", str(exc), parent=self)
            return
        conflicts = exam_window_conflicts(self.other_rules, rule)
        if conflicts:
            messagebox.showerror("Sınav saatleri çakışıyor", "\n\n".join(conflicts), parent=self)
            return
        if self.on_save(rule) is False:
            return
        self.destroy()


class ScheduleResetDialog(SafeModalToplevel):
    """Zil saatlerini ve periyotları tümüyle silip yeniden oluşturur.

    İlk kurulumdan gelen varsayılan saatler, ikili eğitime geçen okullarda
    elle temizlenemiyordu. Bu pencere seçilen günlerin ders akışını ve
    otomatik hesaplama ayarlarını sıfırlar, ardından tam gün ya da ikili
    eğitim düzenini sıfırdan kurar.
    """

    SCOPE_WEEKDAYS = "Hafta içi (Pazartesi–Cuma)"
    SCOPE_WEEK = "Tüm hafta (Pazartesi–Pazar)"

    def __init__(
        self,
        parent: tk.Misc,
        weekday: int,
        current: DaySchedule | None,
        on_apply: Callable[[tuple[int, ...], tuple[int, ...], DaySchedule, bool], None],
    ) -> None:
        super().__init__(parent)
        self.title("Zil programını sıfırla")
        apply_window_icon(self)
        self.geometry("760x780")
        self.minsize(620, 600)
        self.resizable(True, True)
        self.configure(fg_color=CANVAS)
        self.on_apply = on_apply
        self.weekday = weekday
        self.scope_single = f"Yalnız {WEEKDAYS[weekday]}"

        sessions = (current or DaySchedule()).effective_sessions
        morning, afternoon = (
            (sessions[0], sessions[1])
            if len(sessions) > 1
            else build_dual_sessions(sessions[0])
        )
        self.mode_var = tk.StringVar(
            value=MODE_DUAL if len(sessions) > 1 else MODE_FULL_DAY
        )
        self.scope_var = tk.StringVar(value=self.SCOPE_WEEKDAYS)
        self.clear_extras_var = tk.BooleanVar(value=False)
        self.student_bell_var = tk.BooleanVar(value=sessions[0].student_bell_enabled)
        self.student_bell_minutes_var = tk.StringVar(
            value=str(sessions[0].student_bell_minutes)
        )
        self.block_bell_var = tk.BooleanVar(
            value=sessions[0].block_transition_bell_enabled
        )
        self.first_vars = self._session_vars(morning)
        self.second_vars = self._session_vars(afternoon)

        page = ctk.CTkScrollableFrame(self, fg_color=CANVAS, corner_radius=0)
        card = ctk.CTkFrame(page, fg_color=SURFACE, corner_radius=18, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True)
        _dialog_title(
            card,
            "Zil programını sıfırla",
            "Seçilen günlerin bütün zil saatleri ve periyotları silinir, "
            "aşağıdaki değerlerle sıfırdan oluşturulur.",
        )
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=26, pady=(0, 4))
        top.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(top, text="Eğitim modeli", anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkLabel(top, text="Hangi günler sıfırlansın?", anchor="w", text_color=INK_SUBTLE, font=ui_font(12, "bold")).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ctk.CTkComboBox(
            top, variable=self.mode_var, values=list(EDUCATION_MODES), state="readonly",
            height=42, corner_radius=10, fg_color=INPUT, border_color=BORDER,
            button_color=TEAL, command=lambda _selected: self._render_mode(),
        ).grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(4, 0))
        ctk.CTkComboBox(
            top, variable=self.scope_var,
            values=[self.SCOPE_WEEKDAYS, self.SCOPE_WEEK, self.scope_single],
            state="readonly", height=42, corner_radius=10, fg_color=INPUT,
            border_color=BORDER, button_color=TEAL,
        ).grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(4, 0))

        self.first_card = self._session_card(card, "Tam gün oturumu", self.first_vars)
        self.second_card = self._session_card(
            card, "Öğleden sonra oturumu", self.second_vars, with_suggestion=True
        )

        bells = ctk.CTkFrame(card, fg_color=SURFACE_ALT, corner_radius=12)
        bells.pack(fill="x", padx=26, pady=(12, 0))
        student_row = ctk.CTkFrame(bells, fg_color="transparent")
        student_row.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkSwitch(
            student_row, text="Öğrenci / öğretmen zili ayrı çalsın",
            variable=self.student_bell_var, progress_color=TEAL, text_color=INK_SUBTLE,
            font=ui_font(12, "bold"),
        ).pack(side="left")
        ctk.CTkEntry(
            student_row, textvariable=self.student_bell_minutes_var, width=72, height=34,
            corner_radius=8, fg_color=INPUT, border_color=BORDER,
        ).pack(side="right")
        ctk.CTkLabel(student_row, text="Öğrenci zili kaç dakika önce?", text_color=MUTED, font=ui_font(12, "bold")).pack(side="right", padx=(0, 10))
        ctk.CTkSwitch(
            bells, text="Blok içi sınıf değişim zili çalsın", variable=self.block_bell_var,
            progress_color=TEAL, text_color=INK_SUBTLE,
            font=ui_font(12, "bold"),
        ).pack(anchor="w", padx=12, pady=(4, 6))
        ctk.CTkSwitch(
            bells, text="Elle eklenen anons ve tören olayları da silinsin",
            variable=self.clear_extras_var, progress_color=TEAL, text_color=INK_SUBTLE,
            font=ui_font(12, "bold"),
        ).pack(anchor="w", padx=12, pady=(0, 12))

        warning = ctk.CTkFrame(card, fg_color=WARNING_BG, corner_radius=12)
        warning.pack(fill="x", padx=26, pady=(12, 0))
        ctk.CTkLabel(
            warning,
            text=(
                "Bu işlem geri alınamaz. Sıfırlanan günlerdeki elle düzeltilmiş "
                "ders saatleri de silinir; tatil ve tören kuralları korunur."
            ),
            text_color=WARNING_TEXT, justify="left", anchor="w", wraplength=600,
            font=ui_font(12),
        ).pack(fill="x", padx=14, pady=12)

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=18, pady=18)
        page.pack(fill="both", expand=True, padx=18, pady=(18, 0))
        _primary_button(buttons, "Sıfırla ve oluştur", self._save, 180).pack(side="right")
        _secondary_button(buttons, "Vazgeç", self.destroy, 110).pack(side="right", padx=(0, 10))
        self._render_mode()

    @staticmethod
    def _session_vars(session: SessionSchedule) -> dict[str, tk.StringVar]:
        return {
            "first_lesson": tk.StringVar(value=session.first_lesson),
            "lesson_count": tk.StringVar(value=str(session.lesson_count)),
            "lesson_minutes": tk.StringVar(value=str(session.lesson_minutes)),
            "break_minutes": tk.StringVar(value=str(session.break_minutes)),
            "lunch_after": tk.StringVar(value=str(session.lunch_after)),
            "lunch_minutes": tk.StringVar(value=str(session.lunch_minutes)),
            "block_sizes": tk.StringVar(
                value="+".join(str(item) for item in session.block_sizes)
            ),
        }

    def _session_card(
        self,
        parent: ctk.CTkFrame,
        title: str,
        variables: dict[str, tk.StringVar],
        *,
        with_suggestion: bool = False,
    ) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, fg_color=SURFACE_ALT, corner_radius=12)
        card.pack(fill="x", padx=26, pady=(12, 0))
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=14, pady=(12, 2))
        label = ctk.CTkLabel(header, text=title, anchor="w", text_color=INK, font=ui_font(14, "bold"))
        label.pack(side="left")
        card.title_label = label  # type: ignore[attr-defined]
        if with_suggestion:
            _secondary_button(
                header, "Sabaha göre hesapla", self._suggest_second_start, 170
            ).pack(side="right")
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=9, pady=(4, 12))
        grid.columnconfigure((0, 1), weight=1, uniform="alan")
        for index, (key, text) in enumerate((
            ("first_lesson", "İlk ders (SS:DD)"),
            ("lesson_count", "Ders sayısı"),
            ("lesson_minutes", "Ders süresi (dk)"),
            ("break_minutes", "Teneffüs (dk)"),
            ("lunch_after", "Uzun ara kaçıncı dersten sonra? (0 = yok)"),
            ("lunch_minutes", "Uzun ara (dk)"),
            ("block_sizes", "Blok düzeni (ör. 2+2+1; blok yoksa boş)"),
        )):
            field = ctk.CTkFrame(grid, fg_color="transparent")
            field.grid(row=index // 2, column=index % 2, sticky="ew", padx=5, pady=4)
            ctk.CTkLabel(field, text=text, anchor="w", text_color=MUTED, font=ui_font(12, "bold")).pack(fill="x", pady=(0, 2))
            ctk.CTkEntry(field, textvariable=variables[key], height=38, corner_radius=9, fg_color=INPUT, border_color=BORDER).pack(fill="x")
        return card

    def _render_mode(self) -> None:
        dual = self.mode_var.get() == MODE_DUAL
        self.first_card.title_label.configure(  # type: ignore[attr-defined]
            text="Sabah oturumu" if dual else "Tam gün oturumu"
        )
        if dual:
            self.second_card.pack(fill="x", padx=26, pady=(12, 0), after=self.first_card)
        else:
            self.second_card.pack_forget()

    def _suggest_second_start(self) -> None:
        try:
            morning = self._session_from_form(
                self.first_vars, SESSION_NAME_MORNING, "Sabah oturumu"
            )
        except ValueError as exc:
            messagebox.showerror("Geçersiz ders akışı", str(exc), parent=self)
            return
        self.second_vars["first_lesson"].set(suggest_next_session_start(morning))

    def _session_from_form(
        self, variables: dict[str, tk.StringVar], name: str, prefix: str
    ) -> SessionSchedule:
        value = lambda key: variables[key].get().strip()
        block_text = value("block_sizes").replace(",", "+").replace(" ", "")
        try:
            block_sizes = (
                tuple(int(item) for item in block_text.split("+") if item)
                if block_text
                else ()
            )
            session = SessionSchedule(
                session_id=SESSION_ID_BY_NAME[name],
                name=name,
                first_lesson=value("first_lesson"),
                lesson_count=int(value("lesson_count")),
                lesson_minutes=int(value("lesson_minutes")),
                break_minutes=int(value("break_minutes")),
                lunch_after=int(value("lunch_after")),
                lunch_minutes=int(value("lunch_minutes")),
                student_bell_enabled=self.student_bell_var.get(),
                student_bell_minutes=int(self.student_bell_minutes_var.get().strip() or "2"),
                block_sizes=block_sizes,
                block_transition_bell_enabled=self.block_bell_var.get(),
            )
        except ValueError as exc:
            raise ValueError(f"{prefix}: sayısal alanlara yalnız tam sayı girin.") from exc
        try:
            session = replace(session, first_lesson=parse_clock(session.first_lesson).strftime("%H:%M"))
        except ValueError as exc:
            raise ValueError(f"{prefix}: {exc}") from None
        errors = session.validate(f"{prefix}: ")
        if errors:
            raise ValueError("\n".join(errors))
        return session

    def _scope_days(self) -> tuple[tuple[int, ...], tuple[int, ...]]:
        scope = self.scope_var.get()
        if scope == self.SCOPE_WEEKDAYS:
            # Yalnız seçilen günler silinir; cumartesi/pazar programı korunur.
            return (0, 1, 2, 3, 4), (0, 1, 2, 3, 4)
        if scope == self.SCOPE_WEEK:
            return tuple(range(7)), tuple(range(7))
        return (self.weekday,), (self.weekday,)

    def _save(self) -> None:
        try:
            if self.mode_var.get() == MODE_DUAL:
                morning = self._session_from_form(
                    self.first_vars, SESSION_NAME_MORNING, "Sabah oturumu"
                )
                afternoon = self._session_from_form(
                    self.second_vars, SESSION_NAME_AFTERNOON, "Öğleden sonra oturumu"
                )
                sessions = (morning, afternoon)
            else:
                sessions = (
                    self._session_from_form(
                        self.first_vars, SESSION_NAME_FULL_DAY, "Tam gün oturumu"
                    ),
                )
            base = sessions[0]
            schedule = DaySchedule(
                first_lesson=base.first_lesson,
                lesson_count=base.lesson_count,
                lesson_minutes=base.lesson_minutes,
                break_minutes=base.break_minutes,
                lunch_after=base.lunch_after,
                lunch_minutes=base.lunch_minutes,
                student_bell_enabled=base.student_bell_enabled,
                student_bell_minutes=base.student_bell_minutes,
                sessions=sessions,
            )
            errors = schedule.validate()
            if errors:
                raise ValueError("\n".join(errors))
        except ValueError as exc:
            messagebox.showerror("Geçersiz ders akışı", str(exc), parent=self)
            return
        clear_days, build_days = self._scope_days()
        day_text = (
            WEEKDAYS[self.weekday]
            if len(build_days) == 1
            else f"{len(build_days)} gün"
        )
        if not messagebox.askyesno(
            "Zil programını sıfırla",
            f"{day_text} için tanımlı bütün zil saatleri silinip yeniden "
            "oluşturulacak. Devam edilsin mi?",
            parent=self,
        ):
            return
        if self.on_apply(clear_days, build_days, schedule, self.clear_extras_var.get()) is False:
            return
        self.destroy()


class PanelPasswordDialog(SafeModalToplevel):
    """Yerel panel parolasını belirler (Faz 10).

    ``submit`` parolayı kaydeder; kurala uymayan parola için ``ValueError``,
    yazım hatası için ``RuntimeError`` verir ve pencere açık kalır. "Öner"
    düğmesi ``suggest`` ile üretilen parolayı iki alana yazar ve açık metin
    olarak YALNIZ bu pencerede, bir kez gösterir. Parola günlüğe yazılmaz.
    """

    def __init__(
        self,
        parent: tk.Misc,
        submit: Callable[[str], None],
        suggest: Callable[[], str],
    ) -> None:
        super().__init__(parent)
        self._submit = submit
        self._suggest = suggest
        self.saved = False
        self.title("Okul Zili — Panel parolası")
        apply_window_icon(self)
        self.password_var = tk.StringVar()
        self.repeat_var = tk.StringVar()
        card = _dialog_card(self, 560, 560)
        _dialog_title(
            card,
            "Panel parolası",
            "Panelin kendi parolası vardır; yerel PIN panelde kullanılamaz. "
            "En az 10 karakter olmalı, yalnız rakamlardan oluşamaz. "
            "Parola bu bilgisayarda özetlenerek saklanır, hiçbir yere gönderilmez.",
        )
        label_font = ui_font(12, "bold")
        ctk.CTkLabel(card, text="Yeni parola", text_color=INK_SUBTLE, anchor="w", font=label_font).pack(fill="x", padx=26)
        self.password_entry = ctk.CTkEntry(card, textvariable=self.password_var, show="●", height=44, corner_radius=10, fg_color=INPUT, border_color=BORDER)
        self.password_entry.pack(fill="x", padx=26, pady=(5, 12))
        ctk.CTkLabel(card, text="Yeni parola (tekrar)", text_color=INK_SUBTLE, anchor="w", font=label_font).pack(fill="x", padx=26)
        self.repeat_entry = ctk.CTkEntry(card, textvariable=self.repeat_var, show="●", height=44, corner_radius=10, fg_color=INPUT, border_color=BORDER)
        self.repeat_entry.pack(fill="x", padx=26, pady=(5, 8))
        self.message_label = ctk.CTkLabel(
            card,
            text="En güvenlisi 'Öner' düğmesiyle üretilen paroladır. Kendiniz yazarsanız okul adı, "
            "yaygın sözcük, klavye ya da sayı dizisi içeren parolalar kabul edilmez.",
            text_color=MUTED,
            anchor="w",
            justify="left",
            wraplength=470,
            font=ui_font(12),
        )
        self.message_label.pack(fill="x", padx=26, pady=(0, 12))
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=26, pady=(0, 24))
        _secondary_button(buttons, "Öner", self._fill_suggestion, 90).pack(side="left")
        _primary_button(buttons, "Parolayı kaydet", self._save, 160).pack(side="right")
        _secondary_button(buttons, "Vazgeç", self.destroy, 100).pack(side="right", padx=(0, 10))
        self.bind("<Return>", lambda event: self._save())
        self._first_field = self.password_entry

    def _fill_suggestion(self) -> None:
        suggestion = self._suggest()
        self.password_var.set(suggestion)
        self.repeat_var.set(suggestion)
        # Önerilen parola yalnız burada, bir kez açık metin görünür.
        self.password_entry.configure(show="")
        self.repeat_entry.configure(show="")
        self.message_label.configure(
            text="Önerilen parola yukarıda açık görünüyor. ŞİMDİ not alın: kaydedildikten sonra bir daha gösterilmez.",
            text_color=WARNING_TEXT,
        )

    def _save(self) -> None:
        password = self.password_var.get()
        if password != self.repeat_var.get():
            self.message_label.configure(text="Girilen iki parola aynı değil. Lütfen yeniden deneyin.", text_color=CRITICAL)
            self.repeat_var.set("")
            return
        try:
            self._submit(password)
        except (ValueError, RuntimeError) as exc:
            self.message_label.configure(text=str(exc), text_color=CRITICAL)
            return
        self.saved = True
        self.password_var.set("")
        self.repeat_var.set("")
        self.destroy()


class RiskConsentDialog(SafeModalToplevel):
    """Risk bilgilendirmesi (Faz 11, K4): dokuz madde, açık onay kutusu.

    ``notice`` denetleyicinin verdiği bilgilendirmedir (``title``, ``intro``,
    ``items``, ``consent_label``, ``version``). Onay kutusu işaretlenmeden
    "Ağa aç" düğmesi etkin olmaz; vazgeçilirse ``accepted`` ``False`` kalır ve
    çağıran hiçbir ayarı değiştirmez. ``read_only`` kipinde metin yalnız okunur
    (onaydan sonra da ayar penceresinden açılabilir).
    """

    def __init__(
        self,
        parent: tk.Misc,
        notice: object,
        *,
        read_only: bool = False,
        footer: str = "",
    ) -> None:
        super().__init__(parent)
        self.notice = notice
        self.read_only = read_only
        self.accepted = False
        self.version = int(getattr(notice, "version", 0))
        self.title("Okul Zili — Ağ erişimi bilgilendirmesi")
        apply_window_icon(self)
        self.consent_var = tk.BooleanVar(value=False)
        card = _dialog_card(self, 680, 640)
        card.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew")
        _dialog_title(header, str(getattr(notice, "title", "")), str(getattr(notice, "intro", "")))
        self.text_box = ctk.CTkTextbox(
            card,
            wrap="word",
            fg_color=SURFACE_ALT,
            text_color=INK,
            border_width=1,
            border_color=BORDER,
            corner_radius=12,
            font=ui_font(13),
        )
        self.text_box.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 10))
        items = tuple(getattr(notice, "items", ()))
        self.text_box.insert(
            "end",
            "\n\n".join(f"{index}. {item}" for index, item in enumerate(items, start=1)),
        )
        self.text_box.configure(state="disabled")
        footer_frame = ctk.CTkFrame(card, fg_color="transparent")
        footer_frame.grid(row=2, column=0, sticky="ew", padx=26, pady=(0, 22))
        if footer:
            ctk.CTkLabel(footer_frame, text=footer, anchor="w", justify="left", wraplength=560, text_color=MUTED, font=ui_font(12)).pack(fill="x", pady=(0, 8))
        self.consent_box: ctk.CTkCheckBox | None = None
        self.accept_button: ctk.CTkButton | None = None
        if read_only:
            _secondary_button(footer_frame, "Kapat", self.destroy, 100).pack(side="right")
        else:
            self.consent_box = ctk.CTkCheckBox(
                footer_frame,
                text=str(getattr(notice, "consent_label", "Okudum, anladım.")),
                variable=self.consent_var,
                command=self._sync_accept,
                text_color=INK,
                fg_color=TEAL,
                hover_color=TEAL_HOVER,
                font=ui_font(12, "bold"),
            )
            self.consent_box.pack(anchor="w", pady=(0, 10))
            buttons = ctk.CTkFrame(footer_frame, fg_color="transparent")
            buttons.pack(fill="x")
            self.accept_button = _primary_button(buttons, "Ağa aç", self._accept, 130)
            self.accept_button.pack(side="right")
            _secondary_button(buttons, "Vazgeç", self.destroy, 100).pack(side="right", padx=(0, 10))
            self._sync_accept()

    def _sync_accept(self) -> None:
        if self.accept_button is not None:
            self.accept_button.configure(state="normal" if self.consent_var.get() else "disabled")

    def _accept(self) -> None:
        # Düğme devre dışıyken klavyeden tetiklense de onaysız kabul edilmez.
        if self.read_only or not self.consent_var.get():
            return
        self.accepted = True
        self.destroy()


class PanelSettingsDialog(SafeModalToplevel):
    """Yerel panel ayarları: aç/kapat, erişim kapsamı, parola, kapı, güvenlik duvarı (Faz 10–11).

    Yalnız yerel yönetici açar (çağıran ``yapilandir`` yetkisini doğrular).
    ``controller`` panel denetleyicisidir (``state``, ``set_enabled``,
    ``set_password``, ``set_port``, ``suggest_password``,
    ``reset_login_throttle``, ``configure_network``, ``close_all_sessions``,
    ``retry_network``, ``local_interfaces``, ``firewall_view``,
    ``firewall_install``, ``firewall_remove``); bu pencere ağ modülü ve panel
    sunucusunu içe aktarmaz. İçerik kaydırılabilir olduğundan pencere 1366×768
    ekrana sığar; alt düğmeler her zaman görünür.

    ``firewall_async=False`` güvenlik duvarı sorgusunu aynı iş parçacığında
    yapar (sınamalar için).
    """

    FIREWALL_RECHECK_MS = (2000, 3000, 4000, 6000)

    def __init__(
        self,
        parent: tk.Misc,
        controller: object,
        is_local_pin: Callable[[str], bool],
        on_change: Callable[[], None] | None = None,
        *,
        firewall_async: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._is_local_pin = is_local_pin
        self._on_change = on_change
        self._firewall_async = firewall_async
        self._fw_box: list[object] | None = None
        self._fw_again = False
        self._fw_view: object | None = None
        self._fw_prompt = False
        self._fw_goal: str | None = None
        self._fw_rechecks: list[int] = []
        self._interface_addresses: dict[str, str] = {}
        self.title("Okul Zili — Yerel panel")
        apply_window_icon(self)
        self.port_var = tk.StringVar()
        self.scope_var = tk.StringVar(value=SCOPE_LOCAL)
        self.interface_var = tk.StringVar()
        label_font = ui_font(12, "bold")
        small_font = ui_font(12)
        card = _dialog_card(self, 760, 700)
        card.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew")
        _dialog_title(
            header,
            "Yerel panel",
            "Zil çalma, ses durdurma, bugünü sessize alma ve erteleme için küçük bir web sayfası. "
            "Varsayılan olarak yalnız bu bilgisayardan açılır; isterseniz okul ağına açabilirsiniz. "
            "Kapalıyken uygulama hiçbir bağlantı kabul etmez.",
        )
        body = ctk.CTkScrollableFrame(card, fg_color="transparent", corner_radius=0)
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 4))
        self.body = body

        status_card = ctk.CTkFrame(body, fg_color=SURFACE_ALT, corner_radius=12)
        status_card.pack(fill="x", padx=12, pady=(0, 10))
        self.status_label = ctk.CTkLabel(status_card, text="", anchor="w", justify="left", wraplength=600, text_color=INK, font=ui_font(13, "bold"))
        self.status_label.pack(fill="x", padx=14, pady=(12, 2))
        self.detail_label = ctk.CTkLabel(status_card, text="", anchor="w", justify="left", wraplength=600, text_color=MUTED, font=ui_font(12))
        self.detail_label.pack(fill="x", padx=14, pady=(0, 12))
        # Parola yokken "Paneli aç" devre dışıdır; nedeni ilk ekranda görünür olmalı
        # (parola satırı kaydırma alanının altındadır).
        self.password_hint = ctk.CTkLabel(status_card, text=PASSWORD_REQUIRED_HINT, anchor="w", justify="left", wraplength=600, text_color=WARNING_TEXT, font=ui_font(12, "bold"))

        address_row = ctk.CTkFrame(body, fg_color="transparent")
        address_row.pack(fill="x", padx=12, pady=(0, 2))
        ctk.CTkLabel(address_row, text="Panel adresi", width=110, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        # Salt okunur giriş kutusu: adres fareyle de seçilip kopyalanabilir.
        self.address_var = tk.StringVar()
        self.address_entry = ctk.CTkEntry(address_row, textvariable=self.address_var, state="readonly", height=38, corner_radius=10, fg_color=INPUT, border_color=BORDER, font=mono_font(13))
        self.address_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.copy_button = _secondary_button(address_row, "Kopyala", self._copy_address, 96)
        self.copy_button.pack(side="right")
        self.address_note = ctk.CTkLabel(body, text="", anchor="w", justify="left", wraplength=620, text_color=MUTED, font=small_font)
        self.address_note.pack(fill="x", padx=12, pady=(0, 10))

        # --- Erişim kapsamı (K1) ---
        scope_card = ctk.CTkFrame(body, fg_color=SURFACE_ALT, corner_radius=12)
        scope_card.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(scope_card, text="Panele kimler ulaşabilir?", anchor="w", text_color=INK, font=ui_font(13, "bold")).pack(fill="x", padx=14, pady=(12, 4))
        self.scope_buttons: dict[str, ctk.CTkRadioButton] = {}
        for code, label, description in SCOPE_OPTIONS:
            radio = ctk.CTkRadioButton(scope_card, text=label, value=code, variable=self.scope_var, command=self._render_scope_fields, text_color=INK, fg_color=TEAL, hover_color=TEAL_HOVER, font=label_font)
            radio.pack(anchor="w", padx=14, pady=(6, 0))
            self.scope_buttons[code] = radio
            ctk.CTkLabel(scope_card, text=description, anchor="w", justify="left", wraplength=560, text_color=MUTED, font=small_font).pack(fill="x", padx=(42, 14))
        interface_row = ctk.CTkFrame(scope_card, fg_color="transparent")
        interface_row.pack(fill="x", padx=14, pady=(10, 0))
        ctk.CTkLabel(interface_row, text="Bu bilgisayarın ağ adresi", width=170, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        self.interface_box = ctk.CTkComboBox(interface_row, variable=self.interface_var, values=[], state="readonly", width=300, height=38, corner_radius=10, fg_color=INPUT, border_color=BORDER, button_color=TEAL)
        self.interface_box.pack(side="left")
        _secondary_button(interface_row, "Yenile", self._reload_interfaces, 80).pack(side="left", padx=(10, 0))
        self.interface_note = ctk.CTkLabel(scope_card, text="Panel ağda yalnız seçtiğiniz bu tek adreste dinler. Adresin değişmemesi için modemde bu bilgisayara sabit adres verin.", anchor="w", justify="left", wraplength=600, text_color=MUTED, font=small_font)
        self.interface_note.pack(fill="x", padx=14, pady=(2, 0))
        self.allowlist_title = ctk.CTkLabel(scope_card, text=ALLOWLIST_TITLE, anchor="w", justify="left", wraplength=600, text_color=INK_SUBTLE, font=label_font)
        self.allowlist_title.pack(fill="x", padx=14, pady=(10, 0))
        self.allowlist_box = ctk.CTkTextbox(scope_card, height=84, wrap="none", fg_color=INPUT, text_color=INK, border_width=1, border_color=BORDER, corner_radius=10, font=mono_font(13))
        self.allowlist_box.pack(fill="x", padx=14, pady=(4, 0))
        self.allowlist_hint = ctk.CTkLabel(scope_card, text=ALLOWLIST_HINT, anchor="w", justify="left", wraplength=600, text_color=MUTED, font=small_font)
        self.allowlist_hint.pack(fill="x", padx=14, pady=(2, 0))
        self.access_error = ctk.CTkLabel(scope_card, text="", anchor="w", justify="left", wraplength=600, text_color=CRITICAL, font=small_font)
        self.consent_label = ctk.CTkLabel(scope_card, text="", anchor="w", justify="left", wraplength=600, text_color=MUTED, font=small_font)
        self.consent_label.pack(fill="x", padx=14, pady=(8, 0))
        scope_buttons = ctk.CTkFrame(scope_card, fg_color="transparent")
        scope_buttons.pack(fill="x", padx=14, pady=(8, 12))
        self.scope_buttons_row = scope_buttons
        self.save_access_button = _primary_button(scope_buttons, "Erişim ayarını kaydet", self._save_access, 190)
        self.save_access_button.pack(side="left")
        _secondary_button(scope_buttons, "Bilgilendirmeyi oku", self._show_notice, 170).pack(side="left", padx=(10, 0))
        self.retry_button = _secondary_button(scope_buttons, "Ağı yeniden dene", self._retry_network, 150)

        # --- Güvenlik duvarı (K7) ---
        firewall_card = ctk.CTkFrame(body, fg_color=SURFACE_ALT, corner_radius=12)
        firewall_card.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(firewall_card, text="Güvenlik duvarı", anchor="w", text_color=INK, font=ui_font(13, "bold")).pack(fill="x", padx=14, pady=(12, 2))
        self.firewall_label = ctk.CTkLabel(firewall_card, text="Güvenlik duvarı kuralı denetleniyor…", anchor="w", justify="left", wraplength=600, text_color=MUTED, font=ui_font(12))
        self.firewall_label.pack(fill="x", padx=14, pady=(0, 6))
        firewall_buttons = ctk.CTkFrame(firewall_card, fg_color="transparent")
        firewall_buttons.pack(fill="x", padx=14, pady=(0, 4))
        self.firewall_install_button = _secondary_button(firewall_buttons, "Kuralı kur", self._install_firewall, 140)
        self.firewall_install_button.pack(side="left")
        self.firewall_remove_button = _secondary_button(firewall_buttons, "Kuralı kaldır", self._remove_firewall, 140)
        self.firewall_remove_button.pack(side="left", padx=(10, 0))
        self.firewall_guide_button = _secondary_button(firewall_buttons, "Yönergeyi göster", self._show_firewall_guide, 160)
        self.firewall_check_button = _secondary_button(firewall_buttons, "Yeniden denetle", lambda: self._load_firewall(True), 140)
        self.firewall_check_button.pack(side="right")
        self.firewall_note = ctk.CTkLabel(firewall_card, text="Kuralı kurmak ve kaldırmak Windows yönetici izni ister (izin penceresinde “Evet”). Kural yalnız Özel ve Etki alanı ağlarında, yalnız yerel alt ağdan ve yalnız panelin kapısı için izin verir.", anchor="w", justify="left", wraplength=600, text_color=MUTED, font=small_font)
        self.firewall_note.pack(fill="x", padx=14, pady=(0, 12))

        port_row = ctk.CTkFrame(body, fg_color="transparent")
        port_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(port_row, text="Kapı numarası", width=110, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        ctk.CTkEntry(port_row, textvariable=self.port_var, width=110, height=40, corner_radius=10, fg_color=INPUT, border_color=BORDER).pack(side="left")
        ctk.CTkLabel(port_row, text="1024–65535", text_color=MUTED, font=small_font).pack(side="left", padx=10)
        _secondary_button(port_row, "Kapıyı kaydet", self._save_port, 130).pack(side="right")

        password_row = ctk.CTkFrame(body, fg_color="transparent")
        password_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(password_row, text="Panel parolası", width=110, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        self.password_label = ctk.CTkLabel(password_row, text="", anchor="w", text_color=MUTED, font=ui_font(12))
        self.password_label.pack(side="left", fill="x", expand=True)
        self.password_button = _secondary_button(password_row, "Parola belirle", self._change_password, 150)
        self.password_button.pack(side="right")

        session_row = ctk.CTkFrame(body, fg_color="transparent")
        session_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(session_row, text="Oturumlar", width=110, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        self.session_label = ctk.CTkLabel(session_row, text="", anchor="w", text_color=MUTED, font=small_font)
        self.session_label.pack(side="left", fill="x", expand=True)
        self.sessions_button = _secondary_button(session_row, "Tüm oturumları kapat", self._close_sessions, 180)
        self.sessions_button.pack(side="right")

        # Hatalı denemeler bu bilgisayardaki herkesi (doğru parolayı bileni de)
        # bekletir; yerel yönetici beklemeyi buradan kaldırır.
        lock_row = ctk.CTkFrame(body, fg_color="transparent")
        lock_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(lock_row, text="Giriş kilidi", width=110, anchor="w", text_color=INK_SUBTLE, font=label_font).pack(side="left")
        ctk.CTkLabel(lock_row, text="Hatalı denemelerden sonraki beklemeyi kaldırır", anchor="w", text_color=MUTED, font=small_font).pack(side="left", fill="x", expand=True)
        self.reset_lock_button = _secondary_button(lock_row, "Giriş kilidini sıfırla", self._reset_login_lock, 170)
        self.reset_lock_button.pack(side="right")

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="ew", padx=26, pady=(6, 20))
        self.toggle_button = _primary_button(buttons, "Paneli aç", self._toggle, 150)
        self.toggle_button.pack(side="left")
        _secondary_button(buttons, "Kapat", self.destroy, 100).pack(side="right")
        self._load_fields()
        self._render()
        self._load_firewall(False)

    def _state(self) -> object:
        return self.controller.state()  # type: ignore[attr-defined]

    # --- görünüm -----------------------------------------------------------

    def _load_fields(self) -> None:
        """Kayıtlı kapsamı, listeyi ve ağ adresini alanlara yazar (açılışta ve kayıttan sonra)."""
        state = self._state()
        self.scope_var.set(str(getattr(state, "scope", SCOPE_LOCAL)))
        self.allowlist_box.configure(state="normal")
        self.allowlist_box.delete("1.0", "end")
        self.allowlist_box.insert("end", "\n".join(str(item) for item in getattr(state, "allowlist", ())))
        self._reload_interfaces()
        self._render_scope_fields()

    def _reload_interfaces(self) -> None:
        saved = str(getattr(self._state(), "bind_address", "") or "")
        try:
            interfaces = tuple(self.controller.local_interfaces())  # type: ignore[attr-defined]
        except Exception:
            interfaces = ()
        current = self._interface_addresses.get(self.interface_var.get(), "") or saved
        choices, selected = interface_choices(interfaces, current)
        self._interface_addresses = {label: address for label, address in choices}
        self.interface_box.configure(values=[label for label, _address in choices])
        shown = next((label for label, address in choices if address == selected), "")
        self.interface_var.set(shown)
        if not choices:
            self.interface_note.configure(
                text="Bu bilgisayarda okul ağına bağlı bir adres bulunamadı. Ağ kablosunu ya da Wi-Fi bağlantısını denetleyip “Yenile”ye basın.",
                text_color=WARNING_TEXT,
            )
        else:
            self.interface_note.configure(
                text="Panel ağda yalnız seçtiğiniz bu tek adreste dinler. Adresin değişmemesi için modemde bu bilgisayara sabit adres verin.",
                text_color=MUTED,
            )

    def _selected_address(self) -> str:
        return self._interface_addresses.get(self.interface_var.get(), "")

    def _render_scope_fields(self) -> None:
        scope = self.scope_var.get()
        network = scope != SCOPE_LOCAL
        self.interface_box.configure(state="readonly" if network else "disabled")
        # İzin listesi YALNIZ "Yalnız listedeki adresler" kapsamında uygulanır;
        # "Yerel ağdaki tüm cihazlar"da kutu kapalıdır ve bunu açıkça söyler.
        self.allowlist_box.configure(state="normal" if scope == SCOPE_LIST else "disabled")
        if network and scope != SCOPE_LIST:
            self.allowlist_hint.configure(text=ALLOWLIST_IGNORED_NOTICE, text_color=WARNING_TEXT)
        else:
            self.allowlist_hint.configure(text=ALLOWLIST_HINT, text_color=MUTED)
        self._set_access_error("")

    def _set_access_error(self, text: str) -> None:
        self.access_error.configure(text=text)
        if text and not self.access_error.winfo_manager():
            self.access_error.pack(fill="x", padx=14, pady=(6, 0), before=self.consent_label)
        elif not text and self.access_error.winfo_manager():
            self.access_error.pack_forget()

    def _render(self) -> None:
        state = self._state()
        running = bool(getattr(state, "running", False))
        enabled = bool(getattr(state, "enabled", False))
        has_password = bool(getattr(state, "has_password", False))
        port = int(getattr(state, "port", 0))
        network_open = bool(getattr(state, "network_open", False))
        level = str(getattr(state, "level", "iyi"))
        if network_open:
            self.status_label.configure(text="●  Ağ paneli AÇIK", text_color=WARNING_TEXT)
        elif running and str(getattr(state, "network_code", "")) == "duvar_kurali":
            self.status_label.configure(text="▲  Yerel panel AÇIK — ağ paneli güvenlik duvarı kuralını bekliyor", text_color=WARNING_TEXT)
        elif running and level == "kritik":
            self.status_label.configure(text="▲  Yerel panel AÇIK — ağ paneli açılamadı", text_color=CRITICAL)
        elif running:
            self.status_label.configure(text="●  Yerel panel AÇIK", text_color=SUCCESS)
        elif enabled:
            self.status_label.configure(text="▲  Yerel panel açık ayarlı ama çalışmıyor", text_color=WARNING_TEXT)
        else:
            self.status_label.configure(text="○  Yerel panel kapalı", text_color=INK)
        self.detail_label.configure(text=str(getattr(state, "detail", "")))
        if not has_password and not self.password_hint.winfo_manager():
            self.password_hint.pack(fill="x", padx=14, pady=(0, 12))
        elif has_password and self.password_hint.winfo_manager():
            self.password_hint.pack_forget()
        local_url = str(getattr(state, "url", None) or f"http://127.0.0.1:{port}")
        self.address_var.set(str(panel_address(state) or local_url))
        if network_open:
            self.address_note.configure(text=f"Ağdaki cihazlar yukarıdaki adresi kullanır. Bu bilgisayardan: {local_url}")
        elif running:
            self.address_note.configure(text="Bu adres yalnız bu bilgisayarın tarayıcısında açılır.")
        else:
            self.address_note.configure(text="Panel açıldığında kullanılacak adres.")
        self.copy_button.configure(state="normal" if running else "disabled")
        self.reset_lock_button.configure(state="normal" if running else "disabled")
        sessions = int(getattr(state, "session_count", 0) or 0)
        self.session_label.configure(text=f"Açık oturum: {sessions}" if running else "Panel çalışmıyor")
        self.sessions_button.configure(state="normal" if running else "disabled")
        if not self.port_var.get().strip():
            self.port_var.set(str(port))
        self.password_label.configure(text="●  Parola tanımlı" if has_password else "○  Parola tanımlı değil")
        self.password_button.configure(text="Parolayı değiştir" if has_password else "Parola belirle")
        self.consent_label.configure(text=consent_summary(state))
        failed = running and str(getattr(state, "network_code", "")) in ("adres_yok", "kapi_kullanimda", "hata")
        if failed and not self.retry_button.winfo_manager():
            self.retry_button.pack(side="right")
        elif not failed and self.retry_button.winfo_manager():
            self.retry_button.pack_forget()
        self.toggle_button.configure(
            text="Paneli kapat" if enabled else "Paneli aç",
            state="normal" if (enabled or has_password) else "disabled",
        )

    def _changed(self, *, firewall_prompt: bool = False) -> None:
        self._render()
        if self._on_change is not None:
            self._on_change()
        self._fw_prompt = self._fw_prompt or firewall_prompt
        self._load_firewall(True)

    def _copy_address(self) -> None:
        url = panel_address(self._state())
        if not url:
            return
        self.clipboard_clear()
        self.clipboard_append(str(url))

    # --- erişim kapsamı ve risk onayı (K1, K4) ------------------------------

    def _allowlist_text(self) -> str:
        return self.allowlist_box.get("1.0", "end").strip()

    def _ask_consent(self) -> int | None:
        """Risk bilgilendirmesini gösterir; onaylanırsa metnin sürümünü döndürür."""
        dialog = RiskConsentDialog(self, risk_notice())
        self.wait_window(dialog)
        return dialog.version if dialog.accepted else None

    def _save_access(self) -> None:
        state = self._state()
        scope = self.scope_var.get()
        plan = plan_access(state, scope, self._allowlist_text(), self._selected_address())
        if not plan.ok:
            self._set_access_error("\n".join(plan.errors))
            return
        self._set_access_error("")
        consent_version: int | None = None
        if plan.needs_consent:
            consent_version = self._ask_consent()
            if consent_version is None:
                # Vazgeçildi: hiçbir ayar değişmez, seçim kayıtlı kapsama döner.
                self.scope_var.set(str(getattr(state, "scope", SCOPE_LOCAL)))
                self._render_scope_fields()
                return
        try:
            self.controller.configure_network(  # type: ignore[attr-defined]
                plan.scope,
                allowlist=plan.allowlist,
                bind_address=plan.bind_address,
                consent_version=consent_version,
            )
        except (ValueError, RuntimeError) as exc:
            self._set_access_error(str(exc))
            return
        self._load_fields()
        self._changed(firewall_prompt=True)

    def _show_notice(self) -> None:
        dialog = RiskConsentDialog(self, risk_notice(), read_only=True, footer=consent_summary(self._state()))
        self.wait_window(dialog)

    def _retry_network(self) -> None:
        self.controller.retry_network()  # type: ignore[attr-defined]
        self._changed()

    def _close_sessions(self) -> None:
        closed = int(self.controller.close_all_sessions())  # type: ignore[attr-defined]
        messagebox.showinfo(
            "Yerel panel",
            f"{closed} panel oturumu kapatıldı. Panel açık kalır; herkes yeniden parola girer."
            if closed
            else "Açık panel oturumu yok.",
            parent=self,
        )
        self._changed()

    # --- güvenlik duvarı (K7) ------------------------------------------------

    def _load_firewall(self, refresh: bool) -> None:
        """Kuralın durumunu okur; sorgu alt süreç çalıştırdığından arayüzü bekletmez."""
        if not self._firewall_async:
            try:
                view = self.controller.firewall_view(refresh=refresh)  # type: ignore[attr-defined]
            except Exception:
                view = None
            self._apply_firewall(view)
            return
        if self._fw_box is not None:
            # Süren sorgu ayar değişmeden önce başlamış olabilir: bitince yinelenir.
            self._fw_again = True
            return
        box: list[object] = []
        self._fw_box = box
        controller = self.controller

        def work() -> None:
            try:
                box.append(controller.firewall_view(refresh=refresh))  # type: ignore[attr-defined]
            except Exception:
                box.append(None)

        threading.Thread(target=work, name="guvenlik-duvari-sorgu", daemon=True).start()
        self.after(120, self._poll_firewall)

    def _poll_firewall(self) -> None:
        if not self.winfo_exists():
            return
        box = self._fw_box
        if box is None:
            return
        if not box:
            self.after(120, self._poll_firewall)
            return
        self._fw_box = None
        if self._fw_again:
            self._fw_again = False
            self._load_firewall(True)
            return
        self._apply_firewall(box[0])

    def _apply_firewall(self, view: object | None) -> None:
        self._fw_view = view
        # Kural durumu ağ dinleyicisini açıp kapatabilir: durum kartı da yenilenir.
        self._render()
        if view is None:
            self.firewall_label.configure(text="Güvenlik duvarı kuralının durumu okunamadı.", text_color=WARNING_TEXT)
            self.firewall_install_button.configure(state="disabled")
            self.firewall_remove_button.configure(state="disabled")
            return
        supported = bool(getattr(view, "supported", False))
        code = str(getattr(view, "code", ""))
        level = str(getattr(view, "level", "iyi"))
        self.firewall_label.configure(
            text=str(getattr(view, "text", "")),
            text_color=WARNING_TEXT if level != "iyi" else (SUCCESS if code == "uygun" else MUTED),
        )
        self.firewall_install_button.configure(
            text="Kuralı güncelle" if code == "kural_farkli" else "Kuralı kur",
            state="normal" if getattr(view, "can_install", False) else "disabled",
        )
        self.firewall_remove_button.configure(state="normal" if getattr(view, "can_remove", False) else "disabled")
        if supported:
            self.firewall_guide_button.pack_forget()
            if not self.firewall_install_button.winfo_manager():
                self.firewall_install_button.pack(side="left")
                self.firewall_remove_button.pack(side="left", padx=(10, 0))
            self.firewall_note.configure(text="Kuralı kurmak ve kaldırmak Windows yönetici izni ister (izin penceresinde “Evet”). Kural yalnız Özel ve Etki alanı ağlarında, yalnız yerel alt ağdan ve yalnız panelin kapısı için izin verir.")
        else:
            self.firewall_install_button.pack_forget()
            self.firewall_remove_button.pack_forget()
            has_guide = bool(getattr(view, "instructions", ""))
            if has_guide and not self.firewall_guide_button.winfo_manager():
                self.firewall_guide_button.pack(side="left")
            elif not has_guide:
                self.firewall_guide_button.pack_forget()
            self.firewall_note.configure(text="Bu işletim sisteminde güvenlik duvarını Okul Zili değiştirmez; yapılacak işlem yönergede anlatılır.")
        if self._fw_goal is not None:
            self._follow_firewall(code)
            return
        if self._fw_prompt:
            self._fw_prompt = False
            self._offer_firewall(view, code)

    def _offer_firewall(self, view: object, code: str) -> None:
        """Ayar değişince öneri: ağ açıldıysa kuralı kur/güncelle, kapandıysa kaldır."""
        if not bool(getattr(view, "supported", False)):
            return
        if code == "kural_yok":
            if messagebox.askyesno(
                "Güvenlik duvarı",
                "Ağ panelinin açılması için Windows Güvenlik Duvarı'nda izin kuralı gerekiyor; kural kurulana kadar ağ paneli açılmaz (panel yalnız bu bilgisayardan kullanılır).\n\nKural şimdi kurulsun mu?\n\n" + FIREWALL_UAC_NOTE + "\n\n" + FIREWALL_WINDOWS_ALERT_NOTE,
                parent=self,
            ):
                self._start_firewall_change("kur")
        elif code == "kural_farkli":
            if messagebox.askyesno(
                "Güvenlik duvarı",
                f"{getattr(view, 'text', '')}\n\nKural şimdi güncellensin mi?\n\n" + FIREWALL_UAC_NOTE,
                parent=self,
            ):
                self._start_firewall_change("kur")
        elif code == "kural_gereksiz":
            if messagebox.askyesno(
                "Güvenlik duvarı",
                "Panel artık okul ağına açık değil ama güvenlik duvarı kuralı duruyor.\n\nKural şimdi kaldırılsın mı?\n\n" + FIREWALL_UAC_NOTE,
                parent=self,
            ):
                self._start_firewall_change("kaldir")

    def _install_firewall(self) -> None:
        if messagebox.askokcancel("Güvenlik duvarı kuralı", "Windows Güvenlik Duvarı'na panel için izin kuralı yazılacak.\n\n" + FIREWALL_UAC_NOTE, parent=self):
            self._start_firewall_change("kur")

    def _remove_firewall(self) -> None:
        if messagebox.askokcancel("Güvenlik duvarı kuralı", "Panelin güvenlik duvarı kuralı kaldırılacak; ağdaki cihazlar panele ulaşamaz.\n\n" + FIREWALL_UAC_NOTE, parent=self):
            self._start_firewall_change("kaldir")

    def _start_firewall_change(self, action: str) -> None:
        try:
            if action == "kur":
                result = self.controller.firewall_install()  # type: ignore[attr-defined]
            else:
                result = self.controller.firewall_remove()  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Güvenlik duvarı", f"İşlem başlatılamadı ({type(exc).__name__}).", parent=self)
            return
        if not bool(getattr(result, "ok", False)):
            messagebox.showwarning("Güvenlik duvarı", str(getattr(result, "message", "İşlem yapılamadı.")), parent=self)
            self._load_firewall(True)
            return
        # Yükseltilmiş süreç beklenmez: sonuç birkaç saniye boyunca yeniden sorgulanır.
        self.firewall_label.configure(text=str(getattr(result, "message", "")), text_color=MUTED)
        self._fw_goal = action
        self._fw_rechecks = list(self.FIREWALL_RECHECK_MS)
        self._schedule_firewall_recheck(first=True)
        if self._on_change is not None:
            self._on_change()

    def _schedule_firewall_recheck(self, *, first: bool = False) -> None:
        if not self._firewall_async:
            self._load_firewall(True)
            return
        delay = 600 if first else (self._fw_rechecks.pop(0) if self._fw_rechecks else None)
        if delay is None:
            return
        self.after(delay, lambda: self._load_firewall(True) if self.winfo_exists() else None)

    def _follow_firewall(self, code: str) -> None:
        goal = self._fw_goal
        reached = (goal == "kur" and code == "uygun") or (goal == "kaldir" and code in ("gerekmez", "kural_yok"))
        if reached:
            self._fw_goal = None
            self._fw_rechecks = []
            self._render()
            if self._on_change is not None:
                self._on_change()
            return
        if self._firewall_async and self._fw_rechecks:
            self._schedule_firewall_recheck()
            return
        self._fw_goal = None
        self.firewall_label.configure(
            text=f"{self.firewall_label.cget('text')}\nİşlem tamamlanmadı: Windows izin penceresinde “Evet” seçilmemiş olabilir. “Yeniden denetle”ye basın ya da işlemi yineleyin.",
            text_color=WARNING_TEXT,
        )

    def _show_firewall_guide(self) -> None:
        guide = str(getattr(self._fw_view, "instructions", "") or "")
        if not guide:
            return
        window = SafeModalToplevel(self)
        window.title("Okul Zili — Güvenlik duvarı yönergesi")
        apply_window_icon(window)
        card = _dialog_card(window, 720, 460)
        card.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew")
        _dialog_title(header, "Güvenlik duvarı yönergesi", "Okul Zili bu bilgisayarda güvenlik duvarına dokunmaz; komutu bilgisayarın yöneticisi çalıştırır.")
        box = ctk.CTkTextbox(card, wrap="word", fg_color=SURFACE_ALT, text_color=INK, border_width=1, border_color=BORDER, corner_radius=12, font=mono_font(12))
        box.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 10))
        box.insert("end", guide)
        box.configure(state="disabled")
        _secondary_button(card, "Kapat", window.destroy, 100).grid(row=2, column=0, sticky="e", padx=26, pady=(0, 22))

    # --- parola, kapı, giriş kilidi, aç/kapat --------------------------------

    def _reset_login_lock(self) -> None:
        if self.controller.reset_login_throttle():  # type: ignore[attr-defined]
            messagebox.showinfo(
                "Yerel panel",
                "Panel giriş beklemeleri sıfırlandı; panele hemen giriş yapılabilir.",
                parent=self,
            )
        else:
            messagebox.showinfo("Yerel panel", "Panel çalışmıyor; sıfırlanacak giriş kilidi yok.", parent=self)

    def _save_port(self) -> None:
        text = self.port_var.get().strip()
        try:
            if not text.isdigit():
                raise ValueError("Kapı numarası 1024–65535 arasında bir tam sayı olmalıdır.")
            self.controller.set_port(int(text))  # type: ignore[attr-defined]
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("Yerel panel", str(exc), parent=self)
            return
        self.port_var.set("")
        # Kapı değişti: güvenlik duvarı kuralı eski kapıda kaldıysa güncelleme önerilir.
        self._changed(firewall_prompt=True)

    def _change_password(self) -> None:
        dialog = PanelPasswordDialog(
            self,
            lambda password: self.controller.set_password(password, self._is_local_pin),  # type: ignore[attr-defined]
            self.controller.suggest_password,  # type: ignore[attr-defined]
        )
        self.wait_window(dialog)
        if dialog.saved:
            messagebox.showinfo(
                "Yerel panel",
                "Panel parolası kaydedildi. Açık panel oturumları kapatıldı; panele yeni parolayla girilir.",
                parent=self,
            )
            self._changed()

    def _toggle(self) -> None:
        state = self._state()
        target = not bool(getattr(state, "enabled", False))
        if target and not messagebox.askyesno("Yerel paneli aç", open_confirmation(state), parent=self):
            return
        try:
            self.controller.set_enabled(target)  # type: ignore[attr-defined]
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("Yerel panel", str(exc), parent=self)
            return
        # Ağ açıldıysa kuralı kurma, kapandıysa kaldırma önerilir.
        self._changed(firewall_prompt=True)
