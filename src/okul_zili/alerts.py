from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import threading
from typing import Iterable, Protocol


class _Check(Protocol):
    level: str
    title: str
    detail: str


STATUS_CRITICAL = ("●  Müdahale gerekli", "kritik")
STATUS_WARNING = ("●  Uyarı var", "uyarı")
STATUS_READY = ("●  Sistem hazır", "iyi")
READY_TEXT = "Tüm kontroller uygun. Sistem zil çalmaya hazır."


@dataclass(slots=True)
class _Entry:
    message: str
    stamped_at: datetime
    count: int = 1

    def render(self) -> str:
        stamp = self.stamped_at.strftime("%d.%m %H:%M")
        if self.count > 1:
            # Sayaç iletiden ÖNCE durur: " — " ayracından sonrası her zaman
            # iletinin kendisidir.
            return f"{stamp} ({self.count} kez) — {self.message}"
        return f"{stamp} — {self.message}"


class AlertLedger:
    """Genel durum panelinde gösterilen kritik ve uyarı kayıtlarının defteri (D6).

    Zamanlayıcının "uyarı" seviyesi (kaçırılan, bekletilen, sessize alınan,
    duraklatılmış zil; uyku/saat algısı; durum dosyası eşitlemesi) eskiden
    yalnız günlüğe gidiyordu; panel "Sistem hazır" derken zil kaçmış olabiliyordu.
    Defter iki seviyeyi de tutar ve panel durumunu (kritik / uyarı / hazır) tek
    yerden hesaplar. Tk'den bağımsızdır; unittest ile doğrudan sınanır.

    Aynı ileti defterde TEK satırdır (U14): yinelenen ileti yeni satır açmaz,
    mevcut satırın sayacını ve saatini günceller ("07.09 09:05 (3 kez) — …").
    Böylece dönüşümlü yinelenen iki uyarı, sınırlı defterden gerçek bir
    "kaçırılan zil" kaydını itemez. Tüm işlemler kilit altındadır; ``lines``,
    ``warnings`` ve ``criticals`` anlık görüntü döndürür, başka iş parçacığı
    kayıt eklerken güvenle dolaşılabilir.
    """

    def __init__(self, critical_limit: int = 5, warning_limit: int = 8) -> None:
        self._lock = threading.Lock()
        self._critical_limit = max(1, int(critical_limit))
        self._warning_limit = max(1, int(warning_limit))
        self._criticals: list[_Entry] = []
        self._warnings: list[_Entry] = []

    @staticmethod
    def _message_of(entry: str) -> str:
        return entry.split(" — ", 1)[-1]

    @property
    def criticals(self) -> tuple[str, ...]:
        """Kritik kayıtların anlık görüntüsü (eskiden yeniye)."""
        with self._lock:
            return tuple(entry.render() for entry in self._criticals)

    @property
    def warnings(self) -> tuple[str, ...]:
        """Uyarı kayıtlarının anlık görüntüsü (eskiden yeniye)."""
        with self._lock:
            return tuple(entry.render() for entry in self._warnings)

    def add(self, level: str, message: str, now: datetime | None = None) -> bool:
        """Kaydı deftere işler; ardışık aynı ileti yinelenmişse False döner.

        Dönüş değeri "kullanıcıya yeniden bildirilmeli mi" sorusunun yanıtıdır:
        ileti defterin son kaydıyla aynıysa False, aksi hâlde True. İleti
        defterde daha önce (araya başka kayıt girmiş olarak) varsa yeni satır
        açılmaz; eski satır sayacı artırılıp en yeni kayıt olarak öne alınır.
        """
        if level == "kritik":
            target, limit = self._criticals, self._critical_limit
        elif level == "uyarı":
            target, limit = self._warnings, self._warning_limit
        else:
            return False
        stamped_at = now or datetime.now()
        with self._lock:
            for index, entry in enumerate(target):
                if entry.message == message:
                    consecutive = index == len(target) - 1
                    entry.count += 1
                    entry.stamped_at = stamped_at
                    if not consecutive:
                        target.append(target.pop(index))
                    return not consecutive
            target.append(_Entry(message, stamped_at))
            del target[: max(0, len(target) - limit)]
            return True

    def clear(self) -> int:
        with self._lock:
            count = len(self._criticals) + len(self._warnings)
            self._criticals.clear()
            self._warnings.clear()
            return count

    @property
    def has_critical(self) -> bool:
        with self._lock:
            return bool(self._criticals)

    @property
    def has_warning(self) -> bool:
        with self._lock:
            return bool(self._warnings)

    def status(self, checks: Iterable[_Check]) -> tuple[str, str]:
        """Panel başlığı ve seviyesi: ön kontrol sonuçlarıyla defter birlikte değerlendirilir."""
        levels = {item.level for item in checks}
        with self._lock:
            has_critical = bool(self._criticals)
            has_warning = bool(self._warnings)
        if has_critical or "kritik" in levels:
            return STATUS_CRITICAL
        if has_warning or "uyarı" in levels:
            return STATUS_WARNING
        return STATUS_READY

    def lines(self, checks: Iterable[_Check]) -> list[str]:
        with self._lock:
            criticals = [entry.render() for entry in self._criticals]
            warnings = [entry.render() for entry in self._warnings]
        rendered: list[str] = []
        for entry in reversed(criticals):
            rendered.append(f"KRİTİK · {entry}")
        for entry in reversed(warnings):
            rendered.append(f"UYARI · {entry}")
        for item in checks:
            rendered.append(f"{item.title}: {item.detail}")
        return rendered or [READY_TEXT]
