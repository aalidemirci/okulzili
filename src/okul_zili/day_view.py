"""Genel durum ve akademik takvim görünümlerinin Tk'siz hesapları.

Buradaki işlevler yalnız okur: takvim motorunun ürettiği olaylardan günün ders
ve teneffüs aralıklarını, zil listesinin durum etiketlerini ve bir günün
takvimdeki türünü çıkarır. Zil kararı burada verilmez.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
import re

from .calendar_engine import CalendarEngine
from .domain import BellEvent, EventSpec, EventType, ExceptionKind, SchoolConfig
from .holidays import holiday_name, is_teaching_day


PERIOD_LESSON = "ders"
PERIOD_BREAK = "teneffus"
# Bu süreden uzun ders arası, teneffüs değil uzun ara (öğle arası) sayılır.
LONG_BREAK_MINUTES = 25

_LESSON_SUFFIX = " öğretmen zili"
_LESSON_NUMBER = re.compile(r"(\d+(?:-\d+)?)\. ders")


@dataclass(frozen=True, slots=True)
class Period:
    """Günün akışındaki tek aralık: ders ya da iki ders arası."""

    start: datetime
    end: datetime
    kind: str
    label: str
    short: str
    session: str = "normal"

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


@dataclass(frozen=True, slots=True)
class PeriodProgress:
    label: str
    detail: str
    fraction: float


@dataclass(frozen=True, slots=True)
class BellRow:
    event_id: str
    time_text: str
    label: str
    status: str
    tone: str  # "past" | "next" | "future" | "problem"


@dataclass(frozen=True, slots=True)
class DayInfo:
    """Takvimde bir günün türü ve okunur açıklaması."""

    day: date
    kind: str  # DAY_KINDS anahtarlarından biri
    title: str


DAY_LESSON = "ders"
DAY_HOLIDAY = "tatil"
DAY_CLOSED = "kapali"
DAY_CEREMONY = "toren"
DAY_EXAM = "sinav"
DAY_SPECIAL = "ozel"
DAY_KINDS: dict[str, str] = {
    DAY_LESSON: "Ders günü",
    DAY_HOLIDAY: "Tatil",
    DAY_EXAM: "Sınav",
    DAY_CEREMONY: "Tören",
    DAY_SPECIAL: "Özel program",
    DAY_CLOSED: "Zil yok",
}


def day_periods(events: Iterable[BellEvent]) -> tuple[Period, ...]:
    """Ders başlangıç/bitiş olaylarını eşleyip ders ve ara aralıklarını döndürür.

    Eşleme oturum içindedir; ikili eğitimde sabahın bitişi öğleden sonranın
    başlangıcıyla karışmaz. Bitişi olmayan ders (elle silinmiş) atlanır.
    Oturumlar arasındaki boşluk ara sayılmaz.
    """
    items = tuple(events)
    starts: dict[str, list[BellEvent]] = {}
    ends: dict[str, list[BellEvent]] = {}
    for event in items:
        if event.event_type is EventType.LESSON_START:
            starts.setdefault(event.session, []).append(event)
        elif event.event_type is EventType.LESSON_END:
            ends.setdefault(event.session, []).append(event)
    periods: list[Period] = []
    for session, opening in starts.items():
        opening.sort(key=lambda item: item.scheduled_at)
        closing = sorted(ends.get(session, ()), key=lambda item: item.scheduled_at)
        previous: Period | None = None
        for index, start in enumerate(opening):
            following = opening[index + 1].scheduled_at if index + 1 < len(opening) else None
            end = next(
                (
                    item.scheduled_at
                    for item in closing
                    if item.scheduled_at > start.scheduled_at
                    and (following is None or item.scheduled_at <= following)
                    and _same_lesson(start.label, item.label)
                ),
                None,
            )
            if end is None:
                previous = None
                continue
            label = start.label.removesuffix(_LESSON_SUFFIX)
            number = _LESSON_NUMBER.search(label)
            lesson = Period(
                start.scheduled_at,
                end,
                PERIOD_LESSON,
                label,
                number.group(1).replace("-", "–") if number else str(index + 1),
                session,
            )
            if previous is not None and previous.end < lesson.start:
                minutes = int((lesson.start - previous.end).total_seconds() // 60)
                name = "Uzun ara" if minutes >= LONG_BREAK_MINUTES else "Teneffüs"
                periods.append(Period(previous.end, lesson.start, PERIOD_BREAK, name, "", session))
            periods.append(lesson)
            previous = lesson
    periods.extend(_exam_periods(items))
    periods.sort(key=lambda item: (item.start, item.end))
    return tuple(periods)


@dataclass(frozen=True, slots=True)
class LessonSlot:
    """Haftalık programda bir ders satırı; konumlar olay listesindeki sıralardır."""

    session: str
    position: int  # oturum içindeki sıra (0'dan başlar)
    start: int
    student: int | None
    end: int | None
    transitions: tuple[int, ...] = ()


def lesson_slots(events: Sequence[EventSpec]) -> tuple[LessonSlot, ...]:
    """Her ders başlangıcını kendi öğrenci zili, bitişi ve sınıf değişimiyle eşler.

    Eşleme sıra numarasıyla değil saatle yapılır: bir dersin öğrenci zili ya da
    bitişi silinmişse sonraki derslerin zilleri bir üst satıra kaymaz. Öğrenci
    zili önceki başlangıç ile bu başlangıç, bitiş bu başlangıç ile sonraki
    başlangıç arasında aranır; ikisi de aynı oturumdandır.
    """
    slots: list[LessonSlot] = []
    order = sorted(range(len(events)), key=lambda index: events[index].at)
    for session in dict.fromkeys(events[index].session for index in order):
        own = [index for index in order if events[index].session == session]
        starts = [index for index in own if events[index].event_type is EventType.LESSON_START]
        for position, start in enumerate(starts):
            at = events[start].at
            before = events[starts[position - 1]].at if position else None
            after = events[starts[position + 1]].at if position + 1 < len(starts) else None
            previous_end = slots[-1].end if position else None
            floor = events[previous_end].at if previous_end is not None else before
            students = [
                index
                for index in own
                if events[index].event_type is EventType.PREPARATION
                and events[index].at <= at
                and (floor is None or events[index].at >= floor)
            ]
            ends = [
                index
                for index in own
                if events[index].event_type is EventType.LESSON_END
                and events[index].at > at
                and (after is None or events[index].at <= after)
            ]
            end = ends[0] if ends else None
            transitions = tuple(
                index
                for index in own
                if end is not None
                and events[index].event_type is EventType.BLOCK_TRANSITION
                and at < events[index].at < events[end].at
            )
            slots.append(LessonSlot(session, position, start, students[-1] if students else None, end, transitions))
    return tuple(sorted(slots, key=lambda item: events[item.start].at))


def _same_lesson(start_label: str, end_label: str) -> bool:
    """Bitişin başka bir derse ait olduğu numarasından belliyse eşleme.

    Sınav penceresi ders zillerini susturduğunda 1. dersin bitişi listede
    olmaz; 2. dersin bitişi ona sayılırsa şerit 1. dersi iki kat uzun gösterir.
    """
    first, second = _LESSON_NUMBER.search(start_label), _LESSON_NUMBER.search(end_label)
    return first is None or second is None or first.group(1) == second.group(1)


def _exam_periods(events: Iterable[BellEvent]) -> list[Period]:
    """Planlı sınavların "başladı" ve "bitti" anonsları arasındaki süreler."""
    periods: list[Period] = []
    opening: BellEvent | None = None
    for event in sorted(events, key=lambda item: item.scheduled_at):
        if event.sound_id == "sinav_basladi":
            opening = event
        elif event.sound_id == "sinav_bitti" and opening is not None:
            number = str(len(periods) + 1)
            periods.append(Period(opening.scheduled_at, event.scheduled_at, PERIOD_LESSON, f"{number}. sınav", f"S{number}", "sinav"))
            opening = None
    return periods


def current_period(periods: Iterable[Period], now: datetime) -> Period | None:
    """Şu an içinde bulunulan aralık; ders, arayla çakışırsa ders öne geçer."""
    matches = [item for item in periods if item.start <= now < item.end]
    return min(matches, key=lambda item: item.kind != PERIOD_LESSON, default=None)


def period_progress(periods: tuple[Period, ...], now: datetime) -> PeriodProgress | None:
    """Ana kartın orta sütunu: hangi derste/arada olunduğu ve kalan süre."""
    if not periods:
        return None
    current = current_period(periods, now)
    if current is None:
        if now < periods[0].start:
            return PeriodProgress("Dersler başlamadı", f"İlk ders {periods[0].start:%H:%M}", 0.0)
        if now >= max(item.end for item in periods):
            return PeriodProgress("Dersler bitti", f"Son ders {max(item.end for item in periods):%H:%M}'de bitti", 1.0)
        upcoming = next(item for item in periods if item.start > now)
        return PeriodProgress("Oturum arası", f"Sıradaki ders {upcoming.start:%H:%M}", 0.0)
    total = (current.end - current.start).total_seconds()
    elapsed = (now - current.start).total_seconds()
    remaining = max(1, int(-(-(total - elapsed) // 60)))
    return PeriodProgress(
        current.label,
        f"{current.start:%H:%M}–{current.end:%H:%M} · bitmesine {remaining} dk",
        max(0.0, min(1.0, elapsed / total)) if total > 0 else 1.0,
    )


def bell_rows(
    events: Iterable[BellEvent],
    now: datetime,
    *,
    effective_time: Callable[[BellEvent], datetime],
    outcomes: Mapping[str, str],
    next_event_id: str | None,
    silenced: bool = False,
) -> tuple[BellRow, ...]:
    """Bugünün zil listesi.

    Geçmiş bir zilin "çaldı" olduğu yalnız bu çalışmada sonucu görülmüşse
    (``outcomes``) yazılır; sonucu bilinmeyen (uygulama açılmadan önceki) zil
    "geçti" diye gösterilir, çalmış gibi sunulmaz.
    """
    rows: list[tuple[datetime, int, BellRow]] = []
    for event in events:
        at = effective_time(event)
        deferred = at != event.scheduled_at
        outcome = outcomes.get(event.event_id)
        if outcome is not None:
            status, tone = outcome, "past" if outcome == OUTCOME_PLAYED else "problem"
        elif at <= now:
            status, tone = "Geçti", "past"
        elif silenced:
            status, tone = "Çalmayacak", "problem"
        elif event.event_id == next_event_id:
            status, tone = ("Sıradaki · ertelendi" if deferred else "Sıradaki"), "next"
        else:
            status, tone = ("Ertelendi" if deferred else ""), "future"
        rows.append((at, event.sequence, BellRow(event.event_id, at.strftime("%H:%M"), event.label, status, tone)))
    rows.sort(key=lambda item: (item[0], item[1]))
    return tuple(row for _at, _sequence, row in rows)


OUTCOME_PLAYED = "Çaldı"
OUTCOME_FALLBACK = "Yedek bip"
OUTCOME_STOPPED = "Durduruldu"
OUTCOME_FAILED = "Çalmadı"


def notice_outcome(notice: object) -> str | None:
    """Zamanlayıcı bildiriminden zilin sonucu; bildirim bir olaya ait değilse ``None``.

    Sonuçsuz uyarı (kaçırıldı, sessize alındı, duraklatıldı) "Çalmadı"dır.
    Bekletilen zilin uyarısı da sonuçsuzdur; yeniden denenip çalınca sonraki
    bildirim bu etiketi değiştirir.
    """
    if getattr(notice, "event", None) is None:
        return None
    result = getattr(notice, "result", None)
    if result is None:
        return OUTCOME_FAILED if getattr(notice, "level", "") in ("uyarı", "kritik") else None
    if getattr(result, "stopped", False):
        return OUTCOME_STOPPED
    if getattr(result, "used_fallback", False):
        return OUTCOME_FALLBACK
    return OUTCOME_PLAYED if getattr(result, "success", False) else OUTCOME_FAILED


def describe_day(config: SchoolConfig, engine: CalendarEngine, day: date) -> DayInfo:
    """Bir günün takvimdeki türü. Karar motorun ürettiği olaylara dayanır.

    Tür, günü değiştiren en belirgin kurala göre seçilir: sınav, tören, özel
    program, tatil. Tatil günündeki tören "tören" görünür çünkü o gün ses çalar.
    """
    resolution = engine.resolve(day)
    rules = {rule.name: rule for rule in config.date_rules if rule.matches(day)}
    applied = [rules[name] for name in resolution.applied_rules if name in rules]
    calendar = config.academic_calendar
    closure = holiday_name(calendar, datetime.combine(day, time(8, 0))) if calendar is not None else None
    count = len(resolution.events)
    names = ", ".join(rule.name for rule in applied)
    ringing = f"{count} zil ve anons" if count else "zil yok"
    for kind, target in (
        (ExceptionKind.EXAM, DAY_EXAM),
        (ExceptionKind.CEREMONY, DAY_CEREMONY),
        (ExceptionKind.HOLIDAY, DAY_HOLIDAY),
    ):
        if any(rule.kind is kind for rule in applied):
            return DayInfo(day, target, f"{names} · {ringing}")
    if applied:
        return DayInfo(day, DAY_SPECIAL, f"{names} · {ringing}")
    if closure is not None:
        return DayInfo(day, DAY_HOLIDAY, f"{closure} · {ringing}")
    if count:
        half = holiday_name(calendar, datetime.combine(day, time(13, 0))) if calendar is not None else None
        if half:
            return DayInfo(day, DAY_SPECIAL, f"{half} · 13.00'ten sonra zil yok · {ringing}")
        return DayInfo(day, DAY_LESSON, f"Ders günü · {ringing}")
    if day.weekday() >= 5:
        return DayInfo(day, DAY_CLOSED, "Hafta sonu · zil yok")
    if calendar is not None and not is_teaching_day(calendar, day):
        return DayInfo(day, DAY_CLOSED, "Ders dönemi dışında · zil yok")
    return DayInfo(day, DAY_CLOSED, "Bu güne program tanımlı değil · zil yok")


def academic_months(start: date, end: date, limit: int = 12) -> tuple[tuple[int, int], ...]:
    """Ders yılını kapsayan (yıl, ay) dizisi; en çok ``limit`` ay."""
    months: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month) and len(months) < limit:
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return tuple(months)


def relative_when(start: date, end: date, today: date) -> str:
    """Bir tarih aralığının bugüne göre konumu: "Geçti", "Bugün", "3 gün sonra"."""
    if end < today:
        return "Geçti"
    if start > today:
        days = (start - today).days
        return "Yarın" if days == 1 else f"{days} gün sonra"
    return "Bugün" if start == end else "Sürüyor"
