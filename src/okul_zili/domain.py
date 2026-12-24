from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum, IntEnum
import hashlib
import re
from pathlib import PurePosixPath
from typing import Iterable


CURRENT_SCHEMA_VERSION = 7


class EventType(str, Enum):
    PREPARATION = "hazirlik"
    LESSON_START = "ders_baslangici"
    BLOCK_TRANSITION = "blok_ici_gecis"
    LESSON_END = "ders_bitisi"
    BREAK_END = "teneffus_bitisi"
    ANNOUNCEMENT = "anons"
    CEREMONY = "toren"
    MANUAL = "manuel"


# weekly_schedule yalnız bu türleri (ders akışı iskeleti) içerir; elle eklenen
# anons/tören/manuel olaylar SchoolConfig.extra_events'te ayrı tutulur. Bu
# ayrım, ayar kaydı veya program üretiminin elle eklenen olayları silmesini
# yapısal olarak engeller (v7 şemasının nedeni).
LESSON_FLOW_TYPES = frozenset(
    (
        EventType.PREPARATION,
        EventType.LESSON_START,
        EventType.BLOCK_TRANSITION,
        EventType.LESSON_END,
    )
)


class ExceptionKind(str, Enum):
    HOLIDAY = "tatil"
    DATE_SCHEDULE = "tarihe_ozel_program"
    CEREMONY = "toren"
    MAKEUP = "telafi"
    SHORTENED = "kisaltilmis_gun"
    EXAM = "sinav"


class RulePriority(IntEnum):
    WEEKLY = 10
    HOLIDAY = 20
    SHORTENED = 30
    MAKEUP = 40
    CEREMONY_OR_EXAM = 50
    DATE_SCHEDULE = 60


_CLOCK_TEXT = re.compile(r"(\d{1,2})[:.](\d{2})(?::00)?")


def parse_clock(text: str) -> time:
    """Kullanıcının yazdığı saati okur: "8:20", "08:20" ve "08.20" aynı saattir.

    ``time.fromisoformat`` burada kullanılmaz: Python 3.11'den itibaren
    "08.20"yi 08 saat ve saniyenin beşte biri sayar, zil 20 dakika erken çalardı.
    """
    match = _CLOCK_TEXT.fullmatch(text.strip())
    hour, minute = (int(match.group(1)), int(match.group(2))) if match else (24, 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"“{text.strip()}” geçerli bir saat değil. Saati SS:DD biçiminde yazın (ör. 08:20).")
    return time(hour, minute)


def _stored_clock(value: object) -> str:
    """Kayıtlı ders saatini SS:DD biçimine getirir; eski sürümlerin gevşek yazımı da okunur."""
    text = str(value)
    try:
        return parse_clock(text).strftime("%H:%M")
    except ValueError:
        try:
            return time.fromisoformat(text).strftime("%H:%M")
        except ValueError:
            # Doğrulama anlaşılır hata üretsin diye olduğu gibi bırakılır.
            return text


