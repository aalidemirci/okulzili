"""Ana pencerenin ortak görsel parçaları: tablo, gün şeridi, yıl takvimi, kısa bildirim.

Bu modül iş kuralı içermez; çizeceği veriyi hazır alır (``day_view``) ve
app.py'yi içe aktarmaz.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
import tkinter as tk
from tkinter import ttk


from .day_view import (
    DAY_CEREMONY,
    DAY_CLOSED,
    DAY_EXAM,
    DAY_HOLIDAY,
    DAY_LESSON,
    DAY_SPECIAL,
    PERIOD_LESSON,
    DayInfo,
    Period,
)
from .icons import icon
from .toolkit import ctk
from .ui_theme import (
    ACCENT,
    ACCENT_SOFT,
    ACCENT_SOFT_INK,
    BORDER,
    CANVAS,
    CRITICAL,
    CRITICAL_BG,
    CRITICAL_TEXT,
    INFO_BG,
    INFO_TEXT,
    INK,
    INK_SUBTLE,
    MUTED,
    ROW_ALT,
    SUCCESS,
    SURFACE,
    SURFACE_ALT,
    WARNING,
    WARNING_BG,
    WARNING_TEXT,
    Color,
    display_font,
    native_font,
    resolve,
    ui_font,
)


MONTH_NAMES = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")

# Gün türü -> (zemin, yazı). Renk tek başına anlam taşımaz: seçilen günün
# açıklaması takvimin altında yazıyla da gösterilir.
DAY_COLORS: dict[str, tuple[Color, Color]] = {
    DAY_LESSON: (ACCENT_SOFT, ACCENT_SOFT_INK),
    DAY_HOLIDAY: (CRITICAL_BG, CRITICAL_TEXT),
    DAY_EXAM: (WARNING_BG, WARNING_TEXT),
    DAY_CEREMONY: (("#EDE7FB", "#37275C"), ("#54369A", "#D5C5FF")),
    DAY_SPECIAL: (INFO_BG, INFO_TEXT),
    DAY_CLOSED: (SURFACE_ALT, MUTED),
}


def scaling_of(widget: tk.Misc) -> float:
    """CTk'nin bu pencerede uyguladığı ekran ölçeği (yerel Tk parçaları için)."""
    try:
        return float(ctk.ScalingTracker.get_widget_scaling(widget))
    except (AttributeError, KeyError, tk.TclError):
        return 1.0


