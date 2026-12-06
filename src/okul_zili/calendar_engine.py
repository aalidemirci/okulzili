from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from .domain import BellEvent, DateRule, EventSpec, ExceptionKind, SchoolConfig, sort_specs
from .holidays import holiday_name, is_teaching_day


WEEKLY_SOURCE = "haftalık şema"


@dataclass(frozen=True, slots=True)
class DayResolution:
    day: date
    events: tuple[BellEvent, ...]
    source: str
    applied_rules: tuple[str, ...]
    suppressed_rules: tuple[str, ...]


class CalendarEngine:
    """Haftalık program ve tarih kurallarından tek bir günlük plan üretir.

    İki katman vardır:

    1. **Temel program** — günün iskeleti. Eşleşen tören dışı kurallardan en
       yüksek öncelikli olan kazanır (tarihe özel > sınav > telafi >
       kısaltılmış > tatil); hiçbiri yoksa akademik takvimle süzülmüş haftalık
       şema kullanılır. Kaybeden temel kurallar ``suppressed_rules``'a yazılır.
    2. **Tören katmanı** — eşleşen TÜM tören kuralları temel programın üzerine
       sırayla bindirilir; tören olayı aynı saat/sıra anahtarındaki temel olayı
       değiştirir, diğerleriyle birleşir. Böylece aynı gün iki tören çalabilir,
       tatil gününde yalnız tören çalar, kısaltılmış gün töreni kısaltılmış
       kalır ve telafi günü töreni telafi programını korur (D2).

    Planlı sınav (``exam_plan`` taşıyan sınav kuralı) tören katmanından önce
    bindirilir: planın hafta günlerinde, her sınav penceresindeki (hazırlık
    anonsundan süre bitimine) temel olaylar susar ve yerine sınav anonsları
    çalar; ``keep_lesson_bells`` kapalıysa günün temel olaylarının tümü susar.
    Aynı güne birden çok planlı sınav düşerse her biri yalnız temel olayları
    susturur; sınav anonsları birbirini silmez ve sonuç kuralların sırasından
    bağımsızdır (aynı ``event_id``'li anons bir kez çalar). Kurallar arası
    pencere çakışması kaydetmede engellenir (``domain.exam_window_conflicts``).
    Tören katmanı en üsttedir ve aynı saat/sıradaki sınav anonsunu da değiştirir.
    Planı olmayan eski tip sınav kuralı temel katmanda kalır.

    Her olay kendisini üreten kuralın adını ``source`` olarak taşır; günün
    ``source`` özeti temel kaynağı ve varsa sınav ve törenleri birlikte anar.
    """

    def __init__(self, config: SchoolConfig) -> None:
        self.config = config

    def resolve(self, day: date) -> DayResolution:
        matches = [rule for rule in self.config.date_rules if rule.matches(day)]
        ceremonies = [rule for rule in matches if rule.kind is ExceptionKind.CEREMONY]
        exams = [
            rule
            for rule in matches
            if rule.is_planned_exam and day.weekday() in rule.exam_plan.weekdays  # type: ignore[union-attr]
        ]
        base_rules = sorted(
            (
                rule
                for rule in matches
                if rule.kind is not ExceptionKind.CEREMONY and not rule.is_planned_exam
            ),
            key=lambda rule: (int(rule.priority), rule.name),
            reverse=True,
        )

        applied: list[str] = []
        if base_rules:
            winner = base_rules[0]
            base_source = winner.name
            applied.append(winner.name)
            suppressed = tuple(rule.name for rule in base_rules[1:])
            base_specs = self._base_specs(day, winner)
        else:
            base_source = WEEKLY_SOURCE
            suppressed = ()
            base_specs = self._eligible_weekly_specs(day, self.config.combined_weekly(day.weekday()))

        # Sınav kuralları YALNIZ temel olayları susturur; sınav anonsları ayrı
        # listede birikir ve birbirini süzmez. Aksi hâlde keep_lesson_bells
        # kapalı ikinci sınav, aynı günkü önceki sınavın anonslarını silerdi
        # ve sonuç kuralların sırasına (dolayısıyla adına) bağlı olurdu.
        base_events = list(self._materialize(day, base_specs, base_source))
        exam_events: dict[str, BellEvent] = {}
        for rule in exams:
            plan = rule.exam_plan
            assert plan is not None
            if plan.keep_lesson_bells:
                windows = plan.windows()
                base_events = [
                    event
                    for event in base_events
                    if not any(opening <= event.scheduled_at.time() <= closing for opening, closing in windows)
                ]
            else:
                base_events = []
            for event in self._materialize(day, rule.events, rule.name):
                # Birebir aynı anons (aynı event_id) iki kuraldan gelirse bir
                # kez çalar; ilk görülen kural kaynak olarak kalır.
                exam_events.setdefault(event.event_id, event)
            applied.append(rule.name)
        events = [*base_events, *exam_events.values()]
        # Tören katmanı en üsttedir: aynı saat/sıra anahtarındaki olayı —
        # temel zil ya da sınav anonsu fark etmeksizin — değiştirir.
        for rule in ceremonies:
            occupied = {(spec.at, spec.sequence) for spec in rule.events}
            events = [
                event
                for event in events
                if (event.scheduled_at.time(), event.sequence) not in occupied
            ]
            events.extend(self._materialize(day, rule.events, rule.name))
            applied.append(rule.name)
        events.sort(key=lambda event: (event.scheduled_at, event.sequence))

        source = base_source
        overlays = [*exams, *ceremonies]
        if overlays:
            source = f"{base_source} + {', '.join(rule.name for rule in overlays)}"
        return DayResolution(day, tuple(events), source, tuple(applied), suppressed)

    def _base_specs(self, day: date, winner: DateRule) -> tuple[EventSpec, ...]:
        if winner.kind is ExceptionKind.HOLIDAY:
            return ()
        if winner.kind is ExceptionKind.MAKEUP:
            assert winner.target_weekday is not None
            # Telafi günü bilinçli bir açılıştır; akademik takvim süzgeci uygulanmaz.
            return self.config.combined_weekly(winner.target_weekday)
        return winner.events

    def _eligible_weekly_specs(self, day: date, specs: tuple[EventSpec, ...]) -> tuple[EventSpec, ...]:
        calendar = self.config.academic_calendar
        if calendar is None:
            return specs
        if not is_teaching_day(calendar, day):
            return ()
        return tuple(
            item
            for item in specs
            if holiday_name(calendar, datetime.combine(day, item.at)) is None
        )

    @staticmethod
    def _materialize(day: date, specs: tuple[EventSpec, ...], source: str) -> tuple[BellEvent, ...]:
        return tuple(BellEvent.create(day, spec, source) for spec in sort_specs(specs))
