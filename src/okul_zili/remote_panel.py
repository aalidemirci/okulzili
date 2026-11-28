"""Yalnız bu bilgisayarda çalışan yerel panel sunucusu (Faz 10.3).

DÖRDÜNCÜ BİLİNÇLİ AĞ İSTİSNASI — ve tek GELEN bağlantı istisnası. Paket içinde
``http.server`` / ``socketserver`` / ``socket`` içe aktarabilen tek modül
budur; varsayılan kapalıdır ve uygulama onu yalnız panel açıkken (tembel) içe
aktarır. Faz 10'da sunucu yalnız ``127.0.0.1`` adresine bağlanır ve geri döngü
dışından gelen bağlantıyı yanıt vermeden kapatır.

Temel kararlar:

* İşleyici Tk'ye hiç dokunmaz, arayüz iş parçacığını beklemez; yalnız
  ``BellService`` yöntemlerini çağırır. Panel arızası zil motorunu etkilemez.
* İstek ham soketten süre sınırıyla okunur: istek satırı, başlıklar VE gövde
  bağlantının kabulünden sonra 3 sn içinde tamamlanmalıdır (yanıt dâhil
  toplam 10 sn; yavaş ya da sessiz istemci bağlantıyı açık tutamaz); başlık
  bloğu ve gövde 8 KB ile, eşzamanlı bağlantı 16 ile sınırlıdır (aşımda kısa
  503). Kalıcı bağlantı (keep-alive) yoktur. Okuma kısa dilimlerle yapılır;
  durdurma bayrağı bekleyen işleyicileri her platformda uyandırır.
* POST gövdesi ucuz denetimlerden SONRA okunur: yol, içerik türü, kaynak ve
  (giriş dışındaki yollarda) geçerli oturum çerezi olmayan istek gövdesi
  beklenmeden reddedilir.
* Bu modülün tek GİDEN bağlantısı öz-testin kendi sunucusuna yaptığı geri
  döngü bağlantısıdır (``_loopback_connect``); test bunu AST ile denetler.
* Sıra: istemci adresi → ``Host`` izin listesi (DNS rebinding) → yöntem →
  panel açık mı → POST'ta yol, içerik türü, ``Origin``/``Referer`` ve oturum
  çerezi → gövde sınırları ve gövde → oturuma bağlı belirteç (CSRF).
* Sayfalar betiksiz çalışan düz HTML formlarıdır (POST + 303). Dış kaynak
  yoktur; biçem ve betik paket içindeki iki sabit dosyadan sunulur.
* KVKK: parola, oturum kimliği, belirteç ve serbest metin günlüğe yazılmaz.
  Penceresiz derlemede ``sys.stderr`` yoktur; buradaki hiçbir yol ona yazmaz.
"""

from __future__ import annotations

from datetime import datetime
import errno
import hashlib
import html
import http.server
import json
import logging
from pathlib import Path
import socket
import socketserver
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Mapping

from .event_log import log_event
from .remote_access import (
    LOOPBACK_HOST,
    MAX_PORT,
    MIN_PORT,
    PanelThrottle,
    RemoteAccessRepository,
    Session,
    SessionStore,
    ThrottleResult,
    generate_password,
    is_loopback_client,
)
from .services import Actor, ServiceResult, StatusSnapshot, safe_sound_ids
from .sound_catalog import SOUND_BY_ID


__all__ = ["PanelServer", "self_test"]

# Faz 10'da panel rolü sabittir: günlük eylemler (nöbetçi), yapılandırma yok.
PANEL_ROLE = "nobetci"
PANEL_LABEL = "panel"
COOKIE_NAME = "oz_panel"

MAX_HEADER_BYTES = 8192
MAX_REQUEST_LINE_BYTES = 2048
MAX_HEADER_COUNT = 40
MAX_BODY_BYTES = 8192
MAX_FORM_FIELDS = 8
MAX_CONNECTIONS = 16
# Sınır aşımında "meşgul" yanıtı gönderen kısa ömürlü iş parçacığı sayısı.
MAX_REFUSAL_THREADS = 4
REQUEST_TIMEOUT_SECONDS = 10.0
# İsteğin tamamı (istek satırı, başlıklar ve gövde) kabulden sonra bu sürede
# okunmuş olmalıdır; yukarıdaki toplam süre yanıtın gönderilmesini de kapsar.
READ_TIMEOUT_SECONDS = 3.0
# Bekleyen okuma en çok bu aralıkla durdurma bayrağına bakar.
RECV_SLICE_SECONDS = 0.5
LINGER_SECONDS = 1.0
STOP_TIMEOUT_SECONDS = 3.0
DUPLICATE_WINDOW_SECONDS = 3.0
DEFER_MINUTES = 5
LOG_BURST = 20
LOG_WINDOW_SECONDS = 60.0

_ASSET_DIR = Path(__file__).resolve().parent / "assets" / "panel"
# Adres -> (dosya adı, içerik türü). Dosya yolu hiçbir zaman istekten kurulmaz.
_STATIC_FILES: dict[str, tuple[str, str]] = {
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
}

_HTML = "text/html; charset=utf-8"
_JSON = "application/json; charset=utf-8"

# Her yanıtta (hata, yönlendirme ve durağan dosyalar dâhil) gönderilir.
# Referrer-Policy bilinçli olarak "same-origin"dir: "no-referrer" altında
# tarayıcılar form gönderiminde ``Origin: null`` yollar ve kaynak denetimi
# her formu reddederdi. "same-origin" başka siteye hiçbir yönlendiren bilgisi
# sızdırmaz.
_SECURITY_HEADERS: tuple[str, ...] = (
    "Cache-Control: no-store",
    "X-Content-Type-Options: nosniff",
    "Referrer-Policy: same-origin",
    "X-Frame-Options: DENY",
    "Content-Security-Policy: default-src 'none'; style-src 'self'; script-src 'self'; "
    "img-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
    "base-uri 'none'",
)

_REASONS: dict[int, str] = {
    200: "OK",
    303: "See Other",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    411: "Length Required",
    413: "Content Too Large",
    414: "URI Too Long",
    415: "Unsupported Media Type",
    421: "Misdirected Request",
    431: "Request Header Fields Too Large",
    500: "Internal Server Error",
    503: "Service Unavailable",
}

_ERROR_TEXT: dict[int, str] = {
    400: "Geçersiz istek.",
    401: "Oturum açılmamış.",
    403: "İstek reddedildi.",
    404: "Sayfa bulunamadı.",
    405: "Bu yöntem desteklenmiyor.",
    411: "İstek uzunluğu belirtilmelidir.",
    413: "İstek çok büyük.",
    414: "Adres çok uzun.",
    415: "Desteklenmeyen içerik türü.",
    431: "İstek başlıkları çok büyük.",
    500: "Panelde beklenmeyen bir hata oluştu.",
    503: "Panel kapalı.",
}