class DataTable(ctk.CTkFrame):
    """Kart zemininde, yalnız gerektiğinde kaydırma çubuğu gösteren tablo.

    ``tree`` olağan ``ttk.Treeview``'dır. Sütun başlıkları hücreleriyle aynı
    yöne hizalanır; ``tones`` satırın yazı rengini belirleyen etiketlerdir.
    """

    TONES: dict[str, Color] = {
        "kritik": CRITICAL,
        "uyarı": WARNING,
        "iyi": SUCCESS,
        "soluk": MUTED,
        "vurgu": ACCENT,
    }

    def __init__(
        self,
        parent: tk.Misc,
        columns: Sequence[tuple[str, str, int, bool]],
        *,
        style: str = "Treeview",
        height: int = 8,
        scroll: bool = True,
        centered: Iterable[str] = (),
        border: bool = True,
    ) -> None:
        super().__init__(parent, fg_color=SURFACE, corner_radius=14 if border else 0, border_width=1 if border else 0, border_color=BORDER)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            self, columns=[key for key, *_ in columns], show="headings", selectmode="browse", style=style, height=height
        )
        middle = set(centered)
        for key, label, width, stretch in columns:
            anchor = "center" if key in middle else "w"
            self.tree.heading(key, text=label, anchor=anchor)
            self.tree.column(key, stretch=stretch, anchor=anchor)
        self._column_widths = {key: width for key, _label, width, _stretch in columns}
        self._scale_columns()
        inset = 8 if border else 0
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(inset, 4 if border else 0), pady=inset)
        self.scrollbar: ctk.CTkScrollbar | None = None
        if scroll:
            self.scrollbar = ctk.CTkScrollbar(self, command=self.tree.yview, button_color=BORDER, button_hover_color=MUTED, fg_color="transparent", width=12)
            self.tree.configure(yscrollcommand=self._on_scroll)
        self.empty_label = ctk.CTkLabel(self, text="", text_color=MUTED, fg_color=SURFACE, justify="center", wraplength=560, font=ui_font(13))
        self.apply_theme()

    def _scale_columns(self) -> None:
        """Sütun genişliklerini ekran ölçeğine uydurur.

        ttk genişliği ham pikseldir; yazı tipi ise ölçekle büyür. Çarpılmazsa
        %125–150 ölçekli ekranda hücre metinleri kesilir.
        """
        scale = scaling_of(self)
        for key, width in self._column_widths.items():
            self.tree.column(key, width=round(width * scale), minwidth=round(min(width, 60) * scale))

    def _set_scaling(self, *args: object, **kwargs: object) -> None:
        # Pencere farklı ölçekli bir ekrana taşınınca CTk bu yöntemi çağırır.
        super()._set_scaling(*args, **kwargs)
        self._scale_columns()

    def _on_scroll(self, first: str, last: str) -> None:
        bar = self.scrollbar
        if bar is None:
            return
        bar.set(float(first), float(last))
        if float(first) <= 0.0 and float(last) >= 1.0:
            if bar.winfo_manager():
                bar.grid_remove()
        elif not bar.winfo_manager():
            bar.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=10)

    def apply_theme(self) -> None:
        self.tree.tag_configure("oddrow", background=resolve(ROW_ALT))
        self.tree.tag_configure("evenrow", background=resolve(SURFACE))
        for tag, color in self.TONES.items():
            self.tree.tag_configure(tag, foreground=resolve(color))
        self.tree.tag_configure("siradaki", background=resolve(ACCENT_SOFT), foreground=resolve(ACCENT_SOFT_INK))

    def set_rows(self, rows: Iterable[tuple[str, Sequence[object], str]], *, empty: str = "") -> None:
        """Satırları ``(kimlik, değerler, ton)`` dizisiyle yeniler; seçimi ve kaydırmayı korur."""
        tree = self.tree
        selected = tree.selection()
        top = tree.yview()[0]
        tree.delete(*tree.get_children())
        count = 0
        for row_id, values, tone in rows:
            tags = ("siradaki",) if tone == "siradaki" else tuple(filter(None, (tone, "oddrow" if count % 2 else "evenrow")))
            tree.insert("", "end", iid=row_id, values=tuple(values), tags=tags)
            count += 1
        if selected and tree.exists(selected[0]):
            tree.selection_set(selected[0])
        tree.yview_moveto(top)
        self.show_empty("" if count else empty)

    def show_empty(self, text: str) -> None:
        if text:
            self.empty_label.configure(text=text)
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.86)
        else:
            self.empty_label.place_forget()


