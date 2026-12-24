"""Ayrı denetim izi (Faz 11.6 / K9).

Panelle ilgili her şey — giriş, çıkış, eylem, ret, ayar değişikliği, onay —
olay günlüğünden AYRI bir dosyada (``denetim-izi.jsonl``) da tutulur. Olay
günlüğü zil sonuçlarıyla hızla döner; denetim izi yalnız "kim, nereden, ne
yaptı, ne oldu" sorusunu yanıtlar ve daha uzun süre geriye bakılabilir.

İlkeler:

* Kayıt alanları sabit bir izin listesindendir (:data:`FIELDS`). Listede
  olmayan alan yazılmaz; parola ya da anons metni gibi serbest içerik bu
  dosyaya hiçbir yoldan giremez.
* Değerler uzunlukla kırpılır, denetim karakterleri atılır; her kayıt tek
  satırdır (satır enjeksiyonu yok).
* Dosya boyutu sınırlıdır ve döndürülür. Disk dolu ya da dizin yazılamaz ise
  istisna fırlatılmaz: çağıran bir kez uyarılır, zil ve panel sürer.
* İKİ AYRI DOSYA vardır ve ayrı ayrı döndürülür. Ana dosyaya
  (``denetim-izi.jsonl``) yalnız kimliği doğrulanmış ya da yerel yöneticinin
  yaptığı işler düşer: başarılı giriş, çıkış, eylem, ayar değişikliği, risk
  onayı. Parola BİLMEDEN üretilebilen her şey (bağlantı ve istek retleri,
  hatalı ya da denenmeden reddedilen girişler) ret dosyasına
  (``denetim-izi.jsonl.ret``) gider. Böylece ağdaki kimliksiz bir cihazın ret
  seli "kim ne yaptı" kaydını dosyadan düşüremez.
* Aynı kayıt (zaman dışındaki bütün alanları aynı) bir saatte en çok
  ``REPEAT_LIMIT`` kez yazılır; fazlası sayılır ve saat dolunca tek bir özet
  satırı (``tekrar=<adet>``) olarak eklenir. Parolayı bilen biri de aynı isteği
  yineleyerek eski kayıtları hızla dışarı itemez.
* Dışa aktarımda adresler maskelenir (``192.168.1.37`` → ``192.168.1.x``).
* Dosya paylaşım yedeğine girmez, geri yüklemeyle ezilemez (bkz. ``backup.py``).

Modül Tk'sizdir ve ağ modülü içe aktarmaz.
"""

from __future__ import annotations

import csv
from datetime import datetime
import io
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Iterable, Mapping
import unicodedata

FILE_NAME = "denetim-izi.jsonl"
# Ret dosyasının adı ana dosya adıyla BAŞLAR: yedekleme koruması (``backup.py``)
# ada ön ekle baktığından bu dosyayı ve kuşaklarını da kapsar.
RET_FILE_NAME = FILE_NAME + ".ret"

# 1 MB × 3 kuşak: etkin dosya + iki eski kuşak (``.1`` en yeni, ``.2`` en eski).
DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_GENERATIONS = 3
# Ret dosyası: 500 KB × 2 kuşak (kimliği doğrulanmamış gürültü; kendi içinde döner).
RET_MAX_BYTES = 500_000
RET_GENERATIONS = 2
# Aynı kayıt bir saat içinde en çok bu kadar kez yazılır; fazlası özetlenir.
REPEAT_LIMIT = 12
REPEAT_WINDOW_SECONDS = 3600.0
_REPEAT_TRACKED = 512
REPEAT_DETAIL_KEY = "tekrar"
# Döndürme başarısız olursa etkin dosyanın çıkabileceği en büyük boyut katı.
_ROTATION_SLACK = 4

# Alan izin listesi ve her alanın en çok karakter sayısı. Sıra, dosyadaki ve
# dışa aktarımdaki sütun sırasıdır.
FIELD_LIMITS: dict[str, int] = {
    "zaman": 40,
    "olay": 48,
    "aktor": 64,
    "rol": 32,
    "kaynak": 64,
    "eylem": 48,
    "ses": 64,
    "sonuc": 48,
    "ayrinti": 120,
}
FIELDS: tuple[str, ...] = tuple(FIELD_LIMITS)