_LOGIN_MESSAGES: dict[str, str] = {
    "hatali": "Parola hatalı.",
    "bekle": "Çok fazla hatalı deneme yapıldı.",
    "kilitli": "Çok fazla hatalı deneme nedeniyle panel girişi geçici olarak kapatıldı.",
    "degisti": "Panel parolası ya da ayarı az önce değişti; yeniden giriş yapın.",
    "mesgul": "Panel şu anda meşgul; birkaç saniye sonra yeniden deneyin.",
    "cikis": "Oturum kapatıldı.",
    "oturum": "Oturum süresi doldu; yeniden giriş yapın.",
}

_SOURCE_TEXT: dict[str, str] = {
    "zamanli": "zamanlı",
    "elle": "zil bilgisayarından",
    "panel": "panelden",
}

_TOKEN_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'*+-.^_`|~"
)
_HEX = frozenset("0123456789abcdefABCDEF")


class _HttpError(Exception):
    """İstek bu durum koduyla reddedilir."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _Disconnected(Exception):
    """İstemci bağlantıyı kapattı ya da süre sınırını aştı; yanıt verilmez."""


def _e(value: object) -> str:
    """Sayfaya giren HER değişken metin bu tek yardımcıdan geçer."""
    return html.escape(str(value), quote=True)


def _key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


# ---------------------------------------------------------------------------
# İstek ayrıştırma (saf işlevler)
# ---------------------------------------------------------------------------


def _parse_head(head: bytes) -> tuple[str, str, dict[str, list[str]]]:
    """İstek satırı ve başlıkları ayrıştırır; şüpheli her biçim 400'dür."""
    lines = head.split(b"\r\n")
    request_line = lines[0]
    if len(request_line) > MAX_REQUEST_LINE_BYTES:
        raise _HttpError(414, "satir")
    try:
        parts = request_line.decode("ascii").split(" ")
    except UnicodeDecodeError as exc:
        raise _HttpError(400, "satir") from exc
    if len(parts) != 3 or any(
        not part or any(not "!" <= char <= "~" for char in part) for part in parts
    ):
        raise _HttpError(400, "satir")
    method, target, version = parts
    if version not in ("HTTP/1.0", "HTTP/1.1") or not target.startswith("/"):
        raise _HttpError(400, "satir")
    if len(lines) - 1 > MAX_HEADER_COUNT:
        raise _HttpError(431, "baslik_sayisi")
    headers: dict[str, list[str]] = {}
    for raw in lines[1:]:
        name, separator, value = raw.partition(b":")
        # Boş satır, katlanmış (boşlukla başlayan) satır, adı geçersiz başlık
        # ve denetim karakteri taşıyan değer reddedilir.
        if (
            not separator
            or not name
            or any(chr(byte) not in _TOKEN_CHARS for byte in name)
            or any((byte < 0x20 and byte != 0x09) or byte == 0x7F for byte in value)
        ):
            raise _HttpError(400, "baslik")
        headers.setdefault(name.decode("ascii").lower(), []).append(
            value.decode("latin-1").strip(" \t")
        )
    return method, target, headers


def _unquote(text: str) -> str:
    raw = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char == "+":
            raw.append(0x20)
            index += 1
        elif char == "%":
            pair = text[index + 1 : index + 3]
            if len(pair) != 2 or any(item not in _HEX for item in pair):
                raise _HttpError(400, "govde")
            raw.append(int(pair, 16))
            index += 3
        else:
            raw.append(ord(char))
            index += 1
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _HttpError(400, "govde") from exc


def _parse_form(body: bytes) -> dict[str, str]:
    """``application/x-www-form-urlencoded`` gövdeyi ayrıştırır; yinelenen alan 400'dür."""
    try:
        text = body.decode("ascii")
    except UnicodeDecodeError as exc:
        raise _HttpError(400, "govde") from exc
    fields: dict[str, str] = {}
    if not text:
        return fields
    pairs = text.split("&")
    if len(pairs) > MAX_FORM_FIELDS:
        raise _HttpError(400, "govde")
    for pair in pairs:
        name, _, value = pair.partition("=")
        key = _unquote(name)
        if not key or key in fields:
            raise _HttpError(400, "govde")
        fields[key] = _unquote(value)
    return fields


def _cookie_value(headers: Mapping[str, list[str]]) -> str | None:
    """Oturum çerezinin değeri; çelişen iki değer varsa ``None``."""
    found: str | None = None
    for header in headers.get("cookie", []):
        for part in header.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name == COOKIE_NAME:
                if found is not None and found != value:
                    return None
                found = value
    return found or None


def _same_origin(headers: Mapping[str, list[str]], host: str) -> bool:
    """POST isteği panelin kendi sayfasından mı geldi?

    ``Origin`` varsa tam olarak ``http://<Host>`` olmalıdır (``null`` dâhil
    her başka değer ret). Yoksa ``Referer`` aynı kaynağı göstermelidir. İkisi
    de yoksa istek reddedilir.
    """
    expected = "http://" + host
    origins = headers.get("origin", [])
    if origins:
        return len(origins) == 1 and origins[0] == expected
    referers = headers.get("referer", [])
    if len(referers) != 1:
        return False
    return referers[0] == expected or referers[0].startswith(expected + "/")


# ---------------------------------------------------------------------------
# Görünüm (durumdan Türkçe satırlar; hem HTML hem /durum.json bunu kullanır)
# ---------------------------------------------------------------------------


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _countdown(seconds: float) -> str:
    total = int(seconds)
    if total <= 0:
        return "şimdi"
    if total < 60:
        return f"{total} sn sonra"
    if total < 3600:
        return f"{total // 60} dk {total % 60} sn sonra"
    return f"{total // 3600} sa {(total % 3600) // 60} dk sonra"


def _view(status: StatusSnapshot) -> dict[str, Any]:
    """Durum anlık görüntüsünden ekranda gösterilecek düz (kaçışsız) metinler."""
    now = _parse_time(status.server_time)
    clock_text = now.strftime("%d.%m.%Y %H:%M:%S") if now is not None else "bilinmiyor"

    next_time = _parse_time(status.next_event_time)
    if next_time is None:
        next_text = "Yaklaşan zil yok."
    else:
        when = next_time.strftime("%H:%M")
        if now is not None and next_time.date() != now.date():
            when = next_time.strftime("%d.%m.%Y %H:%M")
        next_text = f"{status.next_event_label or 'Zil'} — {when}"
        if now is not None:
            next_text += f" ({_countdown((next_time - now).total_seconds())})"

    if status.playing_label is None:
        playing_text = "Çalan ses yok."
    else:
        source = _SOURCE_TEXT.get(str(status.playing_source), "bilinmeyen kaynak")
        playing_text = f"{status.playing_label} · {source}"
        since = _parse_time(status.playing_since)
        if since is not None:
            playing_text += f" · başlangıç {since.strftime('%H:%M:%S')}"

    badges: list[dict[str, str]] = []
    if status.muted_today:
        badges.append({"tur": "uyari", "metin": "Bugün zil çalma: AÇIK"})
    if status.paused:
        badges.append(
            {"tur": "uyari", "metin": "Ziller duraklatılmış (zil bilgisayarından sürdürülür)"}
        )
    if not badges:
        badges.append({"tur": "tamam", "metin": "Ziller etkin"})

    if status.deferral_remaining_count is None:
        deferral_text = "Ertelenecek yaklaşan zil yok."
    else:
        deferral_text = (
            f"Kalan erteleme hakkı: {status.deferral_remaining_count} kez, "
            f"{status.deferral_remaining_minutes} dk."
        )

    notices = [
        f"{item.get('time', '')} · {item.get('level', '')} · {item.get('message', '')}"
        for item in reversed(status.notices)
    ]
    return {
        "saat": clock_text,
        "sonraki": next_text,
        "calan": playing_text,
        "rozetler": badges,
        "erteleme": deferral_text,
        "bildirimler": notices,
    }


