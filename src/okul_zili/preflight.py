from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
import shutil
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .audio import AudioBackend, validate_wave
from .calendar_engine import CalendarEngine
from .domain import EventType, SchoolConfig
from .sound_catalog import SOUND_BY_ID


@dataclass(frozen=True, slots=True)
class CheckResult:
    key: str
    level: str
    title: str
    detail: str


def panel_check(state: object) -> CheckResult:
    """Yerel panelin sistem kontrolü satırı (Faz 10).

    ``state`` panel denetleyicisinin durum kaydıdır (``level`` ve ``detail``
    alanları okunur). Ön kontrol ağ modülü içe aktarmaz; satır yalnız
    denetleyicinin bildirdiği durumu gösterir: çalışıyor / kapalı / kapı
    kullanımda / ayar dosyası okunamadı (kapalı). Tanınmayan durum ihtiyaten
    uyarı sayılır.
    """
    level = getattr(state, "level", None)
    detail = getattr(state, "detail", None)
    if level not in ("iyi", "uyarı", "kritik") or not isinstance(detail, str) or not detail:
        return CheckResult("panel", "uyarı", "Yerel panel", "Yerel panelin durumu okunamadı.")
    return CheckResult("panel", level, "Yerel panel", detail)


def firewall_check(view: object) -> CheckResult | None:
    """Panelin güvenlik duvarı satırı (Faz 11, K7); gerekmiyorsa ``None``.

    ``view`` panel denetleyicisinin ``firewall_view()`` sonucudur (``code``,
    ``level`` ve ``text`` alanları okunur); ön kontrol güvenlik duvarını kendisi
    sorgulamaz ve hiçbir şeyi değiştirmez. Satırlar:

    * panel ağa açık ama kural yok / durumu okunamıyor / başka kapı için → uyarı,
    * kural var ama panel ağa kapalı → uyarı (kaldırma önerisi),
    * panel ağa açık ve kural uygun → uygun,
    * Windows dışında panel ağa açıksa → yönergeye işaret eden bilgi satırı.

    Panel ağa açık değil ve kural da yoksa satır hiç gösterilmez.
    """
    code = getattr(view, "code", None)
    level = getattr(view, "level", None)
    text = getattr(view, "text", None)
    if code in ("gerekmez", "denetleniyor"):
        # "denetleniyor": sorgu arka planda sürüyor; sonuç gelince satır eklenir.
        return None
    if level not in ("iyi", "uyarı") or not isinstance(text, str) or not text:
        return CheckResult(
            "panel_firewall",
            "uyarı",
            "Panel güvenlik duvarı",
            "Güvenlik duvarı kuralının durumu okunamadı.",
        )
    return CheckResult("panel_firewall", level, "Panel güvenlik duvarı", text)