class DayRibbon(tk.Canvas):
    """Günün akışını tek bakışta gösteren şerit: dersler, aralar, ziller ve şimdi."""

    HEIGHT = 74

    def __init__(self, parent: tk.Misc, on_hover: Callable[[str], None]) -> None:
        super().__init__(parent, highlightthickness=0, borderwidth=0, height=self.HEIGHT)
        self._on_hover = on_hover
        self._periods: tuple[Period, ...] = ()
        self._marks: tuple[tuple[datetime, str], ...] = ()
        self._now = datetime.now()
        self._message = ""
        self._hits: list[tuple[float, float, str]] = []
        self.bind("<Configure>", lambda _event: self.redraw())
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda _event: self._on_hover(""))

    def show(self, periods: tuple[Period, ...], marks: tuple[tuple[datetime, str], ...], now: datetime, message: str) -> None:
        self._periods, self._marks, self._now, self._message = periods, marks, now, message
        self.redraw()

    def _bounds(self) -> tuple[datetime, datetime] | None:
        moments = [*(item.start for item in self._periods), *(item.end for item in self._periods), *(at for at, _ in self._marks)]
        if not moments:
            return None
        first, last = min(moments), max(moments)
        first = first.replace(minute=0, second=0, microsecond=0)
        if last.minute or last.second:
            # Gün sonuna taşan son zilde şerit 23.59'da biter.
            last = min(last.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), last.replace(hour=23, minute=59, second=59))
        return first, max(last, first + timedelta(hours=1))

    def redraw(self) -> None:
        scale = scaling_of(self)
        self.configure(background=resolve(SURFACE), height=round(self.HEIGHT * scale))
        self.delete("all")
        self._hits = []
        width = self.winfo_width()
        if width < 40:
            return
        small = native_font(11, "normal", scale)
        bounds = self._bounds()
        if bounds is None:
            self.create_text(width / 2, self.HEIGHT * scale / 2, text=self._message, fill=resolve(MUTED), font=native_font(13, "normal", scale), width=width - 20)
            return
        first, last = bounds
        pad = 16 * scale
        span = (last - first).total_seconds()

        def x_of(moment: datetime) -> float:
            return pad + (width - 2 * pad) * (moment - first).total_seconds() / span

        top, bottom = 10 * scale, 44 * scale
        middle = (top + bottom) / 2
        self.create_line(pad, middle, width - pad, middle, fill=resolve(BORDER), width=max(1, round(2 * scale)))
        for item in self._periods:
            left, right = x_of(item.start), x_of(item.end)
            hint = f"{item.label} · {item.start:%H:%M}–{item.end:%H:%M} · {item.minutes} dk"
            self._hits.append((left, right, hint))
            if item.kind != PERIOD_LESSON:
                continue
            if self._now >= item.end:
                fill, ink = resolve(SURFACE_ALT), resolve(MUTED)
            elif self._now >= item.start:
                fill, ink = resolve(ACCENT), resolve(("#FFFFFF", "#032C31"))
            else:
                fill, ink = resolve(ACCENT_SOFT), resolve(ACCENT_SOFT_INK)
            self._rounded(left + scale, top, right - scale, bottom, 6 * scale, fill)
            if right - left > 16 * scale:
                self.create_text((left + right) / 2, middle, text=item.short, fill=ink, font=native_font(13, "bold", scale))
        for at, label in self._marks:
            x = x_of(at)
            size = 4 * scale
            self.create_oval(x - size, bottom + 3 * scale, x + size, bottom + 3 * scale + 2 * size, fill=resolve(WARNING), outline="")
            self._hits.insert(0, (x - 5 * scale, x + 5 * scale, f"{at:%H:%M} · {label}"))
        hours = max(1, round(span / 3600))
        step = max(1, -(-hours * round(46 * scale) // max(1, round(width - 2 * pad))))
        moment = first
        while moment <= last:
            self.create_text(x_of(moment), 64 * scale, text=f"{moment:%H:%M}", fill=resolve(MUTED), font=small)
            if moment > last - timedelta(hours=step):
                break
            moment += timedelta(hours=step)
        if first <= self._now <= last:
            x = x_of(self._now)
            line = resolve(CRITICAL)
            self.create_line(x, 5 * scale, x, 54 * scale, fill=line, width=max(2, round(2 * scale)))
            self.create_polygon(x - 5 * scale, 2 * scale, x + 5 * scale, 2 * scale, x, 9 * scale, fill=line, outline="")

    def _rounded(self, x0: float, y0: float, x1: float, y1: float, radius: float, fill: str) -> None:
        r = min(radius, max(0.0, (x1 - x0) / 2))
        points = (
            x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r, x1, y1,
            x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y1 - r, x0, y0 + r, x0, y0 + r, x0, y0,
        )
        self.create_polygon(points, smooth=True, fill=fill, outline="")

    def _hover(self, event: tk.Event) -> None:
        self._on_hover(next((hint for left, right, hint in self._hits if left <= event.x <= right), ""))


class YearCalendar(tk.Canvas):
    """Ders yılının bütün aylarını gün türüne göre renklendiren takvim."""

    def __init__(self, parent: tk.Misc, on_select: Callable[[DayInfo], None]) -> None:
        super().__init__(parent, highlightthickness=0, borderwidth=0, height=360)
        self._on_select = on_select
        self._months: tuple[tuple[int, int], ...] = ()
        self._days: dict[date, DayInfo] = {}
        self._today = date.today()
        self._selected: date | None = None
        self._cells: list[tuple[float, float, float, float, date]] = []
        self.bind("<Configure>", lambda _event: self.redraw())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", lambda event: self.configure(cursor="hand2" if self._day_at(event.x, event.y) else ""))

    def show(self, months: tuple[tuple[int, int], ...], days: dict[date, DayInfo], today: date) -> None:
        self._months, self._days, self._today = months, days, today
        if self._selected not in days:
            self._selected = today if today in days else None
        self.redraw()
        if self._selected is not None:
            self._on_select(days[self._selected])

    def redraw(self) -> None:
        self.configure(background=resolve(SURFACE))
        self.delete("all")
        self._cells = []
        width, height = self.winfo_width(), self.winfo_height()
        if width < 80 or height < 80 or not self._months:
            return
        scale = scaling_of(self)
        # Bütün aylar kaydırmasız sığsın: en büyük hücreyi veren sütun sayısı.
        best = max(range(2, 7), key=lambda count: self._cell_size(width, height, count))
        cell = min(self._cell_size(width, height, best), 34 * scale)
        rows = -(-len(self._months) // best)
        block_w, block_h = width / best, height / rows
        size = max(7, min(12, round(cell / scale * 0.52)))
        for index, (year, month) in enumerate(self._months):
            row, column = divmod(index, best)
            left = column * block_w + (block_w - 7 * cell) / 2
            top = row * block_h + 4 * scale
            self.create_text(left + 2 * scale, top, text=f"{MONTH_NAMES[month - 1]} {year}", anchor="nw", fill=resolve(INK), font=native_font(min(13, size + 2), "bold", scale))
            top += cell * 1.05
            for week_index, week in enumerate(calendar.Calendar(0).monthdatescalendar(year, month)):
                for day_index, day in enumerate(week):
                    if day.month != month:
                        continue
                    info = self._days.get(day)
                    fill, ink = DAY_COLORS[info.kind if info else DAY_CLOSED]
                    x0, y0 = left + day_index * cell, top + week_index * cell
                    gap = max(1.0, cell * 0.06)
                    outline = CRITICAL if day == self._today else (INK if day == self._selected else None)
                    self.create_rectangle(
                        x0 + gap, y0 + gap, x0 + cell - gap, y0 + cell - gap,
                        fill=resolve(fill), outline=resolve(outline) if outline else "", width=max(1, round(2 * scale)) if outline else 0,
                    )
                    self.create_text(x0 + cell / 2, y0 + cell / 2, text=str(day.day), fill=resolve(ink), font=native_font(size, "bold" if day == self._today else "normal", scale))
                    self._cells.append((x0, y0, x0 + cell, y0 + cell, day))

    def _cell_size(self, width: int, height: int, columns: int) -> float:
        rows = -(-len(self._months) // columns)
        return min(width / columns / 7.6, height / rows / 7.5)

    def _day_at(self, x: float, y: float) -> date | None:
        return next((day for x0, y0, x1, y1, day in self._cells if x0 <= x < x1 and y0 <= y < y1), None)

    def _click(self, event: tk.Event) -> None:
        day = self._day_at(event.x, event.y)
        if day is None or day not in self._days:
            return
        self._selected = day
        self.redraw()
        self._on_select(self._days[day])


class Toast:
    """Onay beklemeyen kısa bildirim; işi kesmez, birkaç saniyede kaybolur."""

    DURATION_MS = 4200

    def __init__(self, host: tk.Misc) -> None:
        self._host = host
        self._after_id: str | None = None
        self.frame = ctk.CTkFrame(host, fg_color=INK, bg_color=CANVAS, corner_radius=12)
        self._label = ctk.CTkLabel(self.frame, text="", image=icon("tamam", ("#6BE3DD", "#0F766E"), 18), compound="left", padx=10, text_color=SURFACE, justify="left", wraplength=420, font=ui_font(13, "bold"))
        self._label.pack(padx=12, pady=11)

    def show(self, text: str) -> None:
        self._cancel()
        self._label.configure(text=text)
        self.frame.place(relx=1.0, rely=1.0, x=-24, y=-22, anchor="se")
        self.frame.lift()
        self._after_id = self._host.after(self.DURATION_MS, self.hide)

    def hide(self) -> None:
        self._cancel()
        try:
            self.frame.place_forget()
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self._host.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None


def card(parent: tk.Misc, **options: object) -> ctk.CTkFrame:
    settings: dict[str, object] = {"fg_color": SURFACE, "corner_radius": 14, "border_width": 1, "border_color": BORDER}
    settings.update(options)
    return ctk.CTkFrame(parent, **settings)


def section_title(parent: tk.Misc, text: str, size: int = 14) -> ctk.CTkLabel:
    return ctk.CTkLabel(parent, text=text, text_color=INK, font=display_font(size), anchor="w")


def legend(parent: tk.Misc, items: Iterable[tuple[str, str]]) -> ctk.CTkFrame:
    """Gün türü renklerinin açıklaması."""
    row = ctk.CTkFrame(parent, fg_color="transparent")
    for kind, text in items:
        fill, _ink = DAY_COLORS[kind]
        ctk.CTkFrame(row, width=14, height=14, corner_radius=4, fg_color=fill, border_width=1, border_color=BORDER).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(row, text=text, text_color=INK_SUBTLE, font=ui_font(12)).pack(side="left", padx=(0, 12))
    return row