# İzin listesi zaten bunları dışarıda bırakır; yine de adında bu parçalardan
# biri geçen anahtar (ileride listeye yanlışlıkla eklense bile) yazılmaz.
_SECRET_KEY_PARTS: tuple[str, ...] = (
    "parola",
    "sifre",
    "şifre",
    "password",
    "metin",
    "metn",  # "anons_metni"
    "belirtec",
    "token",
    "cerez",
    "cookie",
    "csrf",
    "oturum_kimligi",
)

# Olay günlüğü kaydındaki şu ek alanlar "ayrıntı kodu"na katlanır (yalnız
# kısa kod, sayı ve açık/kapalı değerleri; serbest metin değil).
DETAIL_KEYS: tuple[str, ...] = (
    "neden",
    "tur",
    "durum",
    "etkin",
    "kapi",
    "kapsam",
    "etkin_kapsam",
    "liste_sayisi",
    "adres",
    "surum",
    "kapatilan_oturum",
    "dinleyici",
    "adet",
    "kova",
    "hata",
)

# Parola bilmeden (kimlik doğrulanmadan) üretilebilen olaylar: ret dosyasına gider.
UNAUTHENTICATED_EVENTS: frozenset[str] = frozenset(
    {
        "panel_baglanti_reddi",
        "panel_istek_reddi",
        "panel_gunluk_bastirildi",
        "panel_isleyici_hatasi",
    }
)

# Uyarlayıcının denetim izine düşürdüğü olaylar: hizmet katmanının eylem kaydı
# ve panelin kendi olayları.
AUDIT_EVENT_NAMES: frozenset[str] = frozenset({"eylem", "eylem_hatasi"})
AUDIT_EVENT_PREFIXES: tuple[str, ...] = ("panel_",)

LOCAL_ORIGIN = "yerel"
LOOPBACK_LABEL = "bu bilgisayar"

EXPORT_HEADERS: dict[str, str] = {
    "zaman": "Zaman",
    "olay": "Olay",
    "aktor": "Kim",
    "rol": "Rol",
    "kaynak": "Nereden",
    "eylem": "Eylem",
    "ses": "Ses",
    "sonuc": "Sonuç",
    "ayrinti": "Ayrıntı",
}