@dataclass(frozen=True, slots=True)
class SessionSchedule:
    session_id: str = "normal"
    name: str = "Normal"
    first_lesson: str = "08:20"
    lesson_count: int = 8
    lesson_minutes: int = 40
    break_minutes: int = 10
    lunch_after: int = 4
    lunch_minutes: int = 45
    student_bell_enabled: bool = True
    student_bell_minutes: int = 2
    block_sizes: tuple[int, ...] = ()
    block_transition_bell_enabled: bool = True

    @property
    def effective_blocks(self) -> tuple[int, ...]:
        return self.block_sizes or (1,) * self.lesson_count

    def validate(self, prefix: str = "") -> list[str]:
        errors: list[str] = []
        if not self.session_id.strip():
            errors.append(f"{prefix}oturum kimliği boş olamaz.")
        if not self.name.strip():
            errors.append(f"{prefix}oturum adı boş olamaz.")
        try:
            parse_clock(self.first_lesson)
        except ValueError:
            errors.append(f"{prefix}ilk ders saati geçersiz; SS:DD biçiminde yazın (ör. 08:20).")
        if not 1 <= self.lesson_count <= 20:
            errors.append(f"{prefix}ders sayısı 1–20 olmalıdır.")
        if not 1 <= self.lesson_minutes <= 180:
            errors.append(f"{prefix}ders süresi 1–180 dakika olmalıdır.")
        if not 0 <= self.break_minutes <= 180:
            errors.append(f"{prefix}teneffüs süresi 0–180 dakika olmalıdır.")
        if not 0 <= self.lunch_after <= self.lesson_count:
            errors.append(f"{prefix}uzun ara konumu ders sayısını aşamaz.")
        if not 0 <= self.lunch_minutes <= 240:
            errors.append(f"{prefix}uzun ara 0–240 dakika olmalıdır.")
        if not 0 <= self.student_bell_minutes <= 30:
            errors.append(f"{prefix}öğrenci zili farkı 0–30 dakika olmalıdır.")
        if self.student_bell_enabled and self.student_bell_minutes == 0:
            errors.append(f"{prefix}öğrenci ve öğretmen zilleri aynı dakikaya ayarlanamaz.")
        blocks = self.effective_blocks
        if any(size < 1 for size in blocks) or sum(blocks) != self.lesson_count:
            errors.append(f"{prefix}blok düzeninin toplamı ders sayısına eşit olmalıdır.")
        boundaries: list[int] = []
        completed = 0
        for size in blocks:
            completed += size
            boundaries.append(completed)
        if self.lunch_after and self.lunch_after not in boundaries:
            errors.append(f"{prefix}uzun ara bir ders bloğunun içine yerleştirilemez; blok sınırını seçin.")
        for boundary in boundaries[:-1]:
            gap = self.lunch_minutes if boundary == self.lunch_after else self.break_minutes
            if self.student_bell_enabled and self.student_bell_minutes > gap:
                errors.append(
                    f"{prefix}{boundary}. dersten sonraki ara, öğrenci zili farkından kısa olamaz."
                )
        return errors

    def to_dict(self) -> dict[str, object]:
        return {
            "session_id": self.session_id,
            "name": self.name,
            "first_lesson": self.first_lesson,
            "lesson_count": self.lesson_count,
            "lesson_minutes": self.lesson_minutes,
            "break_minutes": self.break_minutes,
            "lunch_after": self.lunch_after,
            "lunch_minutes": self.lunch_minutes,
            "student_bell_enabled": self.student_bell_enabled,
            "student_bell_minutes": self.student_bell_minutes,
            "block_sizes": list(self.block_sizes),
            "block_transition_bell_enabled": self.block_transition_bell_enabled,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "SessionSchedule":
        return cls(
            session_id=str(raw.get("session_id", "normal")),
            name=str(raw.get("name", "Normal")),
            first_lesson=_stored_clock(raw.get("first_lesson", "08:20")),
            lesson_count=int(raw.get("lesson_count", 8)),
            lesson_minutes=int(raw.get("lesson_minutes", 40)),
            break_minutes=int(raw.get("break_minutes", 10)),
            lunch_after=int(raw.get("lunch_after", 4)),
            lunch_minutes=int(raw.get("lunch_minutes", 45)),
            student_bell_enabled=bool(raw.get("student_bell_enabled", True)),
            student_bell_minutes=int(raw.get("student_bell_minutes", 2)),
            block_sizes=tuple(int(item) for item in raw.get("block_sizes", [])),  # type: ignore[arg-type]
            block_transition_bell_enabled=bool(raw.get("block_transition_bell_enabled", True)),
        )


@dataclass(frozen=True, slots=True)
class DaySchedule:
    first_lesson: str = "08:20"
    lesson_count: int = 8
    lesson_minutes: int = 40
    break_minutes: int = 10
    lunch_after: int = 4
    lunch_minutes: int = 45
    student_bell_enabled: bool = True
    student_bell_minutes: int = 2
    sessions: tuple[SessionSchedule, ...] = ()

    @property
    def effective_sessions(self) -> tuple[SessionSchedule, ...]:
        if self.sessions:
            return self.sessions
        return (
            SessionSchedule(
                first_lesson=self.first_lesson,
                lesson_count=self.lesson_count,
                lesson_minutes=self.lesson_minutes,
                break_minutes=self.break_minutes,
                lunch_after=self.lunch_after,
                lunch_minutes=self.lunch_minutes,
                student_bell_enabled=self.student_bell_enabled,
                student_bell_minutes=self.student_bell_minutes,
            ),
        )

    @property
    def is_dual(self) -> bool:
        return len(self.effective_sessions) > 1

    def validate(self, weekday: int | None = None) -> list[str]:
        prefix = f"{weekday}. gün: " if weekday is not None else ""
        sessions = self.effective_sessions
        errors: list[str] = []
        identifiers = [item.session_id.casefold() for item in sessions]
        if len(identifiers) != len(set(identifiers)):
            errors.append(f"{prefix}oturum kimlikleri benzersiz olmalıdır.")
        for session in sessions:
            errors.extend(session.validate(f"{prefix}{session.name}: "))

        bounds: list[tuple[int, int, str, int]] = []
        for session in sessions:
            try:
                parsed = parse_clock(session.first_lesson)
            except ValueError:
                continue
            cursor = parsed.hour * 60 + parsed.minute
            start = cursor
            completed = 0
            for index, size in enumerate(session.effective_blocks):
                cursor += size * session.lesson_minutes
                completed += size
                if index < len(session.effective_blocks) - 1:
                    cursor += session.lunch_minutes if completed == session.lunch_after else session.break_minutes
            if cursor >= 24 * 60:
                errors.append(f"{prefix}{session.name}: program aynı gün içinde bitmelidir.")
            # Öğrenci zili oturum başlangıcından önce çaldığı için oturumun
            # gerçek ilk sesi bu kadar dakika erkendir; çakışma denetimi onu
            # da kapsar (aksi hâlde öğle öğrenci zili sabahın son dersinde çalar).
            lead = session.student_bell_minutes if session.student_bell_enabled else 0
            bounds.append((start, cursor, session.name, lead))
        bounds.sort()
        for previous, current in zip(bounds, bounds[1:]):
            if current[0] - current[3] <= previous[1]:
                errors.append(
                    f"{prefix}{previous[2]} ile {current[2]} oturumları veya geçiş zilleri çakışıyor."
                )
        return errors

    def to_dict(self) -> dict[str, object]:
        return {
            "first_lesson": self.first_lesson,
            "lesson_count": self.lesson_count,
            "lesson_minutes": self.lesson_minutes,
            "break_minutes": self.break_minutes,
            "lunch_after": self.lunch_after,
            "lunch_minutes": self.lunch_minutes,
            "student_bell_enabled": self.student_bell_enabled,
            "student_bell_minutes": self.student_bell_minutes,
            "sessions": [item.to_dict() for item in self.sessions],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "DaySchedule":
        return cls(
            first_lesson=_stored_clock(raw.get("first_lesson", "08:20")),
            lesson_count=int(raw.get("lesson_count", 8)),
            lesson_minutes=int(raw.get("lesson_minutes", 40)),
            break_minutes=int(raw.get("break_minutes", 10)),
            lunch_after=int(raw.get("lunch_after", 4)),
            lunch_minutes=int(raw.get("lunch_minutes", 45)),
            student_bell_enabled=bool(raw.get("student_bell_enabled", True)),
            student_bell_minutes=int(raw.get("student_bell_minutes", 2)),
            sessions=tuple(
                SessionSchedule.from_dict(item)
                for item in raw.get("sessions", [])  # type: ignore[union-attr]
            ),
        )


@dataclass(frozen=True, slots=True)
class DateRange:
    name: str
    start: date
    end: date

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "start": self.start.isoformat(), "end": self.end.isoformat()}

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "DateRange":
        return cls(str(raw["name"]), date.fromisoformat(str(raw["start"])), date.fromisoformat(str(raw["end"])))


@dataclass(frozen=True, slots=True)
class AcademicCalendar:
    label: str
    teaching_start: date
    teaching_end: date
    term1_start: date
    term1_end: date
    term2_start: date
    term2_end: date
    breaks: tuple[DateRange, ...] = ()
    ramadan_start: date | None = None
    ramadan_end: date | None = None
    sacrifice_start: date | None = None
    sacrifice_end: date | None = None
    official_holidays_enabled: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.teaching_end < self.teaching_start:
            errors.append("Ders yılı bitişi başlangıçtan önce olamaz.")
        if self.term1_end < self.term1_start or self.term2_end < self.term2_start:
            errors.append("Dönem bitişi başlangıçtan önce olamaz.")
        if not (self.teaching_start <= self.term1_start <= self.term1_end <= self.teaching_end):
            errors.append("Birinci dönem ders yılı sınırları içinde olmalıdır.")
        if not (self.teaching_start <= self.term2_start <= self.term2_end <= self.teaching_end):
            errors.append("İkinci dönem ders yılı sınırları içinde olmalıdır.")
        for period in self.breaks:
            if period.end < period.start:
                errors.append(f"{period.name}: bitiş başlangıçtan önce olamaz.")
        for name, start, end in (
            ("Ramazan Bayramı", self.ramadan_start, self.ramadan_end),
            ("Kurban Bayramı", self.sacrifice_start, self.sacrifice_end),
        ):
            if (start is None) != (end is None):
                errors.append(f"{name}: başlangıç ve bitiş birlikte girilmelidir.")
            elif start and end and end < start:
                errors.append(f"{name}: bitiş başlangıçtan önce olamaz.")
        return errors

    def to_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "teaching_start": self.teaching_start.isoformat(),
            "teaching_end": self.teaching_end.isoformat(),
            "term1_start": self.term1_start.isoformat(),
            "term1_end": self.term1_end.isoformat(),
            "term2_start": self.term2_start.isoformat(),
            "term2_end": self.term2_end.isoformat(),
            "breaks": [item.to_dict() for item in self.breaks],
            "ramadan_start": self.ramadan_start.isoformat() if self.ramadan_start else None,
            "ramadan_end": self.ramadan_end.isoformat() if self.ramadan_end else None,
            "sacrifice_start": self.sacrifice_start.isoformat() if self.sacrifice_start else None,
            "sacrifice_end": self.sacrifice_end.isoformat() if self.sacrifice_end else None,
            "official_holidays_enabled": self.official_holidays_enabled,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "AcademicCalendar":
        optional_date = lambda value: date.fromisoformat(str(value)) if value else None
        return cls(
            label=str(raw.get("label", "Öğretim yılı")),
            teaching_start=date.fromisoformat(str(raw["teaching_start"])),
            teaching_end=date.fromisoformat(str(raw["teaching_end"])),
            term1_start=date.fromisoformat(str(raw["term1_start"])),
            term1_end=date.fromisoformat(str(raw["term1_end"])),
            term2_start=date.fromisoformat(str(raw["term2_start"])),
            term2_end=date.fromisoformat(str(raw["term2_end"])),
            breaks=tuple(DateRange.from_dict(item) for item in raw.get("breaks", [])),  # type: ignore[arg-type]
            ramadan_start=optional_date(raw.get("ramadan_start")),
            ramadan_end=optional_date(raw.get("ramadan_end")),
            sacrifice_start=optional_date(raw.get("sacrifice_start")),
            sacrifice_end=optional_date(raw.get("sacrifice_end")),
            official_holidays_enabled=bool(raw.get("official_holidays_enabled", True)),
        )


@dataclass(frozen=True, slots=True)
class EventSpec:
    at: time
    event_type: EventType
    label: str
    sound_id: str
    session: str = "normal"
    sequence: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "at": self.at.strftime("%H:%M:%S"),
            "event_type": self.event_type.value,
            "label": self.label,
            "sound_id": self.sound_id,
            "session": self.session,
            "sequence": self.sequence,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "EventSpec":
        return cls(
            at=time.fromisoformat(str(raw["at"])),
            event_type=EventType(str(raw["event_type"])),
            label=str(raw["label"]),
            sound_id=str(raw["sound_id"]),
            session=str(raw.get("session", "normal")),
            sequence=int(raw.get("sequence", 0)),
        )


@dataclass(frozen=True, slots=True)
class BellEvent:
    event_id: str
    scheduled_at: datetime
    event_type: EventType
    label: str
    sound_id: str
    session: str
    sequence: int
    source: str

    @classmethod
    def create(cls, day: date, spec: EventSpec, source: str) -> "BellEvent":
        scheduled_at = datetime.combine(day, spec.at)
        # Kimlik yalnız zilin KENDİSİNİ tanımlayan alanlardan türetilir; kaynak
        # kural adı bilinçli olarak dışarıda tutulur. Aksi hâlde gün içinde bir
        # tören kuralı eklemek/adını düzeltmek günün tüm kimliklerini değiştirir
        # ve tolerans içindeki zil ikinci kez çalardı (D1). Formül değişirse
        # scheduler.STATE_IDENTITY_VERSION artırılır.
        identity = "|".join(
            (
                day.isoformat(),
                spec.at.isoformat(),
                spec.event_type.value,
                spec.sound_id,
                spec.session,
                str(spec.sequence),
            )
        )
        event_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        return cls(
            event_id=event_id,
            scheduled_at=scheduled_at,
            event_type=spec.event_type,
            label=spec.label,
            sound_id=spec.sound_id,
            session=spec.session,
            sequence=spec.sequence,
            source=source,
        )


def shift_time(moment: time, minutes: int) -> time | None:
    """Saati dakika kadar kaydırır; gün dışına taşarsa None döndürür."""
    shifted = datetime.combine(date(2000, 1, 2), moment) + timedelta(minutes=minutes)
    return shifted.time() if shifted.date() == date(2000, 1, 2) else None


@dataclass(frozen=True, slots=True)
class ExamSlot:
    start: time
    minutes: int = 40

    @property
    def end(self) -> time | None:
        return shift_time(self.start, self.minutes)

    def to_dict(self) -> dict[str, object]:
        return {"start": self.start.strftime("%H:%M"), "minutes": self.minutes}

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "ExamSlot":
        return cls(time.fromisoformat(str(raw["start"])), int(raw.get("minutes", 40)))  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class ExamPlan:
    """Sınav günlerinin oturumları; anons olayları bundan türetilir (exams.py).

    ``DateRule.events`` türetilmiş olayları, ``DateRule.exam_plan`` ise yeniden
    düzenleme için kaynağı tutar. Sınav penceresi hazırlık anonsundan süre
    bitimine kadardır; ``keep_lesson_bells`` açıkken yalnız pencere içindeki
    ders zilleri susar, kapalıyken günün tüm haftalık zilleri susar.
    """

    slots: tuple[ExamSlot, ...]
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    lead_minutes: int = 5
    keep_lesson_bells: bool = True

    @property
    def ordered_slots(self) -> tuple[ExamSlot, ...]:
        return tuple(sorted(self.slots, key=lambda slot: slot.start))

    def windows(self) -> tuple[tuple[time, time], ...]:
        result: list[tuple[time, time]] = []
        for slot in self.ordered_slots:
            opening = shift_time(slot.start, -self.lead_minutes)
            if opening is not None and slot.end is not None:
                result.append((opening, slot.end))
        return tuple(result)

    def validate(self, prefix: str = "") -> list[str]:
        errors: list[str] = []
        if not self.slots:
            errors.append(f"{prefix}en az bir sınav oturumu girin.")
        if len(self.slots) > 8:
            errors.append(f"{prefix}bir günde en çok 8 sınav oturumu tanımlanabilir.")
        if not self.weekdays or any(day not in range(7) for day in self.weekdays):
            errors.append(f"{prefix}sınavın yapılacağı en az bir hafta günü seçin.")
        if not 0 <= self.lead_minutes <= 30:
            errors.append(f"{prefix}hazırlık anonsu sınavdan 0–30 dakika önce olmalıdır.")
        previous_end: time | None = None
        for index, slot in enumerate(self.ordered_slots, start=1):
            if not 5 <= slot.minutes <= 300:
                errors.append(f"{prefix}{index}. sınavın süresi 5–300 dakika olmalıdır.")
                continue
            opening = shift_time(slot.start, -self.lead_minutes)
            if opening is None or slot.end is None:
                errors.append(f"{prefix}{index}. sınav aynı gün içinde başlayıp bitmelidir.")
                continue
            if previous_end is not None and opening <= previous_end:
                errors.append(
                    f"{prefix}{index}. sınavın hazırlık anonsu ({opening.strftime('%H:%M')}) "
                    f"önceki sınavın bitişinden ({previous_end.strftime('%H:%M')}) sonra olmalıdır."
                )
            previous_end = slot.end
        return errors

    def to_dict(self) -> dict[str, object]:
        return {
            "slots": [slot.to_dict() for slot in self.ordered_slots],
            "weekdays": sorted(self.weekdays),
            "lead_minutes": self.lead_minutes,
            "keep_lesson_bells": self.keep_lesson_bells,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "ExamPlan":
        return cls(
            slots=tuple(ExamSlot.from_dict(item) for item in raw.get("slots", [])),  # type: ignore[union-attr]
            weekdays=tuple(int(day) for day in raw.get("weekdays", [0, 1, 2, 3, 4])),  # type: ignore[union-attr]
            lead_minutes=int(raw.get("lead_minutes", 5)),  # type: ignore[arg-type]
            keep_lesson_bells=bool(raw.get("keep_lesson_bells", True)),
        )


@dataclass(frozen=True, slots=True)
class DateRule:
    name: str
    kind: ExceptionKind
    start: date
    end: date
    events: tuple[EventSpec, ...] = ()
    target_weekday: int | None = None
    enabled: bool = True
    # Yalnız "Sınav planla" ile oluşturulan sınav kurallarında dolu. Planlı
    # sınav temel programı değiştirmez, üzerine bindirilir (calendar_engine).
    exam_plan: ExamPlan | None = None

    def matches(self, day: date) -> bool:
        return self.enabled and self.start <= day <= self.end

    @property
    def is_planned_exam(self) -> bool:
        return self.kind is ExceptionKind.EXAM and self.exam_plan is not None

    @property
    def priority(self) -> RulePriority:
        if self.kind is ExceptionKind.DATE_SCHEDULE:
            return RulePriority.DATE_SCHEDULE
        if self.kind in (ExceptionKind.CEREMONY, ExceptionKind.EXAM):
            return RulePriority.CEREMONY_OR_EXAM
        if self.kind is ExceptionKind.MAKEUP:
            return RulePriority.MAKEUP
        if self.kind is ExceptionKind.SHORTENED:
            return RulePriority.SHORTENED
        return RulePriority.HOLIDAY

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "name": self.name,
            "kind": self.kind.value,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "events": [item.to_dict() for item in self.events],
            "target_weekday": self.target_weekday,
            "enabled": self.enabled,
        }
        if self.exam_plan is not None:
            data["exam_plan"] = self.exam_plan.to_dict()
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "DateRule":
        plan_raw = raw.get("exam_plan")
        return cls(
            name=str(raw["name"]),
            kind=ExceptionKind(str(raw["kind"])),
            start=date.fromisoformat(str(raw["start"])),
            end=date.fromisoformat(str(raw["end"])),
            events=tuple(EventSpec.from_dict(item) for item in raw.get("events", [])),  # type: ignore[arg-type]
            target_weekday=(
                int(raw["target_weekday"])
                if raw.get("target_weekday") is not None
                else None
            ),
            enabled=bool(raw.get("enabled", True)),
            exam_plan=ExamPlan.from_dict(plan_raw) if isinstance(plan_raw, dict) else None,
        )


def _first_shared_exam_day(first: DateRule, second: DateRule) -> date | None:
    """İki planlı sınavın ikisinin de çaldığı ilk günü bulur; yoksa None."""
    assert first.exam_plan is not None and second.exam_plan is not None
    start = max(first.start, second.start)
    end = min(first.end, second.end)
    shared = set(first.exam_plan.weekdays) & set(second.exam_plan.weekdays)
    if start > end or not shared:
        return None
    # Hafta günleri 7 günde bir yinelenir; ilk hafta yeterlidir.
    for offset in range(min(7, (end - start).days + 1)):
        day = start + timedelta(days=offset)
        if day.weekday() in shared:
            return day
    return None


def exam_window_conflicts(
    rules: Iterable[DateRule],
    candidate: DateRule,
    *,
    exclude_name: str | None = None,
) -> list[str]:
    """Kaydedilecek planlı sınavın pencereleri başka planlı sınavla çakışıyor mu?

    Yalnız kaydetme yolunda çağrılır; ``SchoolConfig.validate``'e eklenmez ki
    bugün geçerli sayılan ayar dosyaları yüklenemez hâle gelmesin. İki kural
    ancak ikisi de etkin planlı sınavsa, tarih aralıkları ve hafta günleri en az
    bir günde kesişiyorsa ve pencereleri (hazırlık anonsundan süre bitimine,
    uçlar dahil — ``ExamPlan.validate`` ile aynı ölçüt) örtüşüyorsa çakışır.
    Yayın kapısı (``services._ring_gate``) sınav pencerelerini iç içe olmayan
    ardışık çiftler varsaydığından bu denetim zorunludur. ``exclude_name``
    düzenlenen kuralın kendisini dışarıda bırakır. Çakışma başına bir Türkçe
    ileti döner; boş liste çakışma yok demektir.
    """
    if not candidate.enabled or not candidate.is_planned_exam:
        return []
    assert candidate.exam_plan is not None
    candidate_windows = candidate.exam_plan.windows()
    messages: list[str] = []
    for rule in rules:
        if rule is candidate or not rule.enabled or not rule.is_planned_exam:
            continue
        if exclude_name is not None and rule.name == exclude_name:
            continue
        assert rule.exam_plan is not None
        day = _first_shared_exam_day(candidate, rule)
        if day is None:
            continue
        for opening, closing in candidate_windows:
            clash = next(
                (
                    (other_open, other_close)
                    for other_open, other_close in rule.exam_plan.windows()
                    if opening <= other_close and other_open <= closing
                ),
                None,
            )
            if clash is None:
                continue
            messages.append(
                f"“{candidate.name}” sınavının {opening.strftime('%H:%M')}–{closing.strftime('%H:%M')} "
                f"penceresi “{rule.name}” sınavının {clash[0].strftime('%H:%M')}–{clash[1].strftime('%H:%M')} "
                f"penceresiyle çakışıyor (ilk ortak gün {day.strftime('%d.%m.%Y')}). "
                "Aynı güne düşen sınavların saatleri (hazırlık anonsundan süre bitimine) ayrı olmalıdır."
            )
            break
    return messages


@dataclass(slots=True)
class SchoolConfig:
    schema_version: int
    school_name: str
    timezone: str
    preparation_enabled: bool
    selected_device: str
    sounds: dict[str, str]
    weekly_schedule: dict[int, tuple[EventSpec, ...]]
    extra_events: dict[int, tuple[EventSpec, ...]] = field(default_factory=dict)
    day_schedules: dict[int, DaySchedule] = field(default_factory=dict)
    academic_calendar: AcademicCalendar | None = None
    announcement_device: str | None = None
    date_rules: list[DateRule] = field(default_factory=list)
    grace_seconds: int = 90
    grace_seconds_by_type: dict[str, int] = field(default_factory=dict)
    recess_music_enabled: bool = False
    recess_music_volume: int = 20
    recess_music_track: str = "muzik_bach_prelud"
    bell_volume: int = 100
    time_check_enabled: bool = False
    # Haftalık yeni sürüm denetimi (update_check.py); varsayılan açık.
    update_check_enabled: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.schema_version != CURRENT_SCHEMA_VERSION:
            errors.append("Desteklenmeyen yapılandırma sürümü.")
        if not self.school_name.strip():
            errors.append("Okul adı boş olamaz.")
        if not 0 <= self.grace_seconds <= 3600:
            errors.append("Kaçırılan zil toleransı 0–3600 saniye olmalıdır.")
        if not 0 <= self.recess_music_volume <= 40:
            errors.append("Teneffüs müziği ses düzeyi %0–40 arasında olmalıdır.")
        if not 0 <= self.bell_volume <= 100:
            errors.append("Zil ses düzeyi %0–100 arasında olmalıdır.")
        if self.recess_music_track not in self.sounds:
            errors.append("Seçili teneffüs müziği ses havuzunda bulunamadı.")
        valid_event_types = {item.value for item in EventType}
        for event_type, seconds in self.grace_seconds_by_type.items():
            if event_type not in valid_event_types:
                errors.append(f"Bilinmeyen zil türü toleransı: {event_type}")
            if not 0 <= seconds <= 3600:
                errors.append(f"{event_type}: tolerans 0–3600 saniye olmalıdır.")
        for sound_id, value in self.sounds.items():
            relative = PurePosixPath(value.replace("\\", "/"))
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or (relative.parts and ":" in relative.parts[0])
            ):
                errors.append(f"{sound_id}: ses yolu veri dizininin dışında olamaz.")
        for weekday, events in self.weekly_schedule.items():
            if weekday not in range(7):
                errors.append(f"Geçersiz hafta günü: {weekday}")
            if list(events) != sorted(events, key=lambda item: (item.at, item.sequence)):
                errors.append(f"{weekday}. gün olayları zaman sırasına göre değil.")
            for event in events:
                if event.event_type not in LESSON_FLOW_TYPES:
                    errors.append(
                        f"{weekday}. gün: {event.label} — ders akışı dışındaki olaylar "
                        "ek olaylar listesinde tutulmalıdır."
                    )
        for weekday, events in self.extra_events.items():
            if weekday not in range(7):
                errors.append(f"Geçersiz ek olay günü: {weekday}")
            if list(events) != sorted(events, key=lambda item: (item.at, item.sequence)):
                errors.append(f"{weekday}. gün ek olayları zaman sırasına göre değil.")
        for weekday, schedule in self.day_schedules.items():
            if weekday not in range(7):
                errors.append(f"Geçersiz ders günü: {weekday}")
            errors.extend(schedule.validate(weekday))
        if self.academic_calendar:
            errors.extend(self.academic_calendar.validate())
        for rule in self.date_rules:
            if rule.end < rule.start:
                errors.append(f"{rule.name}: bitiş tarihi başlangıçtan önce.")
            if rule.kind is ExceptionKind.MAKEUP and rule.target_weekday not in range(7):
                errors.append(f"{rule.name}: telafi günü için hedef hafta günü eksik.")
            if rule.exam_plan is not None:
                if rule.kind is not ExceptionKind.EXAM:
                    errors.append(f"{rule.name}: sınav planı yalnız sınav kuralında bulunabilir.")
                errors.extend(rule.exam_plan.validate(f"{rule.name}: "))
        return errors

    def all_sound_ids(self) -> set[str]:
        identifiers = {
            event.sound_id
            for events in self.weekly_schedule.values()
            for event in events
        }
        identifiers.update(
            event.sound_id
            for events in self.extra_events.values()
            for event in events
        )
        identifiers.update(
            event.sound_id for rule in self.date_rules for event in rule.events
        )
        return identifiers

    def combined_weekly(self, weekday: int) -> tuple[EventSpec, ...]:
        """Ders akışı iskeleti ile elle eklenen olayların birleşik görünümü."""
        return sort_specs(
            (*self.weekly_schedule.get(weekday, ()), *self.extra_events.get(weekday, ()))
        )

    def device_for(self, event_type: EventType) -> str:
        if event_type in (EventType.ANNOUNCEMENT, EventType.CEREMONY):
            return self.announcement_device or self.selected_device
        return self.selected_device

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "school_name": self.school_name,
            "timezone": self.timezone,
            "preparation_enabled": self.preparation_enabled,
            "selected_device": self.selected_device,
            "announcement_device": self.announcement_device,
            "sounds": dict(sorted(self.sounds.items())),
            "weekly_schedule": {
                str(day): [event.to_dict() for event in events]
                for day, events in sorted(self.weekly_schedule.items())
            },
            "extra_events": {
                str(day): [event.to_dict() for event in events]
                for day, events in sorted(self.extra_events.items())
                if events
            },
            "day_schedules": {
                str(day): schedule.to_dict()
                for day, schedule in sorted(self.day_schedules.items())
            },
            "academic_calendar": self.academic_calendar.to_dict() if self.academic_calendar else None,
            "date_rules": [rule.to_dict() for rule in self.date_rules],
            "grace_seconds": self.grace_seconds,
            "grace_seconds_by_type": dict(sorted(self.grace_seconds_by_type.items())),
            "recess_music_enabled": self.recess_music_enabled,
            "recess_music_volume": self.recess_music_volume,
            "recess_music_track": self.recess_music_track,
            "bell_volume": self.bell_volume,
            "time_check_enabled": self.time_check_enabled,
            "update_check_enabled": self.update_check_enabled,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "SchoolConfig":
        weekly_raw = raw.get("weekly_schedule", {})
        assert isinstance(weekly_raw, dict)
        return cls(
            schema_version=int(raw["schema_version"]),
            school_name=str(raw["school_name"]),
            timezone=str(raw.get("timezone", "Europe/Istanbul")),
            preparation_enabled=bool(raw.get("preparation_enabled", False)),
            selected_device=str(raw.get("selected_device", "varsayilan")),
            announcement_device=(
                str(raw["announcement_device"])
                if raw.get("announcement_device")
                else None
            ),
            sounds={str(k): str(v) for k, v in dict(raw.get("sounds", {})).items()},
            weekly_schedule={
                int(day): tuple(EventSpec.from_dict(item) for item in events)
                for day, events in weekly_raw.items()
            },
            extra_events={
                int(day): tuple(EventSpec.from_dict(item) for item in events)
                for day, events in dict(raw.get("extra_events", {})).items()
            },
            day_schedules={
                int(day): DaySchedule.from_dict(item)
                for day, item in dict(raw.get("day_schedules", {})).items()
            },
            academic_calendar=(
                AcademicCalendar.from_dict(raw["academic_calendar"])  # type: ignore[arg-type]
                if raw.get("academic_calendar")
                else None
            ),
            date_rules=[DateRule.from_dict(item) for item in raw.get("date_rules", [])],  # type: ignore[arg-type]
            grace_seconds=int(raw.get("grace_seconds", 90)),
            grace_seconds_by_type={
                str(key): int(value)
                for key, value in dict(raw.get("grace_seconds_by_type", {})).items()
            },
            recess_music_enabled=bool(raw.get("recess_music_enabled", False)),
            recess_music_volume=int(raw.get("recess_music_volume", 20)),
            recess_music_track=str(raw.get("recess_music_track", "muzik_bach_prelud")),
            bell_volume=int(raw.get("bell_volume", 100)),
            time_check_enabled=bool(raw.get("time_check_enabled", False)),
            update_check_enabled=bool(raw.get("update_check_enabled", True)),
        )


def sort_specs(items: Iterable[EventSpec]) -> tuple[EventSpec, ...]:
    return tuple(sorted(items, key=lambda item: (item.at, item.sequence)))
