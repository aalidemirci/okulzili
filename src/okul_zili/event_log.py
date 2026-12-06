from __future__ import annotations

from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterable

from .audit_trail import mask_address


def configure_logging(
    log_path: Path,
    max_bytes: int = 2_000_000,
    backup_count: int = 5,
) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("okul_zili")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    resolved = log_path.resolve()
    for existing in list(logger.handlers):
        if (
            isinstance(existing, RotatingFileHandler)
            and Path(existing.baseFilename).resolve() == resolved
            and existing.maxBytes == max_bytes
            and existing.backupCount == backup_count
        ):
            return logger
        logger.removeHandler(existing)
        existing.close()
    handler = RotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    return logger


def log_event(logger: logging.Logger, event: str, level: str = "bilgi", **details: Any) -> None:
    payload = {
        **details,
        "zaman": datetime.now().astimezone().isoformat(timespec="seconds"),
        "seviye": level,
        "olay": event,
    }
    logger.info(json.dumps(payload, ensure_ascii=False, sort_keys=True))


# Dışa aktarmada dokunulmayan alan: ISO zaman damgası adres içermez ve
# IPv6 deseni saat bölümünü (``10:15:00``) yanlışlıkla yakalamasın.
_UNMASKED_FIELDS = frozenset({"zaman"})


def _mask_value(value: Any) -> Any:
    if isinstance(value, str):
        return mask_address(value)
    if isinstance(value, dict):
        return {key: _mask_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_value(item) for item in value]
    return value


def export_masked_log(source: Path, destination: Path) -> int:
    """Olay günlüğünü adresleri maskeleyerek ``destination``'a yazar; satır sayısını döndürür.

    Satırlar yalnız ``\\n``'de bölünür: ``log_event`` ``ensure_ascii=False``
    yazdığı için U+2028/U+2029/U+0085 kayıt içinde kaçışsız kalabilir ve
    ``str.splitlines`` bunlarda da bölerek JSON satırını bozardı. Çıktı
    UTF-8 ve LF satır sonludur.
    """
    text = source.read_text(encoding="utf-8", errors="replace")
    raw = text.split("\n")
    if raw and raw[-1] == "":
        raw.pop()
    lines = masked_log_lines(item[:-1] if item.endswith("\r") else item for item in raw)
    destination.write_text(
        "".join(line + "\n" for line in lines), encoding="utf-8", newline="\n"
    )
    return len(lines)


def masked_log_lines(lines: Iterable[str]) -> list[str]:
    """Olay günlüğü satırlarındaki ağ adreslerini dışa aktarım için maskeler.

    Panel olayları istemci adresini (``kaynak`` vb.) günlüğe yazar; günlük
    destek için dışarı gönderilebildiğinden adresler denetim izi dışa
    aktarımıyla aynı kuralla gizlenir (``192.168.1.37`` → ``192.168.1.x``,
    geri döngü → “bu bilgisayar”). JSON nesnesi satırında ``zaman`` dışındaki
    tüm dizge değerleri (iç içe olanlar dahil) maskelenir; JSON nesnesi
    olmayan satır bütünüyle maskelenir. Satır sonları atılır, satır sayısı
    korunur. Saf işlevdir: dosya okumaz, yazmaz.
    """
    result: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.strip():
            result.append(line)
            continue
        try:
            item = json.loads(line)
        except ValueError:
            item = None
        if not isinstance(item, dict):
            result.append(mask_address(line))
            continue
        masked = {
            key: value if key in _UNMASKED_FIELDS else _mask_value(value)
            for key, value in item.items()
        }
        result.append(json.dumps(masked, ensure_ascii=False, sort_keys=True))
    return result