class PreflightService:
    def __init__(
        self,
        config: SchoolConfig,
        engine: CalendarEngine,
        backend: AudioBackend,
        base_dir: Path,
        writable_dir: Path,
    ) -> None:
        self.config = config
        self.engine = engine
        self.backend = backend
        self.base_dir = base_dir
        self.writable_dir = writable_dir

    def run(
        self,
        today: date | None = None,
        now: datetime | None = None,
    ) -> list[CheckResult]:
        current_now = now or datetime.now()
        current_day = today or current_now.date()
        results: list[CheckResult] = []
        try:
            configured_zone = ZoneInfo(self.config.timezone)
            expected_offset = datetime.now(configured_zone).utcoffset()
            local_offset = datetime.now().astimezone().utcoffset()
            zone_ok = expected_offset == local_offset
            zone_detail = (
                f"Saat dilimi {self.config.timezone}; UTC farkı {expected_offset}."
                if zone_ok
                else f"Bilgisayarın UTC farkı {local_offset}, beklenen {expected_offset}. Saat dilimini düzeltin."
            )
        except ZoneInfoNotFoundError:
            zone_ok = False
            zone_detail = f"Saat dilimi verisi bulunamadı: {self.config.timezone}."
        results.append(CheckResult("clock", "iyi" if zone_ok else "kritik", "Sistem saati", zone_detail))
        errors = self.config.validate()
        results.append(
            CheckResult(
                "config",
                "kritik" if errors else "iyi",
                "Yapılandırma",
                "; ".join(errors) if errors else "Yapılandırma geçerli.",
            )
        )
        if self.config.announcement_device:
            announcement_available = self.backend.is_device_available(
                self.config.announcement_device
            )
            results.append(
                CheckResult(
                    "announcement_device",
                    "iyi" if announcement_available else "kritik",
                    "Anons ses cihazı",
                    "Anons ses cihazı erişilebilir."
                    if announcement_available
                    else "Seçili anons ses cihazı yok veya açılamıyor.",
                )
            )
        results.append(self._academic_calendar_check(current_day))
        today_resolution = self.engine.resolve(current_day)
        decision = f"Kaynak: {today_resolution.source}; {len(today_resolution.events)} olay."
        if today_resolution.suppressed_rules:
            decision += f" Bastırılan kurallar: {', '.join(today_resolution.suppressed_rules)}."
        results.append(
            CheckResult("today_schedule", "iyi", "Bugünün etkin programı", decision)
        )
        next_event = None
        comparison_now = current_now.replace(tzinfo=None)
        for offset in range(8):
            for event in self.engine.resolve(current_day + timedelta(days=offset)).events:
                if event.scheduled_at > comparison_now:
                    if next_event is None or (event.scheduled_at, event.sequence) < (
                        next_event.scheduled_at,
                        next_event.sequence,
                    ):
                        next_event = event
        results.append(
            CheckResult(
                "next_bell",
                "iyi" if next_event else "uyarı",
                "Sonraki zil",
                (
                    f"{next_event.scheduled_at.strftime('%d.%m.%Y %H:%M')} — "
                    f"{next_event.label} ({next_event.source})."
                    if next_event
                    else "Önümüzdeki sekiz gün içinde planlanmış zil yok."
                ),
            )
        )
        available = self.backend.is_device_available(self.config.selected_device)
        results.append(
            CheckResult(
                "device",
                "iyi" if available else "kritik",
                "Ses cihazı",
                "Seçili ses cihazı erişilebilir."
                if available
                else "Seçili ses cihazı yok veya açılamıyor.",
            )
        )
        for sound_id in sorted(self.config.all_sound_ids()):
            # Personel iç kimliği (ogrenci) değil, Sesler sayfasındaki adı görür.
            definition = SOUND_BY_ID.get(sound_id)
            title = f"Ses: {definition.label if definition else sound_id}"
            path_text = self.config.sounds.get(sound_id)
            if not path_text:
                results.append(CheckResult(f"sound:{sound_id}", "kritik", title, "Dosya atanmamış."))
                continue
            valid, detail = validate_wave(self.base_dir / path_text)
            results.append(CheckResult(f"sound:{sound_id}", "iyi" if valid else "kritik", title, detail))

        tomorrow = self.engine.resolve(current_day + timedelta(days=1))
        ceremony_events = [event for event in tomorrow.events if event.event_type is EventType.CEREMONY]
        ceremony_missing = [
            event.label
            for event in ceremony_events
            if not validate_wave(self.base_dir / self.config.sounds.get(event.sound_id, ""))[0]
        ]
        results.append(
            CheckResult(
                "tomorrow_ceremony",
                "kritik" if ceremony_missing else "iyi",
                "Yarınki tören",
                f"Eksik tören dosyaları: {', '.join(ceremony_missing)}"
                if ceremony_missing
                else ("Tören dosyaları hazır." if ceremony_events else "Yarın tören planlanmamış."),
            )
        )
        writable = True
        write_error = ""
        try:
            self.writable_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=self.writable_dir,
                prefix=".okul-zili-yazma-",
                delete=True,
            ) as probe:
                probe.write(b"ok")
                probe.flush()
            free = shutil.disk_usage(self.writable_dir).free
        except OSError as exc:
            writable = False
            write_error = str(exc)
            free = 0
        results.append(
            CheckResult(
                "disk",
                "kritik" if not writable else ("iyi" if free >= 100 * 1024 * 1024 else "uyarı"),
                "Günlük klasörü ve disk alanı",
                (
                    f"Klasöre yazılamıyor: {write_error}"
                    if not writable
                    else f"Klasör yazılabilir; kullanılabilir alan: {free // (1024 * 1024)} MB."
                ),
            )
        )
        return results

    def _academic_calendar_check(self, today: date) -> CheckResult:
        """Takvim yoksa tatillerde de zil çalar; süresi geçmişse yeni ders
        yılında hiç zil çalmaz. İkisi de sessiz bir hatadır, uyarı verilir."""
        calendar = self.config.academic_calendar
        if calendar is None:
            return CheckResult(
                "academic_calendar",
                "uyarı",
                "Akademik takvim",
                "Akademik takvim tanımlı değil: resmî tatillerde ve ara tatillerde de ders zilleri çalar. "
                "Akademik takvim sayfasından MEB şablonunu yükleyin.",
            )
        span = f"{calendar.teaching_start.strftime('%d.%m.%Y')} – {calendar.teaching_end.strftime('%d.%m.%Y')}"
        if today > calendar.teaching_end:
            return CheckResult(
                "academic_calendar",
                "uyarı",
                "Akademik takvim",
                f"{calendar.label} ders yılı bitti ({span}). Yeni ders yılının takvimini girin; "
                "girilmezse yeni dönemde ders zilleri çalmaz.",
            )
        # Dinî bayramların tarihi her yıl değişir ve elle girilir; unutulursa
        # bayram günü ders zilleri çalar.
        missing = [
            name
            for name, start in (("Ramazan Bayramı", calendar.ramadan_start), ("Kurban Bayramı", calendar.sacrifice_start))
            if start is None
        ]
        if calendar.official_holidays_enabled and missing:
            return CheckResult(
                "academic_calendar",
                "uyarı",
                "Akademik takvim",
                f"{' ve '.join(missing)} tarihleri girilmemiş: bu günlerde ders zilleri çalar. "
                "Akademik takvim sayfasından ekleyin.",
            )
        if today < calendar.teaching_start:
            return CheckResult("academic_calendar", "iyi", "Akademik takvim", f"{calendar.label} ders yılı {calendar.teaching_start.strftime('%d.%m.%Y')} tarihinde başlayacak.")
        return CheckResult("academic_calendar", "iyi", "Akademik takvim", f"{calendar.label} ders yılı: {span}.")