_IPV4_PATTERN = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")
_IPV6_PATTERN = re.compile(r"(?<![0-9A-Za-z:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Za-z:])")
_CODE_PATTERN = re.compile(r"[^0-9A-Za-z_.:\-]")
_DETAIL_PATTERN = re.compile(r"[^0-9A-Za-z_.:\-=,]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


class AuditExportError(RuntimeError):
    """Denetim izi dışa aktarılamadı (hedef yazılamıyor)."""


def _is_secret_key(key: object) -> bool:
    name = str(key).casefold()
    return any(part in name for part in _SECRET_KEY_PARTS)


def clean_value(value: object, limit: int) -> str:
    """Değeri tek satırlık, sınırlı uzunlukta güvenli metne çevirir.

    Denetim, biçim ve satır/paragraf ayırıcı karakterleri (``\\n``, ``\\r``,
    ``\\x00``, U+2028, yön değiştiren işaretler…) atılır; ``None`` boş metindir.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "evet" if value else "hayir"
    elif isinstance(value, (int, float, str)):
        text = str(value)
    else:
        # Sözlük, liste, nesne: serbest içerik taşıyabilir; yazılmaz.
        return ""
    # Kırpma temizlikten önce de uygulanır: çok uzun girdi taranmaz.
    text = text[: max(0, limit) * 4]
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if category[0] == "C" or category in ("Zl", "Zp"):
            continue
        kept.append(" " if category == "Zs" else ch)
    return "".join(kept).strip()[: max(0, limit)]


def sanitize_fields(fields: Mapping[str, Any]) -> dict[str, str]:
    """Yalnız izin listesindeki alanları, temizlenmiş ve kırpılmış olarak döndürür."""
    result: dict[str, str] = {}
    for name in FIELDS:
        if name not in fields or _is_secret_key(name):
            continue
        text = clean_value(fields[name], FIELD_LIMITS[name])
        if text:
            result[name] = text
    return result


def _is_loopback(first_octet: int) -> bool:
    return first_octet == 127


def mask_address(value: object) -> str:
    """Metindeki adresleri maskeler: ``192.168.1.37`` → ``192.168.1.x``.

    Geri döngü adresi (``127.x.x.x``, ``::1``, ``localhost``) “bu bilgisayar”
    olur; IPv6 adresi tümüyle gizlenir. Adres içermeyen metin değişmez.
    """
    text = "" if value is None else str(value)
    if text.strip().casefold() in ("localhost", "::1", "[::1]"):
        return LOOPBACK_LABEL

    def replace_v4(match: "re.Match[str]") -> str:
        try:
            first = int(match.group(1))
        except ValueError:
            first = -1
        if _is_loopback(first):
            return LOOPBACK_LABEL
        return f"{match.group(1)}.{match.group(2)}.{match.group(3)}.x"

    text = _IPV4_PATTERN.sub(replace_v4, text)
    # Kapı numarası (``192.168.1.x:51234``) da istemciyi ayırt edebilir.
    text = re.sub(r"(\.x|" + re.escape(LOOPBACK_LABEL) + r"):\d{1,5}\b", r"\1", text)

    def replace_v6(match: "re.Match[str]") -> str:
        candidate = match.group(0)
        # ``10:15:00`` gibi saatler adres değildir: en az bir çift iki nokta
        # ya da onaltılık harf içeren dizgeler IPv6 sayılır.
        if candidate == "::1":
            return LOOPBACK_LABEL
        if "::" in candidate or candidate.count(":") >= 4:
            return "IPv6 adresi"
        return candidate

    return _IPV6_PATTERN.sub(replace_v6, text)


def neutralize_cell(value: object) -> str:
    """Hesap tablosu formül enjeksiyonuna karşı hücreyi etkisizleştirir.

    ``=``, ``+``, ``-``, ``@`` (ve sekme/satır başı) ile başlayan hücrenin
    başına tek tırnak konur; Excel ve LibreOffice bunu düz metin sayar.
    """
    text = "" if value is None else str(value)
    if text.lstrip(" ").startswith(_FORMULA_PREFIXES) or text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def format_time(value: object) -> str:
    """ISO zamanı ``gg.aa.yyyy ss:dd:ss`` biçiminde gösterir; çözülemezse olduğu gibi bırakır."""
    text = "" if value is None else str(value)
    try:
        return datetime.fromisoformat(text).strftime("%d.%m.%Y %H:%M:%S")
    except ValueError:
        return text


def _detail_code(payload: Mapping[str, Any]) -> str:
    """Olay günlüğü kaydının ek alanlarından kısa bir ayrıntı kodu üretir.

    Açık ``ayrinti`` verilmişse İLK parça odur (sınırda kırpılsa da korunur);
    ardından ``DETAIL_KEYS`` parçaları gelir: ``adres_yok,neden=soket,dinleyici=ag``.
    ``neden`` açık kodla aynıysa ikinci kez yazılmaz.
    """
    explicit = payload.get("ayrinti")
    parts: list[str] = []
    code = ""
    if isinstance(explicit, (str, int)) and not isinstance(explicit, bool):
        code = _DETAIL_PATTERN.sub("", str(explicit))
        if code:
            parts.append(code)
    for key in DETAIL_KEYS:
        if key not in payload or _is_secret_key(key):
            continue
        value = payload[key]
        if isinstance(value, bool):
            token = "evet" if value else "hayir"
        elif isinstance(value, int):
            token = str(value)
        elif isinstance(value, str):
            token = _CODE_PATTERN.sub("", value)[:40]
        else:
            continue
        if key == "neden" and token == code:
            continue
        if token:
            parts.append(f"{key}={token}")
    return ",".join(parts)[: FIELD_LIMITS["ayrinti"]]


def is_unauthenticated_entry(entry: Mapping[str, Any]) -> bool:
    """Bu kayıt parola bilmeden üretilebilir mi (ret dosyasına mı gider)?

    Bağlantı/istek retleri ve işleyici hataları ile ``tamam`` DIŞINDAKİ her
    giriş sonucu (hatalı parola, bekleme, kilit, meşgul) kimliksizdir. Başarılı
    giriş, çıkış, eylem, ayar ve onay kayıtları ana dosyaya yazılır.
    """
    name = str(entry.get("olay", ""))
    if name in UNAUTHENTICATED_EVENTS:
        return True
    return name == "panel_giris" and str(entry.get("sonuc", "")) != "tamam"


def is_audit_event(
    name: object,
    names: Iterable[str] = AUDIT_EVENT_NAMES,
    prefixes: Iterable[str] = AUDIT_EVENT_PREFIXES,
) -> bool:
    """Bu olay adı denetim izine düşer mi?"""
    if not isinstance(name, str) or not name:
        return False
    return name in set(names) or name.startswith(tuple(prefixes))


class _Channel:
    """Tek bir döndürülen JSONL dosyası (çağıran kilidi tutar)."""

    def __init__(self, path: Path, max_bytes: int, generations: int) -> None:
        self.path = path
        self.max_bytes = max(1024, int(max_bytes))
        self.generations = max(1, min(int(generations), 9))
        # Dosyanın son baytı satır sonu mu, bu süreçte doğrulandı mı?
        self.tail_checked = False

    def rotated(self, index: int) -> Path:
        return self.path.with_name(f"{self.path.name}.{index}")

    def files(self) -> list[Path]:
        candidates = [self.rotated(index) for index in range(self.generations - 1, 0, -1)]
        candidates.append(self.path)
        result = []
        for candidate in candidates:
            try:
                if candidate.is_file():
                    result.append(candidate)
            except OSError:
                continue
        return result

    def open(self) -> int:
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
        try:
            return os.open(self.path, flags, 0o600)
        except FileNotFoundError:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            return os.open(self.path, flags, 0o600)

    def append(self, encoded: bytes) -> None:
        descriptor = self.open()
        try:
            size = os.fstat(descriptor).st_size
            if size and size + len(encoded) > self.max_bytes:
                os.close(descriptor)
                descriptor = -1
                try:
                    self.rotate()
                except OSError:
                    # Döndürme takıldıysa (ör. dosya o an başka programda açık)
                    # kayıt yitirilmez, etkin dosyaya eklenir; ama dosya
                    # sınırsız da büyümez.
                    if size + len(encoded) > self.max_bytes * _ROTATION_SLACK:
                        raise
                descriptor = self.open()
                size = os.fstat(descriptor).st_size
                self.tail_checked = False
            if size and not self.tail_checked:
                # Önceki yazım yarıda kesilmişse (elektrik kesintisi, dolu
                # disk) yeni kayıt o kesik satıra yapışıp birlikte bozulmasın.
                os.lseek(descriptor, -1, os.SEEK_END)
                if os.read(descriptor, 1) != b"\n":
                    encoded = b"\n" + encoded
            self.tail_checked = False
            view = memoryview(encoded)
            while view:
                written = os.write(descriptor, view)
                view = view[written:]
            self.tail_checked = True
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def rotate(self) -> None:
        if self.generations <= 1:
            # Tek kuşak: eski kayıtlar bırakılır, dosya baştan başlar.
            self.path.unlink()
            return
        for index in range(self.generations - 1, 0, -1):
            source = self.path if index == 1 else self.rotated(index - 1)
            if source.exists():
                os.replace(source, self.rotated(index))


def _time_key(entry: Mapping[str, str]) -> float:
    try:
        return datetime.fromisoformat(str(entry.get("zaman", ""))).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


class AuditTrail:
    """Veri dizinindeki denetim izi dosyaları; iş parçacığı güvenlidir.

    İki dosya tutulur ve ayrı ayrı döndürülür: ana dosya (``path``; kimliği
    doğrulanmış ve yerel yönetici kayıtları) ve ret dosyası (``ret_path``;
    parola bilmeden üretilebilen retler ve başarısız girişler). Okuma ve dışa
    aktarım ikisini zaman sırasıyla birleştirir.

    Her yazımda dosya açılıp kapatılır: döndürme Windows'ta açık tutamaca
    takılmaz ve süreç aniden kapansa da yarım tampon kalmaz. Hiçbir açık
    yöntem (dışa aktarım dışında) dosya hatası yüzünden istisna fırlatmaz.
    """

    def __init__(
        self,
        data_dir: Path | str,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        generations: int = DEFAULT_GENERATIONS,
        on_warning: Callable[[str], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        ret_max_bytes: int | None = None,
        ret_generations: int = RET_GENERATIONS,
        repeat_limit: int = REPEAT_LIMIT,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._main = _Channel(Path(data_dir) / FILE_NAME, max_bytes, generations)
        self._ret = _Channel(
            Path(data_dir) / RET_FILE_NAME,
            RET_MAX_BYTES if ret_max_bytes is None else ret_max_bytes,
            ret_generations,
        )
        self.path = self._main.path
        self.ret_path = self._ret.path
        self.max_bytes = self._main.max_bytes
        self.generations = self._main.generations
        self._on_warning = on_warning
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._lock = threading.RLock()
        self._warned = False
        self._last_error: str | None = None
        self._last_remote: dict[str, str] | None = None
        self._last_remote_loaded = False
        # Yineleme sınırı: anahtar -> [pencere başı, yazılan, bastırılan, son kayıt].
        self._repeat_limit = max(1, int(repeat_limit))
        self._monotonic = monotonic
        self._repeats: dict[tuple[str, ...], list[Any]] = {}

    # --- yazım -------------------------------------------------------------

    @property
    def last_error(self) -> str | None:
        """Son yazım hatasının kısa açıklaması; son yazım başarılıysa ``None``."""
        with self._lock:
            return self._last_error

    def files(self) -> list[Path]:
        """Var olan denetim dosyaları: önce ret dosyaları, sonra ana dosyalar (her biri eskiden yeniye)."""
        return self._ret.files() + self._main.files()

    def record(self, event: str, **fields: Any) -> bool:
        """Bir kayıt yazar; yazıldıysa ``True`` döner, hiçbir koşulda istisna fırlatmaz.

        Aynı kayıt (zaman dışındaki bütün alanları aynı) son bir saatte
        ``REPEAT_LIMIT`` kez yazıldıysa bu çağrı dosyaya yazmaz, yalnız sayar ve
        ``False`` döner; sayı, saat dolunca tek özet satırı olarak eklenir.

        Yalnız :data:`FIELDS` içindeki alanlar yazılır (``aktor``, ``rol``,
        ``kaynak``, ``eylem``, ``ses``, ``sonuc``, ``ayrinti``; ``zaman``
        verilmezse şimdiki zamandır). Başka her anahtar sessizce atılır.
        """
        try:
            data = dict(fields)
            data["olay"] = event
            entry = sanitize_fields(data)
            if "olay" not in entry:
                return False
            stamp = entry.get("zaman", "")
            try:
                datetime.fromisoformat(stamp)
            except ValueError:
                stamp = ""
            if not stamp:
                stamp = self._clock().isoformat(timespec="seconds")
            ordered = {"zaman": clean_value(stamp, FIELD_LIMITS["zaman"])}
            ordered.update((name, entry[name]) for name in FIELDS if name in entry and name != "zaman")
            key = tuple(ordered.get(name, "") for name in FIELDS if name != "zaman")
        except Exception:
            return False
        with self._lock:
            if _is_remote_action(ordered):
                # Bastırılan yineleme de "son uzak eylem"dir (ana pencere bunu gösterir).
                self._last_remote = dict(ordered)
                self._last_remote_loaded = True
            # Yazım başarısız olursa sayaçlar geri alınır: yazılamayan kayıt
            # "yazıldı" sayılmaz, bekleyen yineleme özeti kaybolmaz.
            before = {name: list(state) for name, state in self._repeats.items()}
            written = False
            try:
                for name, item in self._repeat_gate_locked(key, ordered):
                    self._write_locked(item)
                    if name is not None:
                        before.pop(name, None)
                    written = written or item is ordered
                    self._warned = False
                    self._last_error = None
            except Exception as exc:  # OSError ya da beklenmeyen: çağırana sızmaz
                self._repeats = before
                self._fail_locked(exc)
                return False
        return written

    def _write_locked(self, ordered: Mapping[str, str]) -> None:
        line = json.dumps(dict(ordered), ensure_ascii=False, separators=(",", ":")) + "\n"
        channel = self._ret if is_unauthenticated_entry(ordered) else self._main
        channel.append(line.encode("utf-8"))

    def _summary_locked(self, state: list[Any]) -> dict[str, str] | None:
        """Bastırılan yinelemelerin tek satırlık özeti (yoksa ``None``)."""
        suppressed = int(state[2])
        if suppressed <= 0 or not isinstance(state[3], dict):
            return None
        summary = dict(state[3])
        summary["zaman"] = clean_value(
            self._clock().isoformat(timespec="seconds"), FIELD_LIMITS["zaman"]
        )
        # Özgün ayrıntı korunur, sayaç sona eklenir: farklı nedenli sellerin
        # özetleri ayırt edilebilir kalır. Sınırda yarım kalan son parça atılır.
        suffix = f"{REPEAT_DETAIL_KEY}={suppressed}"
        base = str(summary.get("ayrinti", ""))
        room = FIELD_LIMITS["ayrinti"] - len(suffix) - 1
        cut = base[: max(room, 0)]
        if len(base) > len(cut):
            cut = cut.rsplit(",", 1)[0] if "," in cut else ""
        summary["ayrinti"] = f"{cut},{suffix}" if cut else suffix
        return summary

    def _repeat_gate_locked(
        self, key: tuple[str, ...], ordered: dict[str, str]
    ) -> list[tuple[tuple[str, ...] | None, Mapping[str, str]]]:
        """Yazılacak kayıtlar: süresi dolan özetler ve (sınır aşılmadıysa) bu kayıt.

        Özetler kendi anahtarlarıyla, bu kayıt ``None`` ile döner.
        """
        now = self._monotonic()
        output: list[tuple[tuple[str, ...] | None, Mapping[str, str]]] = []
        for name in [
            name
            for name, state in self._repeats.items()
            if now - state[0] >= REPEAT_WINDOW_SECONDS or now < state[0]
        ]:
            summary = self._summary_locked(self._repeats.pop(name))
            if summary is not None:
                output.append((name, summary))
        state = self._repeats.get(key)
        if state is None:
            if len(self._repeats) >= _REPEAT_TRACKED:
                oldest = min(self._repeats, key=lambda name: self._repeats[name][0])
                summary = self._summary_locked(self._repeats.pop(oldest))
                if summary is not None:
                    output.append((oldest, summary))
            self._repeats[key] = [now, 1, 0, None]
            output.append((None, ordered))
        elif state[1] < self._repeat_limit:
            state[1] += 1
            output.append((None, ordered))
        else:
            state[2] += 1
            state[3] = dict(ordered)
        return output

    def flush_repeats(self) -> int:
        """Bekleyen yineleme özetlerini hemen yazar (kapanışta); yazılan özet sayısını döndürür."""
        count = 0
        with self._lock:
            for name in list(self._repeats):
                summary = self._summary_locked(self._repeats[name])
                if summary is None:
                    del self._repeats[name]
                    continue
                try:
                    self._write_locked(summary)
                    del self._repeats[name]
                    count += 1
                except Exception as exc:
                    self._fail_locked(exc)
                    break
        return count

    def record_log_payload(self, payload: Mapping[str, Any]) -> bool:
        """Olay günlüğü kaydını (``log_event`` sözlüğü) denetim kaydına çevirip yazar.

        ``neden``, ``durum``, ``kapi`` gibi ek alanlar tek bir ``ayrinti``
        koduna katlanır; tanınmayan alanlar atılır.
        """
        try:
            if not isinstance(payload, Mapping):
                return False
            fields = {name: payload[name] for name in FIELDS if name in payload and name != "olay"}
            detail = _detail_code(payload)
            fields.pop("ayrinti", None)
            if detail:
                fields["ayrinti"] = detail
            return self.record(str(payload.get("olay") or ""), **fields)
        except Exception:
            return False

    def _fail_locked(self, exc: BaseException) -> None:
        self._last_error = type(exc).__name__
        if self._warned:
            return
        self._warned = True
        if self._on_warning is None:
            return
        try:
            self._on_warning(
                "Denetim izi dosyasına yazılamıyor (disk dolu ya da klasör yazmaya kapalı olabilir). "
                "Zil ve panel çalışmayı sürdürür; kayıtlar olay günlüğünde tutulmaya devam eder."
            )
        except Exception:
            pass

    # --- okuma -------------------------------------------------------------

    def read_recent(self, limit: int = 200) -> list[dict[str, str]]:
        """Son ``limit`` kaydı eskiden yeniye sıralı döndürür; bozuk satırlar atlanır.

        Okunan kayıtlar da izin listesinden geçirilir: dosya elle
        değiştirilmiş olsa bile çağırana yalnız bilinen alanlar ulaşır.
        """
        limit = int(limit)
        if limit <= 0:
            return []
        with self._lock:
            main = self._read_channel(self._main, limit)
            ret = self._read_channel(self._ret, limit)
        if not ret:
            return main[-limit:]
        # İki dosya zaman sırasıyla birleştirilir (kararlı sıralama: aynı saniyede
        # ana dosyanın kaydı önce gelir, dosya içi sıra korunur).
        merged = sorted(main + ret, key=_time_key)
        return merged[-limit:]

    def _read_channel(self, channel: _Channel, limit: int) -> list[dict[str, str]]:
        collected: list[dict[str, str]] = []
        for path in reversed(channel.files()):  # en yeni dosyadan geriye
            entries = self._read_file(path)
            collected = entries[-(limit - len(collected)):] + collected if entries else collected
            if len(collected) >= limit:
                break
        return collected[-limit:]

    def _read_all(self, channel: _Channel) -> list[dict[str, str]]:
        """Kanalın bütün dosyalarındaki kayıtlar (eskiden yeniye)."""
        collected: list[dict[str, str]] = []
        for path in channel.files():
            collected.extend(self._read_file(path))
        return collected

    def _read_file(self, path: Path) -> list[dict[str, str]]:
        try:
            raw = path.read_bytes()
        except OSError:
            return []
        entries: list[dict[str, str]] = []
        for chunk in raw.split(b"\n"):
            if not chunk.strip():
                continue
            try:
                item = json.loads(chunk.decode("utf-8"))
            except (UnicodeError, ValueError, RecursionError):
                continue
            if not isinstance(item, dict):
                continue
            entry = sanitize_fields(item)
            if "olay" in entry:
                entries.append(entry)
        return entries

    def last_remote_action(self) -> dict[str, str] | None:
        """Panelden gelen son eylemin özeti: kim, nereden, ne, ne zaman, sonuç.

        ``zaman``, ``aktor``, ``rol``, ``kaynak``, ``eylem``, ``ses`` (varsa)
        ve ``sonuc`` alanlarını taşır; hiç uzak eylem yoksa ``None`` döner.
        Zil bilgisayarının kendi penceresinden yapılan eylemler (kaynak
        ``yerel``) sayılmaz; aynı bilgisayarın tarayıcısından panelle
        yapılanlar sayılır.
        """
        with self._lock:
            if not self._last_remote_loaded:
                self._last_remote_loaded = True
                self._last_remote = self._find_last_remote_locked()
            return dict(self._last_remote) if self._last_remote else None

    def _find_last_remote_locked(self) -> dict[str, str] | None:
        """Son uzak eylemi YALNIZ ana dosyada, en yeni dosyadan geriye arar.

        Uzak eylem kimliği doğrulanmış bir kayıttır, her zaman ana dosyaya
        yazılır; ret dosyası okunmaz. Böylece ret seli (çok sayıda reddedilen
        bağlantı) son uzak eylemi arama penceresinin dışına itemez.
        """
        for path in reversed(self._main.files()):
            for entry in reversed(self._read_file(path)):
                if _is_remote_action(entry):
                    return entry
        return None

    # --- dışa aktarım --------------------------------------------------------

    def export(
        self,
        destination: Path | str,
        *,
        fmt: str | None = None,
        limit: int | None = None,
        translate: Callable[[Mapping[str, str]], Mapping[str, str]] | None = None,
    ) -> int:
        """Kayıtları adresleri maskeleyerek dosyaya yazar; yazılan kayıt sayısını döndürür.

        ``limit`` verilmezse (varsayılan) iki dosyadaki BÜTÜN kayıtlar aktarılır:
        dosyaların boyutu zaten sınırlıdır ve ret dosyasındaki kayıtlar ana
        dosyanın kimlikli kayıtlarını dışa aktarımdan düşüremez. ``limit``
        verilirse birleştirilmiş sıranın son ``limit`` kaydı yazılır.

        ``translate`` verilirse her (maskelenmiş) satır yazılmadan önce ondan
        geçer: uygulama iç kodları (``zil_cal``, ``kapi_saat_disi``…) Türkçe
        karşılıklarına çevirir. Çevirici hata verirse satır kodlarıyla yazılır;
        çevrilen değerler de yeniden maskelenir.

        ``fmt`` ``"csv"`` ya da ``"txt"`` olur; verilmezse hedefin uzantısına
        bakılır (``.csv`` dışındaki her şey düz metindir). CSV noktalı
        virgülle ayrılır ve Excel'in Türkçe karakterleri doğru açması için
        UTF-8 imiyle (BOM) başlar. Hedef yazılamazsa :class:`AuditExportError`.
        """
        target = Path(destination)
        kind = (fmt or target.suffix.lstrip(".") or "txt").casefold()
        if kind not in ("csv", "txt"):
            raise AuditExportError("Dışa aktarım biçimi yalnız CSV ya da düz metin olabilir.")
        if limit is None:
            with self._lock:
                main = self._read_all(self._main)
                ret = self._read_all(self._ret)
            source = sorted(main + ret, key=_time_key) if ret else main
        else:
            source = self.read_recent(limit)
        entries = [masked_entry(entry) for entry in source]
        if translate is not None:
            entries = [_translated(entry, translate) for entry in entries]
        text = _as_csv(entries) if kind == "csv" else _as_text(entries)
        temporary = target.with_name(target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(text.encode("utf-8-sig"))
            os.replace(temporary, target)
        except OSError as exc:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise AuditExportError(f"Denetim izi dışa aktarılamadı: {exc}") from exc
        return len(entries)


def _is_remote_action(entry: Mapping[str, str]) -> bool:
    origin = entry.get("kaynak", "")
    return entry.get("olay") == "eylem" and bool(origin) and origin != LOCAL_ORIGIN


def masked_entry(entry: Mapping[str, str]) -> dict[str, str]:
    """Dışa aktarım satırı: zaman okunur biçimde, diğer tüm alanlarda adresler maskeli."""
    result: dict[str, str] = {}
    for name in FIELDS:
        value = entry.get(name, "")
        result[name] = format_time(value) if name == "zaman" else mask_address(value)
    return result


def _translated(
    entry: Mapping[str, str], translate: Callable[[Mapping[str, str]], Mapping[str, str]]
) -> dict[str, str]:
    """Satırı çeviriciden geçirir; yalnız bilinen alanlar alınır ve yeniden maskelenir."""
    try:
        shown = translate(dict(entry))
        if not isinstance(shown, Mapping):
            return dict(entry)
        result = dict(entry)
        for name in FIELDS:
            if name in shown and name != "zaman":
                result[name] = mask_address(clean_value(shown[name], 240))
        return result
    except Exception:
        return dict(entry)


def _as_csv(entries: Iterable[Mapping[str, str]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow([EXPORT_HEADERS[name] for name in FIELDS])
    for entry in entries:
        writer.writerow([neutralize_cell(entry.get(name, "")) for name in FIELDS])
    return buffer.getvalue()


def _as_text(entries: Iterable[Mapping[str, str]]) -> str:
    lines = ["Okul Zili — denetim izi (adresler maskelenmiştir)", ""]
    for entry in entries:
        who = entry.get("aktor", "")
        extras = ", ".join(item for item in (entry.get("rol", ""), entry.get("kaynak", "")) if item)
        if extras:
            who = f"{who} ({extras})" if who else extras
        parts = [entry.get("zaman", ""), entry.get("olay", "")]
        if who:
            parts.append(who)
        action = " ".join(item for item in (entry.get("eylem", ""), entry.get("ses", "")) if item)
        if action:
            parts.append(action)
        if entry.get("sonuc"):
            parts.append("sonuç: " + entry["sonuc"])
        if entry.get("ayrinti"):
            parts.append("ayrıntı: " + entry["ayrinti"])
        lines.append("  ·  ".join(parts))
    return "\r\n".join(lines) + "\r\n"


class AuditLogHandler(logging.Handler):
    """Olay günlüğüne yazılan ``eylem`` / ``panel_*`` kayıtlarını denetim izine de düşürür.

    Hizmet katmanı ve panel kayıtlarını zaten ``log_event`` ile (JSON iletisi)
    yazar; bu işleyici aynı kaydı okur, izin listesinden geçirir ve denetim
    dosyasına ekler. Böylece denetim izinin tek kaynağı olay günlüğü
    çağrılarıdır. İşleyici hiçbir koşulda istisna fırlatmaz.
    """

    def __init__(
        self,
        trail: AuditTrail,
        *,
        names: Iterable[str] = AUDIT_EVENT_NAMES,
        prefixes: Iterable[str] = AUDIT_EVENT_PREFIXES,
    ) -> None:
        super().__init__(level=logging.INFO)
        self.trail = trail
        self._names = frozenset(names)
        self._prefixes = tuple(prefixes)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload = json.loads(record.getMessage())
            if not isinstance(payload, dict):
                return
            if not is_audit_event(payload.get("olay"), self._names, self._prefixes):
                return
            self.trail.record_log_payload(payload)
        except Exception:
            # Denetim izi yazılamasa da olay günlüğü, zil ve panel sürer.
            return


def attach_audit_trail(logger: logging.Logger, trail: AuditTrail) -> AuditLogHandler:
    """Denetim izini günlükçüye bağlar (tek satırlık bağlama); yinelenen çağrı çift kayıt üretmez.

    ``configure_logging`` çağrısından SONRA çağrılmalıdır: o işlev tanımadığı
    işleyicileri günlükçüden çıkarır.
    """
    for existing in list(logger.handlers):
        if isinstance(existing, AuditLogHandler):
            if existing.trail is trail:
                return existing
            logger.removeHandler(existing)
            existing.close()
    handler = AuditLogHandler(trail)
    logger.addHandler(handler)
    return handler