def _page(title: str, body: str, *, script: bool = False) -> bytes:
    """Sayfa iskeleti. ``title`` ve ``body`` çağıran tarafından kaçışlanmıştır."""
    script_tag = '<script src="/panel.js" defer></script>' if script else ""
    return (
        '<!doctype html>\n<html lang="tr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title>"
        '<link rel="stylesheet" href="/panel.css"></head>'
        f"<body><main>{body}</main>{script_tag}</body></html>\n"
    ).encode("utf-8")


def _error_page(status: int) -> bytes:
    text = _ERROR_TEXT.get(status, "İstek işlenemedi.")
    return _page(
        "Hata",
        f'<div class="kart"><p>{_e(text)}</p><p><a href="/">Panele dön</a></p></div>',
    )


def _login_page(message: str | None, wait_seconds: int) -> bytes:
    """Giriş sayfası: okul adı, sürüm ya da durum içermez; yalnız parola alanı."""
    notes = ""
    if message:
        notes += f'<p class="ileti ileti-ret">{_e(message)}</p>'
    if wait_seconds > 0:
        notes += (
            f'<p class="ileti ileti-ret">Yeniden denemeden önce {_e(wait_seconds)} '
            "saniye bekleyin.</p>"
        )
    body = (
        '<div class="kart giris"><h1>Giriş</h1>'
        f"{notes}"
        '<form method="post" action="/giris" autocomplete="off">'
        '<label for="parola">Panel parolası</label>'
        '<input type="password" id="parola" name="parola" autocomplete="off" '
        'maxlength="128" required autofocus>'
        "<button>Giriş yap</button></form></div>"
    )
    return _page("Giriş", body)


def _hidden(csrf: str, **fields: str) -> str:
    items = {"csrf": csrf, **fields}
    return "".join(
        f'<input type="hidden" name="{_e(name)}" value="{_e(value)}">'
        for name, value in items.items()
    )


def _panel_page(status: StatusSnapshot, csrf: str, flash: tuple[bool, str] | None) -> bytes:
    view = _view(status)
    flash_html = ""
    if flash is not None:
        kind = "ileti-tamam" if flash[0] else "ileti-ret"
        flash_html = f'<p class="ileti {kind}" role="status">{_e(flash[1])}</p>'
    badges = "".join(
        f'<span class="rozet rozet-{_e(item["tur"])}">{_e(item["metin"])}</span>'
        for item in view["rozetler"]
    )
    ring_forms = "".join(
        '<form method="post" action="/eylem/zil">'
        f"{_hidden(csrf, ses=sound_id)}"
        f"<button>{_e(SOUND_BY_ID[sound_id].label)}</button></form>"
        for sound_id in safe_sound_ids()
    )
    notices = "".join(f"<li>{_e(line)}</li>" for line in view["bildirimler"]) or (
        "<li>Bildirim yok.</li>"
    )
    body = (
        f'<div class="ust"><h1>{_e(status.school_name)}</h1>'
        f'<form method="post" action="/cikis">{_hidden(csrf)}'
        '<button class="ikincil">Çıkış</button></form></div>'
        '<div id="baglanti" class="uyari-buyuk" role="alert" hidden>'
        "Zil bilgisayarına ulaşılamıyor. Bu sayfadaki bilgiler eski olabilir.</div>"
        f"{flash_html}"
        '<section class="kart">'
        f'<p>Zil bilgisayarının saati: <strong id="saat">{_e(view["saat"])}</strong></p>'
        f'<p>Sıradaki zil: <strong id="sonraki">{_e(view["sonraki"])}</strong></p>'
        f'<p>Şu anda çalan: <strong id="calan">{_e(view["calan"])}</strong></p>'
        f'<p id="rozetler">{badges}</p>'
        '<p class="soluk"><a href="/">Yenile</a></p></section>'
        f'<section class="kart"><h2>Zil çal</h2><div class="dugmeler">{ring_forms}</div></section>'
        '<section class="kart"><h2>Ses</h2><div class="dugmeler">'
        f'<form method="post" action="/eylem/durdur">{_hidden(csrf)}'
        '<button class="tehlike">Sesi durdur</button></form></div></section>'
        '<section class="kart"><h2>Bugün</h2><div class="dugmeler">'
        f'<form method="post" action="/eylem/sustur">{_hidden(csrf, hedef="ac")}'
        '<button class="ikincil">Bugün zil çalma: AÇ</button></form>'
        f'<form method="post" action="/eylem/sustur">{_hidden(csrf, hedef="kapat")}'
        '<button class="ikincil">Bugün zil çalma: KALDIR</button></form>'
        f'<form method="post" action="/eylem/ertele">{_hidden(csrf)}'
        f"<button>Sonraki zili {DEFER_MINUTES} dk ertele</button></form></div>"
        f'<p class="soluk" id="erteleme">{_e(view["erteleme"])}</p></section>'
        '<section class="kart"><h2>Son bildirimler</h2>'
        f'<ul id="bildirimler">{notices}</ul></section>'
        f'<p class="soluk">Okul Zili {_e(status.version)} · yalnız bu bilgisayardan erişilir.</p>'
    )
    return _page(_e(status.school_name), body, script=True)


# ---------------------------------------------------------------------------
# Günlük
# ---------------------------------------------------------------------------


class _EventLimiter:
    """Panel olaylarını hız sınırıyla günlüğe yazar (istek seli günlüğü doldurmasın).

    Üç AYRI kova vardır; biri dolunca öbürleri etkilenmez:

    * ``log``: kimlik doğrulaması gerektirmeyen gürültü (``panel_istek_reddi``,
      ``panel_baglanti_reddi``, işleyici hataları). Herhangi bir yerel süreç
      ya da tarayıcıdaki yabancı sayfa bu kovayı doldurabilir.
    * ``log_security``: parola denenmeden reddedilen girişler (bekle / kilitli
      / meşgul). Oturumsuz yerel süreç bu kovayı da doldurabilir.
    * ``log_session``: yalnız geçerli oturum + belirteçle ulaşılan ret
      kayıtları (``panel_ses_reddi``). Oturumu olmayan hiçbir istek bu kovaya
      yazamaz; giriş reddi seli tatbikat/tören sesi denemesinin izini silemez.

    Denenmiş girişler (``tamam`` / ``hatali``) ve çıkış ``write`` ile sınırsız
    yazılır: hatalı girişi ``PanelThrottle``, başarılı girişi tek seferde tek
    PBKDF2 doğrulaması zaten sınırlar; gürültü seli bu izi bastıramaz.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._lock = threading.Lock()
        now = time.monotonic()
        # kova -> [pencere başlangıcı, yazılan, bastırılan]
        self._buckets: dict[str, list[float]] = {
            "gurultu": [now, 0, 0],
            "guvenlik": [now, 0, 0],
            "oturum": [now, 0, 0],
        }

    def _limited(self, bucket: str, event: str, level: str, details: dict[str, Any]) -> None:
        suppressed = 0
        with self._lock:
            state = self._buckets[bucket]
            now = time.monotonic()
            if now - state[0] >= LOG_WINDOW_SECONDS:
                suppressed, state[2] = int(state[2]), 0
                state[0] = now
                state[1] = 0
            if state[1] >= LOG_BURST:
                state[2] += 1
                return
            state[1] += 1
        self.write(event, level, **details)
        if suppressed:
            self.write("panel_gunluk_bastirildi", "uyarı", adet=suppressed, kova=bucket)

    def log(self, event: str, level: str = "bilgi", **details: Any) -> None:
        """Gürültü kovası: kimliği doğrulanmamış isteklerin ret kayıtları."""
        self._limited("gurultu", event, level, details)

    def log_security(self, event: str, level: str = "bilgi", **details: Any) -> None:
        """Güvenlik kovası: parola denenmeden reddedilen (oturumsuz) girişler."""
        self._limited("guvenlik", event, level, details)

    def log_session(self, event: str, level: str = "bilgi", **details: Any) -> None:
        """Oturum kovası: yalnız kimliği doğrulanmış oturumdan gelen ret kayıtları."""
        self._limited("oturum", event, level, details)

    def write(self, event: str, level: str = "bilgi", **details: Any) -> None:
        """Sınırsız yazım (başlatma/durdurma, denenmiş giriş, çıkış)."""
        try:
            log_event(self._logger, event, level=level, **details)
        except Exception:
            # Günlük yazılamasa da panel ve zil motoru sürer.
            pass


# ---------------------------------------------------------------------------
# Sunucu ve işleyici
# ---------------------------------------------------------------------------


class _PanelHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # Asılı kalan bir istemci kapanışı bekletmesin.
    block_on_close = False
    address_family = socket.AF_INET
    # Windows'ta SO_REUSEADDR başka sürecin kapısını "çalmaya" izin verir ve
    # çakışma algılanmaz; orada SO_EXCLUSIVEADDRUSE kullanılır.
    allow_reuse_address = sys.platform != "win32"
    allow_reuse_port = False
    request_queue_size = MAX_CONNECTIONS

    def __init__(self, address: tuple[str, int], panel: "PanelServer") -> None:
        self.panel = panel
        self._connection_lock = threading.Lock()
        self._connections: set[socket.socket] = set()
        self._refusing = 0
        # ``stop`` kurar: bekleyen işleyiciler bir sonraki okuma diliminde çıkar.
        self.stopping = threading.Event()
        super().__init__(address, _PanelHandler)

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # HTTPServer.server_bind ``socket.getfqdn`` ile ad çözer (yavaşlayabilir,
        # ağa sorgu gönderebilir); bu yüzden doğrudan TCP katmanı kullanılır.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def verify_request(self, request: Any, client_address: Any) -> bool:
        try:
            allowed = is_loopback_client(client_address[0])
        except Exception:
            allowed = False
        if not allowed:
            self.panel._events.log("panel_baglanti_reddi", "uyarı", neden="adres")
        return allowed

    def process_request(self, request: Any, client_address: Any) -> None:
        with self._connection_lock:
            if len(self._connections) >= self.panel._max_connections:
                over_limit = True
            else:
                over_limit = False
                self._connections.add(request)
        if over_limit:
            self.panel._events.log("panel_baglanti_reddi", "uyarı", neden="sinir")
            # Kısa, sabit bir 503: sessiz kapatma tanıyı zorlaştırır. Yanıt ayrı,
            # ~1 sn ömürlü iş parçacığından gider (kabul döngüsü beklemez); bu
            # yuvalar da doluysa bağlantı yanıtsız kapatılır.
            with self._connection_lock:
                refuse = self._refusing < MAX_REFUSAL_THREADS
                if refuse:
                    self._refusing += 1
            if refuse:
                try:
                    threading.Thread(
                        target=self._refuse_busy, args=(request,), name="yerel-panel-ret", daemon=True
                    ).start()
                    return
                except Exception:
                    with self._connection_lock:
                        self._refusing -= 1
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._connection_lock:
                self._connections.discard(request)
            raise

    def _refuse_busy(self, request: Any) -> None:
        """Sınır aşımında 503 gönderir, girdiyi kısa süre boşaltır ve kapatır."""
        try:
            request.settimeout(LINGER_SECONDS)
            request.sendall(_BUSY_RESPONSE)
            request.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + LINGER_SECONDS
            drained = 0
            while drained < 16 * 1024 and not self.stopping.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                request.settimeout(min(remaining, RECV_SLICE_SECONDS))
                try:
                    chunk = request.recv(4096)
                except TimeoutError:
                    continue
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass
        finally:
            with self._connection_lock:
                self._refusing -= 1
            try:
                request.close()
            except OSError:
                pass

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._connection_lock:
                self._connections.discard(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Varsayılan uygulama sys.stderr'e yazar; penceresiz exe'de yoktur.
        error = sys.exc_info()[0]
        self.panel._events.log(
            "panel_isleyici_hatasi",
            "kritik",
            hata=(error.__name__ if error is not None else "bilinmiyor"),
        )

    def active_connections(self) -> int:
        with self._connection_lock:
            return len(self._connections)

    def close_connections(self) -> None:
        """Açık istemci soketlerini kapatır ve bekleyen işleyicileri uyandırır.

        Linux'ta ``shutdown`` bekleyen ``recv``'i hemen döndürür. Windows'ta
        başka iş parçacığından kapatma bekleyen okumayı uyandırmaz; işleyici
        ``stopping`` bayrağını en geç ``RECV_SLICE_SECONDS`` sonra görüp çıkar.
        """
        self.stopping.set()
        with self._connection_lock:
            connections = list(self._connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass


class _PanelHandler(http.server.BaseHTTPRequestHandler):
    server_version = ""
    sys_version = ""
    protocol_version = "HTTP/1.0"
    timeout = REQUEST_TIMEOUT_SECONDS
    server: _PanelHTTPServer

    # --- temel sınıfın stderr'e yazan yolları ------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # İstek başına günlük tutulmaz; ret ve hatalar ``_reject`` ile yazılır.
        return

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        return

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._send_error(int(code))

    # --- giriş noktası -----------------------------------------------------

    def handle(self) -> None:
        panel = self.server.panel
        self._responded = False
        self._unread_body = False
        try:
            self._serve(panel)
        except (_Disconnected, OSError):
            pass
        except Exception as exc:
            panel._events.log("panel_isleyici_hatasi", "kritik", hata=type(exc).__name__)
            if not self._responded:
                try:
                    self._send_error(500)
                except OSError:
                    pass

    def _serve(self, panel: "PanelServer") -> None:
        client = str(self.client_address[0])
        # 1) İstemci adresi (Faz 10: yalnız geri döngü). Yanıt verilmez.
        if not is_loopback_client(client):
            return
        started = time.monotonic()
        # İsteğin tamamı (başlıklar + gövde) için tek ve kısa okuma süresi:
        # hiçbir şey göndermeyen ya da başlığı tamamlayıp gövdeyi göndermeyen
        # bağlantı yuvayı en çok bu kadar tutar.
        deadline = started + min(panel._request_timeout, panel._read_timeout)
        try:
            method, target, headers, rest = self._read_head(deadline)
            # 2) Host izin listesi: oturumdan ve yöntemden önce (DNS rebinding).
            hosts = headers.get("host", [])
            if len(hosts) != 1 or hosts[0] not in panel._allowed_hosts:
                self._reject(panel, 421, "host", body=b"")
                return
            host = hosts[0]
            # 3) Yöntem.
            if method not in ("GET", "POST"):
                self._reject(panel, 405, "yontem", extra=("Allow: GET, POST",))
                return
            if "transfer-encoding" in headers:
                raise _HttpError(400, "aktarim_kodlamasi")
            # Gövde uzunluğu yalnız başlıktan doğrulanır (411/400/413); gövde
            # aşağıdaki ucuz denetimlerden sonra okunur.
            length = self._body_length(method, headers)
            # Bundan sonra gönderilen her yanıt, okunmamış gövdeyi kısa süre
            # boşaltır (yoksa kapatma RST üretir ve istemci yanıtı göremez).
            self._unread_body = length > len(rest)
            if not panel._repository.panel_enabled:
                # Ayar bu arada kapatıldıysa sunucu durdurulana kadar da kapalıdır.
                self._reject(panel, 503, "kapali")
                return
            path = target.partition("?")[0]
            query = target.partition("?")[2]
            # Gövde beklenmeden yapılabilen denetimler: bunlardan geçemeyen
            # istek için gövde hiç okunmaz.
            if method == "POST" and not self._post_precheck(panel, client, host, path, headers):
                return
            body = self._read_body(length, rest, deadline)
            self._unread_body = False
            if method == "GET":
                self._get(panel, client, path, query, headers)
            else:
                self._post(panel, client, host, path, headers, body)
        except _HttpError as error:
            self._reject(panel, error.status, error.reason)

    # --- okuma -------------------------------------------------------------

    def _recv(self, deadline: float) -> bytes:
        """Süre sınırına kadar veri bekler; kısa dilimlerle durdurma bayrağına bakar."""
        stopping = self.server.stopping
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or stopping.is_set():
                raise _Disconnected()
            self.connection.settimeout(min(remaining, RECV_SLICE_SECONDS))
            try:
                chunk = self.connection.recv(4096)
            except TimeoutError:
                # 3.10+: ``socket.timeout`` bu sınıfın takma adıdır.
                continue
            if not chunk:
                raise _Disconnected()
            return chunk

    def _read_head(self, deadline: float) -> tuple[str, str, dict[str, list[str]], bytes]:
        data = b""
        while True:
            end = data.find(b"\r\n\r\n")
            if end >= 0:
                break
            if len(data) > MAX_HEADER_BYTES:
                raise _HttpError(431, "baslik_boyutu")
            data += self._recv(deadline)
        if end > MAX_HEADER_BYTES:
            raise _HttpError(431, "baslik_boyutu")
        method, target, headers = _parse_head(data[:end])
        return method, target, headers, data[end + 4 :]

    @staticmethod
    def _body_length(method: str, headers: Mapping[str, list[str]]) -> int:
        """Bildirilen gövde uzunluğunu doğrular; gövdeyi beklemez."""
        lengths = headers.get("content-length", [])
        if method == "GET":
            if lengths and lengths != ["0"]:
                raise _HttpError(400, "govde")
            return 0
        if not lengths:
            raise _HttpError(411, "uzunluk_yok")
        raw = lengths[0]
        if len(lengths) != 1 or not raw.isascii() or not raw.isdigit() or len(raw) > 9:
            raise _HttpError(400, "uzunluk")
        length = int(raw)
        if length > MAX_BODY_BYTES:
            raise _HttpError(413, "govde_boyutu")
        return length

    def _read_body(self, length: int, rest: bytes, deadline: float) -> bytes:
        body = rest
        while len(body) < length:
            body += self._recv(deadline)
        return body[:length]

    # --- yazma -------------------------------------------------------------

    def _send(
        self,
        status: int,
        body: bytes = b"",
        content_type: str = _HTML,
        extra: tuple[str, ...] = (),
    ) -> None:
        lines = [
            f"HTTP/1.0 {status} {_REASONS.get(status, 'Error')}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            "Connection: close",
            *_SECURITY_HEADERS,
            *extra,
        ]
        payload = "\r\n".join(lines).encode("ascii") + b"\r\n\r\n" + body
        self._responded = True
        self.connection.settimeout(self.server.panel._request_timeout)
        self.connection.sendall(payload)
        if status >= 400 or self._unread_body:
            self._linger()

    def _linger(self) -> None:
        """Hata yanıtından sonra okunmamış girdiyi kısa süre boşaltır.

        Okunmamış veriyle kapatılan soket karşıya RST gönderir ve istemci
        hata yanıtını göremeyebilir (ör. 413).
        """
        try:
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + LINGER_SECONDS
            drained = 0
            while drained < 64 * 1024:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self.server.stopping.is_set():
                    break
                self.connection.settimeout(remaining)
                chunk = self.connection.recv(4096)
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass

    def _send_error(self, status: int, extra: tuple[str, ...] = ()) -> None:
        self._send(status, _error_page(status), extra=extra)

    def _reject(
        self,
        panel: "PanelServer",
        status: int,
        reason: str,
        *,
        body: bytes | None = None,
        extra: tuple[str, ...] = (),
    ) -> None:
        # ``reason`` yalnız bu modüldeki sabit kısa kodlardır; istek içeriği yazılmaz.
        panel._events.log("panel_istek_reddi", "uyarı", durum=status, neden=reason)
        if body is None:
            self._send_error(status, extra)
        else:
            self._send(status, body, extra=extra)

    def _redirect(self, location: str, extra: tuple[str, ...] = ()) -> None:
        self._send(303, b"", extra=(f"Location: {location}", *extra))

    # --- yönlendirme -------------------------------------------------------

    def _session(
        self, panel: "PanelServer", client: str, headers: Mapping[str, list[str]], *, touch: bool
    ) -> tuple[Session | None, str | None]:
        session_id = _cookie_value(headers)
        if session_id is None:
            return None, None
        return panel.sessions.get(session_id, client, touch=touch), session_id

    def _get(
        self,
        panel: "PanelServer",
        client: str,
        path: str,
        query: str,
        headers: Mapping[str, list[str]],
    ) -> None:
        static = _STATIC_FILES.get(path)
        if static is not None:
            self._send(200, panel._assets[path], static[1])
            return
        if path == "/giris":
            session, _ = self._session(panel, client, headers, touch=False)
            if session is not None:
                self._redirect("/")
                return
            code = query[2:] if query.startswith("m=") else ""
            self._send(
                200,
                _login_page(_LOGIN_MESSAGES.get(code), panel.throttle.wait_seconds(client)),
            )
            return
        if path == "/durum.json":
            # Kendiliğinden yenileme boşta kalma süresini uzatmaz (touch=False).
            session, _ = self._session(panel, client, headers, touch=False)
            if session is None:
                self._send(401, b'{"hata": "oturum"}', _JSON)
                return
            try:
                status = panel._service.status()
                payload = {**status.to_dict(), "gorunum": _view(status)}
                body = json.dumps(payload, ensure_ascii=True).replace("<", "\\u003c")
            except Exception as exc:
                panel._events.log("panel_durum_hatasi", "kritik", hata=type(exc).__name__)
                self._send(500, b'{"hata": "durum"}', _JSON)
                return
            self._send(200, body.encode("ascii"), _JSON)
            return
        if path == "/":
            session, session_id = self._session(panel, client, headers, touch=True)
            if session is None or session_id is None:
                self._redirect("/giris")
                return
            try:
                status = panel._service.status()
                page = _panel_page(status, session.csrf_token, panel._take_flash(session_id))
            except Exception as exc:
                panel._events.log("panel_durum_hatasi", "kritik", hata=type(exc).__name__)
                self._send_error(500)
                return
            self._send(200, page)
            return
        if path in _POST_PATHS:
            self._reject(panel, 405, "yontem", extra=("Allow: POST",))
            return
        if path == "/favicon.ico":
            # Tarayıcı her sayfada kendiliğinden ister; günlüğü doldurmasın.
            self._send_error(404)
            return
        self._reject(panel, 404, "yol")

    def _post_precheck(
        self,
        panel: "PanelServer",
        client: str,
        host: str,
        path: str,
        headers: Mapping[str, list[str]],
    ) -> bool:
        """POST gövdesi okunmadan ÖNCE yapılan denetimler; ret yanıtını kendisi gönderir.

        Yol, içerik türü, kaynak ve (giriş dışındaki yollarda) geçerli oturum
        çerezi. Kimliği doğrulanmamış istemci, gövdesini hiç göndermediği bir
        istekle yuvayı ancak ``/giris`` yolunda ve okuma süresi kadar tutabilir.
        """
        if path not in _POST_PATHS:
            if path in _GET_PATHS:
                self._reject(panel, 405, "yontem", extra=("Allow: GET",))
            else:
                self._reject(panel, 404, "yol")
            return False
        content_types = headers.get("content-type", [])
        if (
            len(content_types) != 1
            or content_types[0].split(";")[0].strip().lower()
            != "application/x-www-form-urlencoded"
        ):
            self._reject(panel, 415, "icerik_turu")
            return False
        # Her POST: istek panelin kendi sayfasından gelmiş olmalı.
        if not _same_origin(headers, host):
            self._reject(panel, 403, "kaynak")
            return False
        if path != "/giris":
            session, _ = self._session(panel, client, headers, touch=False)
            if session is None:
                self._redirect("/giris")
                return False
        return True

    def _post(
        self,
        panel: "PanelServer",
        client: str,
        host: str,
        path: str,
        headers: Mapping[str, list[str]],
        body: bytes,
    ) -> None:
        # Yol, içerik türü ve kaynak ``_post_precheck`` ile gövdeden önce denetlendi.
        form = _parse_form(body)
        if path == "/giris":
            self._login(panel, client, headers, form)
            return
        session, session_id = self._session(panel, client, headers, touch=True)
        if session is None or session_id is None:
            self._redirect("/giris")
            return
        if not panel.sessions.check_csrf(session_id, client, form.get("csrf")):
            self._reject(panel, 403, "belirtec")
            return
        if path == "/cikis":
            panel.sessions.remove(session_id)
            panel._forget(session_id)
            # Sınırsız yazım: çıkış yalnız geçerli oturumla yapılır.
            panel._events.write("panel_cikis", kaynak=client)
            self._redirect("/giris?m=cikis", (_CLEAR_COOKIE,))
            return
        self._action(panel, client, session_id, path, form)

    def _login(
        self,
        panel: "PanelServer",
        client: str,
        headers: Mapping[str, list[str]],
        form: Mapping[str, str],
    ) -> None:
        password = form.get("parola", "")
        # Kuşak doğrulamadan ÖNCE okunur: doğrulama sürerken parola değişir ya
        # da panel durdurulursa (``invalidate_all``) bu giriş oturum alamaz.
        generation = panel.sessions.generation
        try:
            result = panel.throttle.attempt(
                client, lambda: panel._repository.verify_password(password)
            )
        except Exception:
            result = ThrottleResult(False, "hatali", 0)
        session: Session | None = None
        code = result.code
        if result.ok:
            session = panel.sessions.create_if_current(
                client, generation, role=PANEL_ROLE, label=PANEL_LABEL
            )
            if session is None:
                code = "degisti"
        # Parola ya da uzunluğu günlüğe yazılmaz; yalnız sonuç kodu ve adres.
        # Parolanın gerçekten denendiği sonuçlar sınırsız yazılır (deneme
        # sınırı onları zaten seyreltir); denenmeden reddedilenler güvenlik
        # kovasından geçer. Gürültü kovası (404/421 seli) bu izi bastıramaz.
        level = "bilgi" if session is not None else "uyarı"
        if result.code in ("tamam", "hatali"):
            panel._events.write("panel_giris", level, sonuc=code, kaynak=client)
        else:
            panel._events.log_security("panel_giris", level, sonuc=code, kaynak=client)
        if session is None:
            self._redirect(f"/giris?m={code if code in _LOGIN_MESSAGES else 'hatali'}")
            return
        previous = _cookie_value(headers)
        if previous is not None:
            # Eski oturum kimliği yeni girişle yaşamaz (oturum sabitleme).
            panel.sessions.remove(previous)
            panel._forget(previous)
        self._redirect(
            "/",
            (f"Set-Cookie: {COOKIE_NAME}={session.session_id}; HttpOnly; SameSite=Strict; Path=/",),
        )

    def _action(
        self,
        panel: "PanelServer",
        client: str,
        session_id: str,
        path: str,
        form: Mapping[str, str],
    ) -> None:
        service = panel._service
        # Rol ve etiket oturumdan değil sabitten gelir: Faz 10'da panel nöbetçidir.
        actor = Actor(role=PANEL_ROLE, label=PANEL_LABEL, origin=client)
        call: Callable[[], ServiceResult]
        # Çift tıklama anahtarı yalnız yan etkisi yinelenen eylemlerde (zil,
        # ertele) kurulur. Durdurma ve susturma hedef durumludur: yinelenmesi
        # zararsız, yutulması zararlıdır (acil "Sesi durdur" her zaman iletilir).
        key: str | None = None
        if path == "/eylem/zil":
            sound_id = form.get("ses", "")
            if sound_id not in safe_sound_ids():
                # Hizmet katmanı da reddeder; panel tören/tatbikat sesini ona
                # hiç iletmez (çift engel, U3).
                # Oturum kovası: oturumsuz giriş reddi seli bu izi bastıramaz.
                panel._events.log_session(
                    "panel_ses_reddi",
                    "uyarı",
                    ses=(sound_id if sound_id in SOUND_BY_ID else None),
                    kaynak=client,
                )
                panel._set_flash(session_id, False, "Bu ses panelden çalınamaz.")
                self._redirect("/")
                return
            key = f"zil:{sound_id}"
            call = lambda: service.ring(actor, sound_id)  # noqa: E731
        elif path == "/eylem/durdur":
            # Panel onay bayrağı göndermez: tören/ikaz yayını panelden kesilemez.
            call = lambda: service.stop_audio(actor)  # noqa: E731
        elif path == "/eylem/sustur":
            target = form.get("hedef", "")
            if target not in ("ac", "kapat"):
                raise _HttpError(400, "hedef")
            call = lambda: service.set_muted_today(actor, target == "ac")  # noqa: E731
        else:  # /eylem/ertele
            key = "ertele"
            call = lambda: service.defer_next(actor, DEFER_MINUTES)  # noqa: E731
        if key is not None and panel._is_duplicate(session_id, key):
            panel._set_flash(session_id, False, "Aynı istek az önce alındı; yinelenmedi.")
            self._redirect("/")
            return
        try:
            result = call()
            ok, message = bool(result.ok), str(result.message)
        except Exception as exc:
            panel._events.log("panel_eylem_hatasi", "kritik", hata=type(exc).__name__)
            ok, message = False, "İşlem tamamlanamadı."
        panel._set_flash(session_id, ok, message)
        self._redirect("/")


_GET_PATHS = frozenset({"/", "/giris", "/durum.json", *_STATIC_FILES})
_POST_PATHS = frozenset(
    {"/giris", "/cikis", "/eylem/zil", "/eylem/durdur", "/eylem/sustur", "/eylem/ertele"}
)
_CLEAR_COOKIE = (
    f"Set-Cookie: {COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; "
    "Expires=Thu, 01 Jan 1970 00:00:00 GMT"
)


_BUSY_BODY = (
    "Panel şu anda çok sayıda bağlantıyla meşgul. Birkaç saniye sonra yeniden deneyin.\n"
).encode("utf-8")
# Bağlantı sınırı aşıldığında kabul iş parçacığından gönderilen sabit yanıt.
_BUSY_RESPONSE = (
    "\r\n".join(
        (
            "HTTP/1.0 503 Service Unavailable",
            "Content-Type: text/plain; charset=utf-8",
            f"Content-Length: {len(_BUSY_BODY)}",
            "Connection: close",
            "Retry-After: 3",
            *_SECURITY_HEADERS,
        )
    ).encode("ascii")
    + b"\r\n\r\n"
    + _BUSY_BODY
)


def _load_assets() -> dict[str, bytes]:
    return {
        route: (_ASSET_DIR / file_name).read_bytes()
        for route, (file_name, _) in _STATIC_FILES.items()
    }


class PanelServer:
    """Yerel panelin yaşam döngüsü: ``start`` / ``stop`` yinelenebilir ve istisna fırlatmaz.

    ``throttle`` ve ``sessions`` verilmezse burada kurulur ve öznitelik olarak
    açıktır: uygulama ``throttle.take_sustained_alarm()`` / ``take_global_alarm()``
    / ``take_client_alarm()`` ile giriş uyarılarını izler, parola değişince ``sessions.invalidate_all()``
    çağırır (oturum kuşağı ilerler; doğrulaması süren giriş oturum alamaz).
    ``stop`` bütün oturumları kapatır.
    """

    def __init__(
        self,
        service: Any,
        repository: RemoteAccessRepository,
        logger: logging.Logger,
        *,
        host: str = LOOPBACK_HOST,
        port: int,
        throttle: PanelThrottle | None = None,
        sessions: SessionStore | None = None,
        clock: Callable[[], float] = time.monotonic,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
        read_timeout: float = READ_TIMEOUT_SECONDS,
        max_connections: int = MAX_CONNECTIONS,
    ) -> None:
        self._service = service
        self._repository = repository
        self._events = _EventLimiter(logger)
        self._host = host
        self._port = port
        self.throttle = throttle if throttle is not None else PanelThrottle()
        self.sessions = sessions if sessions is not None else SessionStore()
        self._clock = clock
        self._request_timeout = max(0.05, float(request_timeout))
        self._read_timeout = min(self._request_timeout, max(0.05, float(read_timeout)))
        self._max_connections = max(1, int(max_connections))
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._server: _PanelHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._allowed_hosts: frozenset[str] = frozenset()
        self._assets: dict[str, bytes] = {}
        self._flash: dict[str, tuple[bool, str]] = {}
        self._recent: dict[tuple[str, str], float] = {}

    # --- durum -------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return self._server is not None and thread is not None and thread.is_alive()

    @property
    def address(self) -> tuple[str, int] | None:
        """Dinlenen ``(adres, kapı)``; çalışmıyorsa ``None``."""
        server = self._server
        if server is None:
            return None
        return str(server.server_address[0]), int(server.server_address[1])

    @property
    def url(self) -> str | None:
        address = self.address
        return f"http://{address[0]}:{address[1]}" if address is not None else None

    @property
    def active_connections(self) -> int:
        server = self._server
        return server.active_connections() if server is not None else 0

    # --- yaşam döngüsü -----------------------------------------------------

    def start(self) -> bool:
        """Sunucuyu başlatır; başarısızlıkta ``False`` döner ve ``last_error`` dolar."""
        with self._lock:
            if self._server is not None:
                return True
            self.last_error = None
            port = self._port
            if self._host != LOOPBACK_HOST:
                return self._fail("Panel bu sürümde yalnız bu bilgisayarda çalışır.", "adres")
            if (
                isinstance(port, bool)
                or not isinstance(port, int)
                or not (port == 0 or MIN_PORT <= port <= MAX_PORT)
            ):
                return self._fail("Panel kapı numarası geçersiz.", "kapi")
            try:
                self._assets = _load_assets()
            except OSError:
                return self._fail("Panel dosyaları okunamadı.", "dosya")
            try:
                server = _PanelHTTPServer((LOOPBACK_HOST, port), self)
            except OSError as exc:
                in_use = exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(
                    exc, "winerror", None
                ) in (10013, 10048)
                if in_use:
                    return self._fail(f"Kapı {port} kullanımda.", "kapi_kullanimda")
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "soket")
            except Exception as exc:
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "bilinmiyor")
            bound = int(server.server_address[1])
            self._allowed_hosts = frozenset({f"{LOOPBACK_HOST}:{bound}", f"localhost:{bound}"})
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="yerel-panel",
                daemon=True,
            )
            try:
                thread.start()
            except Exception as exc:
                try:
                    server.server_close()
                except OSError:
                    pass
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "is_parcacigi")
            self._server = server
            self._thread = thread
            self._events.write("panel_baslatildi", kapi=bound)
            return True

    def _fail(self, message: str, reason: str) -> bool:
        self.last_error = message
        self._events.write("panel_baslatilamadi", "kritik", neden=reason)
        return False

    def stop(self) -> None:
        """Sunucuyu durdurur; en çok ~3 sn sürer, asılı istemci olsa da döner."""
        with self._lock:
            server, thread = self._server, self._thread
            self._server = None
            self._thread = None
            if server is None:
                return
            deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
            # Önce bayrak: bekleyen işleyiciler bir sonraki okuma diliminde çıkar
            # ve durdurma sırasında tamamlanan giriş oturum alamaz (kuşak).
            server.stopping.set()
            try:
                stopper = threading.Thread(
                    target=server.shutdown, name="yerel-panel-durdur", daemon=True
                )
                stopper.start()
                stopper.join(max(0.0, deadline - time.monotonic() - 0.5))
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
            server.close_connections()
            if thread is not None:
                thread.join(max(0.0, deadline - time.monotonic()))
            self.sessions.invalidate_all()
            with self._state_lock:
                self._flash.clear()
                self._recent.clear()
            self._events.write("panel_durduruldu")

    # --- işleyicinin kullandığı küçük durum ---------------------------------

    def _set_flash(self, session_id: str, ok: bool, message: str) -> None:
        with self._state_lock:
            if len(self._flash) >= 32:
                self._flash.clear()
            self._flash[_key(session_id)] = (ok, message)

    def _take_flash(self, session_id: str) -> tuple[bool, str] | None:
        with self._state_lock:
            return self._flash.pop(_key(session_id), None)

    def _forget(self, session_id: str) -> None:
        key = _key(session_id)
        with self._state_lock:
            self._flash.pop(key, None)
            for item in [item for item in self._recent if item[0] == key]:
                del self._recent[item]

    def _is_duplicate(self, session_id: str, action: str) -> bool:
        """Aynı oturum + aynı eylem 3 sn içinde yinelendiyse ``True`` (çift tıklama)."""
        key = (_key(session_id), action)
        with self._state_lock:
            now = self._clock()
            for item in [
                item
                for item, seen in self._recent.items()
                if now - seen >= DUPLICATE_WINDOW_SECONDS or now < seen
            ]:
                del self._recent[item]
            if key in self._recent:
                return True
            self._recent[key] = now
            return False


# ---------------------------------------------------------------------------
# Öz-test (--panel-kontrol)
# ---------------------------------------------------------------------------


def _loopback_connect(port: int, timeout: float) -> socket.socket:
    """Öz-testin istemci yarısı: bu modüldeki TEK giden bağlantı, yalnız geri döngüye.

    ``tests/test_packaging.py`` bu modülde başka hiçbir yerde bağlantı açan
    çağrı (``create_connection`` / ``connect`` …) bulunmadığını ve buradaki
    hedefin ``LOOPBACK_HOST`` olduğunu denetler.
    """
    return socket.create_connection((LOOPBACK_HOST, port), timeout=timeout)


def _raw_request(port: int, host_header: str, timeout: float = 5.0) -> bytes:
    with _loopback_connect(port, timeout) as client:
        client.settimeout(timeout)
        client.sendall(f"GET /giris HTTP/1.0\r\nHost: {host_header}\r\n\r\n".encode("ascii"))
        chunks: list[bytes] = []
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)


def self_test() -> tuple[bool, str]:
    """Paketli uygulamada sunucunun gerçekten çalıştığını sınar (``--panel-kontrol``).

    Geçici veri diziniyle 127.0.0.1 üzerinde boş bir kapıda sunucu açar; gerçek
    geri döngü isteğiyle ``/giris`` için 200, yanlış ``Host`` için 421 bekler ve
    durdurduktan sonra kapının kapandığını doğrular. İstisna fırlatmaz.
    """
    logger = logging.Logger("okul-zili-panel-kontrol")
    logger.addHandler(logging.NullHandler())
    server: PanelServer | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="okul-zili-panel-") as directory:
            repository = RemoteAccessRepository.for_data_dir(Path(directory))
            repository.set_password(generate_password())
            repository.set_enabled(True)
            # Oturum açılmadığı için hizmet katmanı hiç çağrılmaz.
            server = PanelServer(None, repository, logger, port=0)
            if not server.start():
                return False, f"Panel başlatılamadı: {server.last_error}"
            address = server.address
            if address is None:
                return False, "Panel adresi okunamadı."
            port = address[1]
            good = _raw_request(port, f"{LOOPBACK_HOST}:{port}")
            if not good.startswith(b"HTTP/1.0 200 ") or b'name="parola"' not in good:
                return False, "Giriş sayfası beklenen yanıtı vermedi."
            bad = _raw_request(port, f"saldirgan.example:{port}")
            if not bad.startswith(b"HTTP/1.0 421 "):
                return False, "Yanlış Host başlığı reddedilmedi."
            server.stop()
            try:
                _loopback_connect(port, 1.0).close()
            except OSError:
                return True, f"Panel öz-testi başarılı (127.0.0.1:{port})."
            return False, "Panel durdurulduktan sonra kapı açık kaldı."
    except Exception as exc:
        return False, f"Panel öz-testi başarısız ({type(exc).__name__})."
    finally:
        if server is not None:
            server.stop()
