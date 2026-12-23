"""Yerel panel sunucusu (Faz 10.3; Faz 11'de isteğe bağlı olarak okul ağına açılır).

DÖRDÜNCÜ BİLİNÇLİ AĞ İSTİSNASI — ve tek GELEN bağlantı istisnası. Paket içinde
``http.server`` / ``socketserver`` / ``socket`` içe aktarabilen tek modül
budur; varsayılan kapalıdır ve uygulama onu yalnız panel açıkken (tembel) içe
aktarır.

Dinleyiciler (Faz 11, K1–K3):

* YEREL dinleyici her zaman ve yalnız ``127.0.0.1``'dedir; geri döngü dışından
  gelen bağlantıyı yanıt vermeden kapatır.
* AĞ dinleyicisi yalnız etkin kapsam "liste" ya da "yerel ağ" iken, yöneticinin
  seçtiği TEK IPv4 adresinde açılır. ``0.0.0.0`` hiçbir yolda kullanılmaz;
  IPv6 dinlenmez. Adres bu bilgisayarda yoksa ağ dinleyicisi açılmaz, yerel
  dinleyici çalışmaya devam eder ve ``NETWORK_RETRY_SECONDS`` aralıkla yeniden
  denenir.
* Her bağlantıda, HTTP ayrıştırılmadan ÖNCE soketin karşı adresi
  ``remote_access.decide_client`` ile denetlenir: özel ağ dışı adres her
  kapsamda, liste dışı adres "liste" kapsamında yanıtsız kapatılır. Karar
  yalnız soket adresine bakar; ``X-Forwarded-For`` / ``Forwarded`` /
  ``X-Real-IP`` başlıkları hiçbir yerde okunmaz.
* ``Host`` izin listesi dinleyiciye göredir: yerelde ``127.0.0.1:kapı`` ve
  ``localhost:kapı``, ağda yalnız ``<seçili adres>:kapı``.
* Bağlantı sınırları: toplam 16; bu bilgisayar dışındaki adreslerin toplamı 12
  (yerel kullanıcıya her zaman yer kalır); bu bilgisayar dışındaki tek adres 4.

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

from dataclasses import dataclass
from datetime import datetime
from collections import deque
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
    RISK_TEXT_VERSION,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    ClientDecision,
    PanelThrottle,
    RemoteAccessRepository,
    Session,
    SessionStore,
    ThrottleResult,
    decide_client,
    generate_password,
    is_loopback_client,
    read_local_ipv4_addresses,
    validate_bind_address,
)
from .services import (
    UNMUTE_REFUSED_MESSAGE,
    Actor,
    ServiceResult,
    StatusSnapshot,
    safe_sound_ids,
)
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
# Bu bilgisayar dışındaki TEK adresin eşzamanlı bağlantı sınırı (K6-d) ve bu
# bilgisayar dışındaki adreslerin toplam sınırı. Toplam sınırın altında tutulur:
# ağdaki istemciler bütün yuvaları doldursa bile zil bilgisayarının kendi
# tarayıcısına yer kalır. Geri döngü yalnız toplam sınıra tabidir.
MAX_CONNECTIONS_PER_CLIENT = 4
MAX_NETWORK_CONNECTIONS = 12
# Ağ dinleyicisi açılamadıysa (adres yok, kapı dolu) bu aralıkla yeniden denenir;
# açıkken seçili adresin hâlâ bu bilgisayarda olduğu aynı aralıkla denetlenir.
NETWORK_RETRY_SECONDS = 30.0
LISTENER_LOCAL = "yerel"
LISTENER_NETWORK = "ag"
# Ağ dinleyicisinin durum kodları (``PanelServer.network_state``).
NETWORK_OFF = "kapali"
NETWORK_LISTENING = "dinliyor"
NETWORK_ADDRESS_MISSING = "adres_yok"
NETWORK_PORT_BUSY = "kapi_kullanimda"
NETWORK_ERROR = "hata"
# Güvenlik duvarı kuralı yok/uygun değil: ağ dinleyicisi bilerek AÇILMAZ (K7).
NETWORK_FIREWALL = "duvar_kurali"
# İlk uzak girişi bildirilmiş adreslerin üst sınırı.
MAX_ANNOUNCED_CLIENTS = 64
# Henüz bildirilmemiş "ilk uzak giriş" kayıtlarından en çok kaçı bekletilir.
MAX_PENDING_REMOTE_LOGINS = 8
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
    "kilitli": (
        "Çok fazla hatalı deneme nedeniyle bu cihazdan giriş geçici olarak kapatıldı. "
        "Denemeleri siz yapmadıysanız ağdaki başka bir cihaz yapmış olabilir. Beklemek "
        "istemiyorsanız zil bilgisayarında Yönetim merkezi › Yerel panel › "
        "“Giriş kilidini sıfırla” kullanılabilir."
    ),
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


_WEEKDAY_NAMES = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def _when(moment: datetime, now: datetime | None) -> str:
    """Zilin saati; bugün değilse günüyle: "yarın 08:18", "Pazartesi 08:18", "04.01.2027 08:18"."""
    text = moment.strftime("%H:%M")
    if now is None:
        return moment.strftime("%d.%m.%Y %H:%M")
    days = (moment.date() - now.date()).days
    if days == 0:
        return text
    if days == 1:
        return f"yarın {text}"
    if 1 < days < 7:
        return f"{_WEEKDAY_NAMES[moment.weekday()]} {text}"
    return moment.strftime("%d.%m.%Y %H:%M")


def _next_view(status: StatusSnapshot, now: datetime | None) -> dict[str, str]:
    """Sıradaki zil: adı, saati ve kalan süre (çalmayacaksa bunun nedeni)."""
    moment = _parse_time(status.next_event_time)
    if moment is None:
        return {"saat": "—", "ad": "Yaklaşan zil yok.", "sure": ""}
    # Geri sayım "zil çalacak" demektir; çalmayacak zil için gösterilmez.
    if status.paused:
        remaining = "çalmayacak (ziller duraklatıldı)"
    elif status.muted_today and (now is None or moment.date() == now.date()):
        remaining = "çalmayacak (bugün sessizde)"
    else:
        remaining = _countdown((moment - now).total_seconds()) if now is not None else ""
    return {"saat": _when(moment, now), "ad": status.next_event_label or "Zil", "sure": remaining}


def _view(status: StatusSnapshot) -> dict[str, Any]:
    """Durum anlık görüntüsünden ekranda gösterilecek düz (kaçışsız) metinler."""
    now = _parse_time(status.server_time)
    clock_text = now.strftime("%d.%m.%Y %H:%M:%S") if now is not None else "bilinmiyor"

    if status.playing_label is None:
        playing_text = "Teneffüs müziği" if status.music_playing else "Çalan ses yok."
    else:
        source = _SOURCE_TEXT.get(str(status.playing_source), "bilinmeyen kaynak")
        playing_text = f"{status.playing_label} · {source}"
        since = _parse_time(status.playing_since)
        if since is not None:
            playing_text += f" · başlangıç {since.strftime('%H:%M:%S')}"

    badges: list[dict[str, str]] = []
    if status.muted_today:
        badges.append({"tur": "uyari", "metin": "Bugün ziller sessizde"})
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
        "sonraki": _next_view(status, now),
        "calan": playing_text,
        "rozetler": badges,
        "erteleme": deferral_text,
        "bildirimler": notices,
        # Yayın kapısı (K10): zil düğmeleri etkin mi, değilse nedeni.
        "zil": {
            "izinli": bool(getattr(status, "ring_allowed", True)),
            "neden": str(getattr(status, "ring_blocked_reason", None) or ""),
        },
        # Sessize almayı zil bilgisayarı açtıysa panelden kaldırılamaz (K10).
        "sustur": {
            "acik": bool(status.muted_today),
            "kaldirilabilir": bool(getattr(status, "unmute_allowed", True)),
            "neden": (
                "" if bool(getattr(status, "unmute_allowed", True)) else UNMUTE_REFUSED_MESSAGE
            ),
        },
    }


def _page(title: str, body: str, *, script: bool = False) -> bytes:
    """Sayfa iskeleti. ``title`` ve ``body`` çağıran tarafından kaçışlanmıştır."""
    script_tag = '<script src="/panel.js" defer></script>' if script else ""
    return (
        '<!doctype html>\n<html lang="tr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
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
        kind = "ileti-tamam" if message == _LOGIN_MESSAGES["cikis"] else "ileti-ret"
        notes += f'<p class="ileti {kind}" role="alert">{_e(message)}</p>'
    if wait_seconds > 0:
        notes += (
            f'<p class="ileti ileti-ret" role="alert">Yeniden denemeden önce {_e(wait_seconds)} '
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


_SCOPE_FOOTERS: dict[str, str] = {
    SCOPE_LOCAL: "yalnız bu bilgisayardan erişilir.",
    SCOPE_LIST: "yalnız izin verilen adreslerden erişilir; bağlantı şifresizdir.",
    SCOPE_NETWORK: "okul ağındaki cihazlardan erişilir; bağlantı şifresizdir.",
}


def _panel_page(
    status: StatusSnapshot,
    csrf: str,
    flash: tuple[bool, str] | None,
    scope: str = SCOPE_LOCAL,
) -> bytes:
    view = _view(status)
    footer = _SCOPE_FOOTERS.get(scope, _SCOPE_FOOTERS[SCOPE_LOCAL])
    flash_html = ""
    if flash is not None:
        kind = "ileti-tamam" if flash[0] else "ileti-ret"
        flash_html = f'<p class="ileti {kind}" role="status">{_e(flash[1])}</p>'
    badges = "".join(
        f'<span class="rozet rozet-{_e(item["tur"])}">{_e(item["metin"])}</span>'
        for item in view["rozetler"]
    )
    # Yayın kapısı kapalıyken düğmeler devre dışı ve gerekçeli görünür; asıl
    # denetim hizmet katmanındadır (düğme elle etkinleştirilse de istek reddedilir).
    ring_open = bool(view["zil"]["izinli"])
    ring_disabled = "" if ring_open else " disabled"
    ring_forms = "".join(
        '<form method="post" action="/eylem/zil">'
        f"{_hidden(csrf, ses=sound_id)}"
        f"<button{ring_disabled}>{_e(SOUND_BY_ID[sound_id].label)}</button></form>"
        for sound_id in safe_sound_ids()
    )
    ring_note = (
        f'<p class="ileti ileti-ret" id="zil-neden"{"" if not ring_open else " hidden"}>'
        f'{_e(view["zil"]["neden"])}</p>'
    )
    unmute_open = bool(view["sustur"]["kaldirilabilir"])
    unmute_disabled = "" if unmute_open else " disabled"
    unmute_note = (
        f'<p class="ileti ileti-ret" id="sustur-neden"{"" if not unmute_open else " hidden"}>'
        f'{_e(view["sustur"]["neden"])}</p>'
    )
    notices = "".join(f"<li>{_e(line)}</li>" for line in view["bildirimler"]) or (
        "<li>Bildirim yok.</li>"
    )
    upcoming = view["sonraki"]
    # Yalnız o an işe yarayan düğme görünür; sayfa betiksiz de doğru açılır.
    mute_hidden = " hidden" if view["sustur"]["acik"] else ""
    unmute_hidden = "" if view["sustur"]["acik"] else " hidden"
    body = (
        f'<header class="ust"><h1>{_e(status.school_name)}</h1>'
        f'<form method="post" action="/cikis">{_hidden(csrf)}'
        '<button class="ikincil kucuk" data-acik>Çıkış</button></form></header>'
        '<div id="baglanti" class="uyari-buyuk" role="alert" hidden>'
        "Zil bilgisayarına ulaşılamıyor. Bu sayfadaki bilgiler eski olabilir.</div>"
        f"{flash_html}"
        '<section class="kart durum" aria-label="Durum">'
        '<div class="siradaki"><h2>Sıradaki zil</h2>'
        f'<p class="buyuk" id="sonraki-saat">{_e(upcoming["saat"])}</p>'
        f'<p class="ad" id="sonraki-ad">{_e(upcoming["ad"])}</p>'
        f'<p class="soluk" id="sonraki-sure">{_e(upcoming["sure"])}</p></div>'
        '<dl class="bilgi">'
        f'<div><dt>Şu anda çalan</dt><dd id="calan">{_e(view["calan"])}</dd></div>'
        f'<div><dt>Zil bilgisayarının saati</dt><dd id="saat">{_e(view["saat"])}</dd></div>'
        "</dl>"
        f'<p id="rozetler">{badges}</p></section>'
        '<div class="durdur">'
        f'<form method="post" action="/eylem/durdur">{_hidden(csrf)}'
        '<button class="tehlike" data-acik>Sesi durdur</button></form></div>'
        f'<section class="kart"><h2>Zil çal</h2>{ring_note}'
        f'<div class="dugmeler" id="zil-dugmeleri">{ring_forms}</div></section>'
        f'<section class="kart"><h2>Bugün</h2>{unmute_note}<div class="dugmeler">'
        f'<form method="post" action="/eylem/ertele">{_hidden(csrf)}'
        f'<button class="ikincil">Sonraki zili {DEFER_MINUTES} dk ertele</button></form>'
        f'<form method="post" action="/eylem/sustur" id="form-sustur"{mute_hidden}>{_hidden(csrf, hedef="ac")}'
        '<button class="ikincil">Bugünü sessize al</button></form>'
        f'<form method="post" action="/eylem/sustur" id="form-kaldir"{unmute_hidden}>{_hidden(csrf, hedef="kapat")}'
        f'<button class="ikincil" id="sustur-kaldir"{unmute_disabled}>'
        "Sessize almayı kaldır</button></form></div>"
        f'<p class="soluk" id="erteleme">{_e(view["erteleme"])}</p></section>'
        '<section class="kart"><h2>Son bildirimler</h2>'
        f'<ul id="bildirimler">{notices}</ul></section>'
        f'<p class="soluk altbilgi"><span id="kapsam">Okul Zili {_e(status.version)} · {_e(footer)}</span> '
        '<a href="/">Yenile</a></p>'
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
    """Tek dinleyici (yerel ya da ağ). Bağlantı sayımı ``PanelServer``'da ortaktır."""

    daemon_threads = True
    # Asılı kalan bir istemci kapanışı bekletmesin.
    block_on_close = False
    address_family = socket.AF_INET
    # Windows'ta SO_REUSEADDR başka sürecin kapısını "çalmaya" izin verir ve
    # çakışma algılanmaz; orada SO_EXCLUSIVEADDRUSE kullanılır.
    allow_reuse_address = sys.platform != "win32"
    allow_reuse_port = False
    request_queue_size = MAX_CONNECTIONS

    def __init__(
        self,
        address: tuple[str, int],
        panel: "PanelServer",
        *,
        listener: str = LISTENER_LOCAL,
        logical_host: str = LOOPBACK_HOST,
    ) -> None:
        self.panel = panel
        # Dinleyicinin türü ve kullanıcıya görünen adresi (sınamada soket adresi
        # geri döngüde kalırken mantıksal adres ağ adresidir).
        self.listener = listener
        self.logical_host = logical_host
        self.allowed_hosts: frozenset[str] = frozenset()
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

    def service_actions(self) -> None:
        # Yerel dinleyicinin döngüsü panelin bakım adımını da yürütür: ayar
        # değişikliğini uygular, ağ dinleyicisini yeniden dener.
        if self.listener == LISTENER_LOCAL and not self.stopping.is_set():
            self.panel._maintain()

    def verify_request(self, request: Any, client_address: Any) -> bool:
        """HTTP ayrıştırılmadan ÖNCE: karşı adres bu kapsamda kabul ediliyor mu."""
        client = ""
        try:
            client = self.panel._peer(client_address, self.listener)
            decision = self.panel._decide(client, self.listener)
        except Exception:
            decision = ClientDecision(False, "adres_gecersiz")
        if not decision.allowed:
            # Kaynak adres kayda girer: "kapıyı kim çaldı" sorusu yanıtlanabilsin.
            self.panel._events.log(
                "panel_baglanti_reddi",
                "uyarı",
                neden="adres",
                ayrinti=decision.reason,
                kaynak=str(client)[:64],
            )
        return decision.allowed

    def process_request(self, request: Any, client_address: Any) -> None:
        panel = self.panel
        try:
            client = panel._peer(client_address, self.listener)
        except Exception:
            client = ""
        refused = panel._admit(request, client, self.listener)
        if refused is not None:
            panel._events.log(
                "panel_baglanti_reddi",
                "uyarı",
                neden="sinir",
                ayrinti=refused,
                kaynak=str(client)[:64],
            )
            # Kısa, sabit bir 503: sessiz kapatma tanıyı zorlaştırır. Yanıt ayrı,
            # ~1 sn ömürlü iş parçacığından gider (kabul döngüsü beklemez); bu
            # yuvalar da doluysa bağlantı yanıtsız kapatılır.
            if panel._begin_refusal():
                try:
                    threading.Thread(
                        target=self._refuse_busy, args=(request,), name="yerel-panel-ret", daemon=True
                    ).start()
                    return
                except Exception:
                    panel._end_refusal()
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            panel._release(request)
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
            self.panel._end_refusal()
            try:
                request.close()
            except OSError:
                pass

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.panel._release(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Varsayılan uygulama sys.stderr'e yazar; penceresiz exe'de yoktur.
        error = sys.exc_info()[0]
        self.panel._events.log(
            "panel_isleyici_hatasi",
            "kritik",
            hata=(error.__name__ if error is not None else "bilinmiyor"),
        )

    def active_connections(self) -> int:
        return self.panel._connection_count(self.listener)

    def close_connections(self) -> None:
        """Bu dinleyicinin açık istemci soketlerini kapatır, bekleyen işleyicileri uyandırır.

        Linux'ta ``shutdown`` bekleyen ``recv``'i hemen döndürür. Windows'ta
        başka iş parçacığından kapatma bekleyen okumayı uyandırmaz; işleyici
        ``stopping`` bayrağını en geç ``RECV_SLICE_SECONDS`` sonra görüp çıkar.
        """
        self.stopping.set()
        self.panel._close_connections(lambda entry: entry[2] == self.listener)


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
        # 1) İstemci adresi: YALNIZ soketin karşı adresi; etkin kapsama göre
        # (bağlantı kabulündeki denetimin yinelenmesi). Yanıt verilmez.
        client = panel._peer(self.client_address, self.server.listener)
        if not panel._decide(client, self.server.listener).allowed:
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
            if len(hosts) != 1 or hosts[0] not in self.server.allowed_hosts:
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
                _login_page(
                    _LOGIN_MESSAGES.get(code),
                    panel.throttle.wait_seconds(panel._throttle_client(client)),
                ),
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
                page = _panel_page(
                    status, session.csrf_token, panel._take_flash(session_id), panel.scope
                )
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
                # Düğmeye basan kullanıcı isteğinin neden yapılmadığını görür.
                self._redirect("/giris?m=oturum")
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
            self._redirect("/giris?m=oturum")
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
            # Bu bilgisayarın kendi ağ adresi de "yerel" deneme anahtarını paylaşır.
            result = panel.throttle.attempt(
                panel._throttle_client(client),
                lambda: panel._repository.verify_password(password),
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
        if not panel._is_local_client(client):
            panel._note_remote_login(client)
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
            # İlk isteğin sonucu henüz gösterilmediyse o korunur.
            panel._set_flash(session_id, False, "Aynı istek az önce alındı; yinelenmedi.", keep=True)
            self._redirect("/")
            return
        try:
            result = call()
            ok, message = bool(result.ok), str(result.message)
        except Exception as exc:
            panel._events.log("panel_eylem_hatasi", "kritik", hata=type(exc).__name__)
            ok, message = False, "İşlem tamamlanamadı."
        if key is not None and not ok:
            # Reddedilen istek "az önce alındı" sayılmaz; hemen yeniden denenebilir.
            panel._allow_retry(session_id, key)
        if not panel._is_local_client(client):
            # Yerel görünürlük (K8): son uzak eylem; yalnız eylem kodu ve sonuç.
            panel._note_remote_action(client, path.rsplit("/", 1)[-1], ok)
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


@dataclass(frozen=True, slots=True)
class NetworkState:
    """Ağ dinleyicisinin durumu.

    ``code``: ``NETWORK_OFF`` (ağ erişimi istenmiyor ya da etkin değil) ·
    ``NETWORK_LISTENING`` · ``NETWORK_ADDRESS_MISSING`` (seçili adres bu
    bilgisayarda yok) · ``NETWORK_PORT_BUSY`` · ``NETWORK_ERROR`` ·
    ``NETWORK_FIREWALL`` (güvenlik duvarı kuralı kurulana kadar bilerek kapalı).
    ``detail`` kullanıcıya gösterilebilir Türkçe açıklamadır (dinlerken boş).
    """

    code: str
    address: str = ""
    url: str | None = None
    detail: str = ""

    @property
    def listening(self) -> bool:
        return self.code == NETWORK_LISTENING

    @property
    def failed(self) -> bool:
        return self.code not in (NETWORK_OFF, NETWORK_LISTENING)


@dataclass(frozen=True, slots=True)
class RemoteEvent:
    """Bu bilgisayar dışından gelen son giriş ya da eylem (yerel görünürlük, K8).

    ``what`` giriş için ``"giris"``, eylem için eylem kodudur (``"zil"``,
    ``"durdur"``, ``"sustur"``, ``"ertele"``). ``when`` zil bilgisayarının
    yerel saatidir (ISO 8601). Parola, belirteç ya da serbest metin içermez.
    """

    client: str
    what: str
    when: str
    ok: bool = True
    role: str = PANEL_ROLE


def _is_address_missing(error: OSError) -> bool:
    return error.errno == errno.EADDRNOTAVAIL or getattr(error, "winerror", None) == 10049


def _is_port_busy(error: OSError) -> bool:
    return error.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(error, "winerror", None) in (
        10013,
        10048,
    )


class PanelServer:
    """Panelin yaşam döngüsü: ``start`` / ``stop`` yinelenebilir ve istisna fırlatmaz.

    ``throttle`` ve ``sessions`` verilmezse burada kurulur ve öznitelik olarak
    açıktır: uygulama ``throttle.take_sustained_alarm()`` / ``take_global_alarm()``
    / ``take_client_alarm()`` ile giriş uyarılarını izler, parola değişince ``sessions.invalidate_all()``
    çağırır (oturum kuşağı ilerler; doğrulaması süren giriş oturum alamaz).
    ``stop`` bütün oturumları kapatır.

    Ağ erişimi (Faz 11) depodan CANLI okunur: etkin kapsam, izin listesi ve
    bağlanma adresi her bağlantıda yeniden değerlendirilir; ayar değişince
    yerel dinleyicinin döngüsü (en geç ~0,2 sn içinde) ağ dinleyicisini açar ya
    da kapatır ve artık izinli olmayan adreslerin oturumlarını düşürür
    (``apply_access_change`` aynı işi hemen yapar). Deponun bu alanları yoksa
    ya da okunamıyorsa kapsam "yalnız bu bilgisayar"dır.

    Sınama kancaları (üretimde verilmez): ``network_bind`` ağ dinleyicisinin
    gerçek soket adresini değiştirir (``(seçili adres, kapı) -> (adres, kapı)``;
    sınamalar ağ dinleyicisini 127.0.0.1'in boş bir kapısında açar),
    ``peer_resolver`` soketin karşı adresini mantıksal istemci adresine çevirir
    (``(soket adresi, dinleyici) -> adres``), ``address_lister`` bu
    bilgisayarın adreslerini verir.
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
        max_connections_per_client: int = MAX_CONNECTIONS_PER_CLIENT,
        max_network_connections: int | None = None,
        network_bind: Callable[[str, int], tuple[str, int]] | None = None,
        peer_resolver: Callable[[Any, str], str] | None = None,
        address_lister: Callable[[], Any] | None = None,
        network_retry_seconds: float = NETWORK_RETRY_SECONDS,
        network_gate: Callable[[int], str | None] | None = None,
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
        self._max_per_client = max(1, int(max_connections_per_client))
        if max_network_connections is None:
            # Varsayılan: toplamın dörtte üçü (16 → 12); küçük sınırlarda en az 1.
            max_network_connections = max(1, self._max_connections * 3 // 4)
        self._max_network = max(1, min(int(max_network_connections), self._max_connections))
        self._network_bind = network_bind
        self._peer_resolver = peer_resolver
        self._address_lister = (
            address_lister if address_lister is not None else read_local_ipv4_addresses
        )
        self._network_gate = network_gate
        self._network_retry = max(0.0, float(network_retry_seconds))
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._server: _PanelHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._assets: dict[str, bytes] = {}
        self._flash: dict[str, tuple[bool, str]] = {}
        self._recent: dict[tuple[str, str], float] = {}
        # Ortak bağlantı defteri: soket -> (sayım anahtarı, yerel mi, dinleyici).
        self._connection_lock = threading.Lock()
        self._connections: dict[Any, tuple[str, bool, str]] = {}
        self._refusing = 0
        # Ağ dinleyicisi (ayrı kilit: bakım adımı yerel dinleyicinin iş
        # parçacığında koşar ve ``stop`` o iş parçacığını bekler).
        self._net_lock = threading.RLock()
        self._net_server: _PanelHTTPServer | None = None
        self._net_thread: threading.Thread | None = None
        self._net_state = NetworkState(NETWORK_OFF)
        self._net_next_try = 0.0
        self._net_next_check = 0.0
        self._net_failure_pending: str | None = None
        self._access_seen: object = None
        self._stopping = threading.Event()
        # Yerel görünürlük (K8).
        self._last_remote_login: RemoteEvent | None = None
        self._last_remote_action: RemoteEvent | None = None
        self._remote_login_pending: deque[RemoteEvent] = deque(maxlen=MAX_PENDING_REMOTE_LOGINS)
        self._announced: set[str] = set()

    # --- durum -------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return self._server is not None and thread is not None and thread.is_alive()

    @property
    def address(self) -> tuple[str, int] | None:
        """Yerel dinleyicinin ``(adres, kapı)`` çifti; çalışmıyorsa ``None``."""
        server = self._server
        if server is None:
            return None
        return str(server.server_address[0]), int(server.server_address[1])

    @property
    def url(self) -> str | None:
        """Bu bilgisayardan kullanılan panel adresi (yerel dinleyici; 127.0.0.1 ve kapı)."""
        address = self.address
        return f"http://{address[0]}:{address[1]}" if address is not None else None

    @property
    def network_state(self) -> NetworkState:
        """Ağ dinleyicisinin o anki durumu (istisna fırlatmaz)."""
        return self._net_state

    @property
    def network_url(self) -> str | None:
        """Ağdaki cihazların kullanacağı adres; ağ dinleyicisi açık değilse ``None``."""
        return self._net_state.url if self._net_state.listening else None

    @property
    def urls(self) -> tuple[str, ...]:
        """Panelin açık olduğu bütün adresler: önce ağ adresi (varsa), sonra yerel."""
        return tuple(item for item in (self.network_url, self.url) if item)

    @property
    def scope(self) -> str:
        """O anda uygulanan erişim kapsamı (``remote_access.SCOPE_*``)."""
        return self._access()[0]

    @property
    def active_connections(self) -> int:
        with self._connection_lock:
            return len(self._connections)

    @property
    def last_remote_login(self) -> RemoteEvent | None:
        return self._last_remote_login

    @property
    def last_remote_action(self) -> RemoteEvent | None:
        return self._last_remote_action

    def take_remote_login(self) -> RemoteEvent | None:
        """Bir adresin bu çalışmadaki İLK uzak girişi olduysa onu bir kez döndürür.

        Aynı anda birden çok adres ilk kez girdiyse kayıtlar sırayla (en eski
        önce) döner: her çağrı bir kayıt verir, bitince ``None``.
        """
        with self._state_lock:
            return self._remote_login_pending.popleft() if self._remote_login_pending else None

    def take_network_failure(self) -> str | None:
        """Ağ dinleyicisi yeni açılamadıysa (ya da düştüyse) açıklamayı bir kez döndürür."""
        # Ağ dinleyicisi açılırken kilit saniyelerce dolu olabilir; bunu soran
        # ana pencere beklemez, bir sonraki turda yeniden sorar.
        if not self._net_lock.acquire(blocking=False):
            return None
        try:
            detail, self._net_failure_pending = self._net_failure_pending, None
            return detail
        finally:
            self._net_lock.release()

    # --- erişim kararı -------------------------------------------------------

    def _access(self) -> tuple[str, tuple[str, ...], str]:
        """``(etkin kapsam, izin listesi, bağlanma adresi)``; şüphede yalnız bu bilgisayar."""
        try:
            repository = self._repository
            scope = repository.effective_scope
            settings = repository.settings
            if scope not in (SCOPE_LIST, SCOPE_NETWORK):
                return SCOPE_LOCAL, (), ""
            address = validate_bind_address(settings.bind_address)
            return scope, tuple(settings.allowlist), address
        except Exception:
            return SCOPE_LOCAL, (), ""

    def _peer(self, client_address: Any, listener: str) -> str:
        """Bağlantının istemci adresi: YALNIZ soketin karşı adresi (başlıklar değil)."""
        if self._peer_resolver is not None:
            return str(self._peer_resolver(client_address, listener))
        return str(client_address[0])

    def _decide(self, client: str, listener: str) -> ClientDecision:
        scope, allowlist, own = self._access()
        decision = decide_client(scope, allowlist, client, own_address=own)
        if not decision.allowed:
            return decision
        loopback = is_loopback_client(client)
        # Yerel dinleyiciye yalnız geri döngüden, ağ dinleyicisine yalnız ağdan
        # gelinir; tersi yönlendirme hatası ya da sahte adrestir.
        if (listener == LISTENER_LOCAL) != loopback:
            return ClientDecision(False, "dinleyici")
        return decision

    def _is_local_client(self, client: str) -> bool:
        if is_loopback_client(client):
            return True
        own = self._access()[2]
        return bool(own) and client == own

    def _throttle_client(self, client: str) -> str:
        """Deneme sayacında bu bilgisayarın kendi ağ adresi de "yerel" anahtarıdır."""
        return LOOPBACK_HOST if self._is_local_client(client) else client

    # --- bağlantı defteri ----------------------------------------------------

    def _admit(self, request: Any, client: str, listener: str) -> str | None:
        """Bağlantıya yuva ayırır; sınır aşıldıysa kısa neden kodu döndürür."""
        local = self._is_local_client(client)
        key = LOOPBACK_HOST if local else client
        with self._connection_lock:
            if len(self._connections) >= self._max_connections:
                return "toplam"
            if not local:
                remote = [entry for entry in self._connections.values() if not entry[1]]
                if len(remote) >= self._max_network:
                    return "ag_toplami"
                if sum(1 for entry in remote if entry[0] == key) >= self._max_per_client:
                    return "adres_basi"
            self._connections[request] = (key, local, listener)
            return None

    def _release(self, request: Any) -> None:
        with self._connection_lock:
            self._connections.pop(request, None)

    def _connection_count(self, listener: str) -> int:
        with self._connection_lock:
            return sum(1 for entry in self._connections.values() if entry[2] == listener)

    def _begin_refusal(self) -> bool:
        with self._connection_lock:
            if self._refusing >= MAX_REFUSAL_THREADS:
                return False
            self._refusing += 1
            return True

    def _end_refusal(self) -> None:
        with self._connection_lock:
            self._refusing -= 1

    def _close_connections(self, predicate: Callable[[tuple[str, bool, str]], bool]) -> int:
        with self._connection_lock:
            doomed = [item for item, entry in self._connections.items() if predicate(entry)]
        for connection in doomed:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass
        return len(doomed)

    # --- yaşam döngüsü -----------------------------------------------------

    def start(self) -> bool:
        """Sunucuyu başlatır; başarısızlıkta ``False`` döner ve ``last_error`` dolar.

        Dönüş değeri YEREL dinleyiciye aittir. Ağ dinleyicisi (istenmişse) aynı
        çağrıda denenir; açılamazsa yerel panel çalışmaya devam eder, durum
        ``network_state`` ile okunur ve aralıklarla yeniden denenir.
        """
        with self._lock:
            if self._server is not None:
                return True
            self.last_error = None
            port = self._port
            if self._host != LOOPBACK_HOST:
                return self._fail("Panelin yerel dinleyicisi yalnız 127.0.0.1 olabilir.", "adres")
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
                if _is_port_busy(exc):
                    return self._fail(f"Kapı {port} kullanımda.", "kapi_kullanimda")
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "soket")
            except Exception as exc:
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "bilinmiyor")
            bound = int(server.server_address[1])
            server.allowed_hosts = frozenset({f"{LOOPBACK_HOST}:{bound}", f"localhost:{bound}"})
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="yerel-panel",
                daemon=True,
            )
            self._stopping.clear()
            with self._net_lock:
                self._net_state = NetworkState(NETWORK_OFF)
                self._net_next_try = 0.0
                self._net_failure_pending = None
            self._server = server
            # Ağ dinleyicisi yerel dinleyici hizmete girmeden önce denenir:
            # ``start`` döndüğünde ağ durumu bellidir.
            self._sync_network(force=True)
            self._access_seen = self._access()
            try:
                thread.start()
            except Exception as exc:
                self._server = None
                self._close_network("")
                try:
                    server.server_close()
                except OSError:
                    pass
                return self._fail(f"Panel başlatılamadı ({type(exc).__name__}).", "is_parcacigi")
            self._thread = thread
            self._events.write("panel_baslatildi", kapi=bound)
            return True

    def _fail(self, message: str, reason: str) -> bool:
        self.last_error = message
        self._events.write("panel_baslatilamadi", "kritik", neden=reason)
        return False

    @staticmethod
    def _shutdown_listener(
        server: _PanelHTTPServer, thread: threading.Thread | None, deadline: float
    ) -> None:
        server.stopping.set()
        try:
            if thread is not None and thread.is_alive():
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
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, deadline - time.monotonic()))

    def stop(self) -> None:
        """Sunucuyu durdurur; en çok ~3 sn sürer, asılı istemci olsa da döner."""
        with self._lock:
            server, thread = self._server, self._thread
            self._server = None
            self._thread = None
            if server is None:
                return
            deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
            # Önce bayraklar: bakım adımı yeni ağ dinleyicisi açmaz, bekleyen
            # işleyiciler bir sonraki okuma diliminde çıkar ve durdurma sırasında
            # tamamlanan giriş oturum alamaz (kuşak).
            self._stopping.set()
            server.stopping.set()
            net_server = self._net_server
            if net_server is not None:
                net_server.stopping.set()
            self._shutdown_listener(server, thread, deadline)
            self._close_network("", deadline=deadline)
            self.sessions.invalidate_all()
            with self._state_lock:
                self._flash.clear()
                self._recent.clear()
                self._remote_login_pending.clear()
                self._announced.clear()
            self._events.write("panel_durduruldu")

    # --- ağ dinleyicisi (K3) -------------------------------------------------

    def _close_network(self, detail: str, *, code: str = NETWORK_OFF, deadline: float | None = None) -> None:
        """Ağ dinleyicisini kapatır ve durumu ``code`` yapar (yinelenebilir)."""
        with self._net_lock:
            server, thread = self._net_server, self._net_thread
            self._net_server = None
            self._net_thread = None
            address = self._net_state.address if code != NETWORK_OFF else ""
            if server is not None:
                limit = (
                    deadline if deadline is not None else time.monotonic() + STOP_TIMEOUT_SECONDS
                )
                self._shutdown_listener(server, thread, limit)
                self._events.write("panel_durduruldu", dinleyici=LISTENER_NETWORK)
            # Durum, kapı gerçekten kapandıktan SONRA değişir: "kapalı" görünen
            # dinleyici bağlantı kabul etmiyor demektir.
            self._net_state = NetworkState(code, address, None, detail)

    def _network_failed(self, code: str, address: str, detail: str, reason: str) -> None:
        """Ağ dinleyicisinin açılamadığını kaydeder; yalnız durum DEĞİŞİNCE bildirir."""
        previous = self._net_state
        self._net_state = NetworkState(code, address, None, detail)
        self._net_next_try = time.monotonic() + self._network_retry
        if previous.code != code or previous.address != address:
            self._net_failure_pending = detail
            # ``neden`` var olan sabit kodlardandır; ayrıntı ayrı alandadır.
            # Adres yokluğunda ``neden`` de ``adres_yok``tur (soket hatası değildir);
            # denetim izi ve ekran, ayrıntıyla aynı nedeni ikinci kez yazmaz.
            self._events.write(
                "panel_baslatilamadi", "kritik", neden=reason, dinleyici=LISTENER_NETWORK, ayrinti=code
            )

    def _sync_network(self, *, force: bool = False) -> None:
        """Ağ dinleyicisini ayarla eşitler: aç, kapat, yeniden dene ya da adresi denetle.

        Asla ``0.0.0.0``'a bağlanmaz: bağlanılan adres her zaman depodaki
        doğrulanmış tek adrestir. İstisna fırlatmaz.
        """
        with self._net_lock:
            if self._stopping.is_set() or self._server is None:
                return
            scope, _, address = self._access()
            try:
                enabled = bool(self._repository.panel_enabled)
            except Exception:
                enabled = False
            wanted = enabled and scope != SCOPE_LOCAL and bool(address)
            current = self._net_server
            if current is not None and (not wanted or current.logical_host != address):
                self._close_network("")
                current = None
            if not wanted:
                if self._net_state.code != NETWORK_OFF:
                    self._net_state = NetworkState(NETWORK_OFF)
                return
            now = time.monotonic()
            blocked = self._gate_detail()
            if blocked:
                # Güvenlik duvarı kuralı yok ya da uygun değil: dinleyici açılmaz,
                # açıksa kapatılır. Böylece Windows'un kendi "erişime izin ver"
                # penceresi ve onun yazacağı geniş ya da engelleyen kurallar oluşmaz.
                if current is not None:
                    self._close_network("")
                previous = self._net_state
                self._net_state = NetworkState(NETWORK_FIREWALL, address, None, blocked)
                self._net_next_try = now + self._network_retry
                if previous.code != NETWORK_FIREWALL:
                    self._events.write(
                        "panel_baslatilamadi",
                        "uyarı",
                        neden="guvenlik_duvari",
                        dinleyici=LISTENER_NETWORK,
                    )
                return
            if current is not None:
                if force or now >= self._net_next_check:
                    self._net_next_check = now + self._network_retry
                    if not self._address_present(address):
                        self._close_network("")
                        self._network_failed(
                            NETWORK_ADDRESS_MISSING,
                            address,
                            self._missing_text(address),
                            NETWORK_ADDRESS_MISSING,
                        )
                return
            if not force and now < self._net_next_try:
                return
            if not self._address_present(address):
                # Adresin yokluğu kesin: bağlanma denenmez (durum değişmediyse
                # yeni bildirim de üretilmez), bir sonraki aralıkta yeniden bakılır.
                self._network_failed(
                    NETWORK_ADDRESS_MISSING, address, self._missing_text(address), NETWORK_ADDRESS_MISSING
                )
                return
            self._open_network(address)

    def set_network_gate(self, gate: Callable[[int], str | None] | None) -> None:
        """Ağ dinleyicisi kapısını bağlar (``start`` öncesinde, denetleyici çağırır).

        ``gate(kapı)`` ``None`` dönerse ağ dinleyicisi açılabilir; metin dönerse
        açılmaz ve metin durum ayrıntısı olur (``NETWORK_FIREWALL``). Kapı
        verilmemişse (sınamalar, Windows dışı) engel yoktur.
        """
        self._network_gate = gate

    def _gate_detail(self) -> str | None:
        gate = self._network_gate
        local = self._server
        if gate is None or local is None:
            return None
        try:
            detail = gate(int(local.server_address[1]))
        except Exception:
            return None
        return str(detail) if detail else None

    def _address_present(self, address: str) -> bool:
        """Seçili adres hâlâ bu bilgisayarda mı? Okunamıyorsa "var" sayılır.

        ``address_lister`` ``None`` döndürür ya da istisna fırlatırsa durum
        "bilinmiyor"dur ve çalışan dinleyici kapatılmaz. BOŞ liste ise "tablo
        okundu, okul ağı adresi yok" demektir (tek ağ kartlı bilgisayarda kablo
        çekildi, Wi-Fi koptu): adres YOK sayılır.
        """
        try:
            listed = self._address_lister()
            if listed is None:
                return True
            addresses = tuple(str(item) for item in listed)
        except Exception:
            return True
        return address in addresses

    @staticmethod
    def _missing_text(address: str) -> str:
        return (
            f"Seçili ağ adresi ({address}) bu bilgisayarda bulunamadı. Panel yalnız bu "
            "bilgisayardan açılıyor; adres geri gelince kendiliğinden yeniden denenir. "
            "Adres kalıcı olarak değiştiyse Yönetim merkezi › Yerel panel bölümünden yeni "
            "adresi seçin."
        )

    def _open_network(self, address: str) -> None:
        local = self._server
        if local is None:
            return
        port = int(local.server_address[1])
        target: tuple[str, int] = (address, port)
        try:
            if self._network_bind is not None:
                # Sınama kancası; ``OSError`` gerçek bağlanma hatası gibi sınıflanır.
                target = self._network_bind(address, port)
            if str(target[0]) in ("", "0.0.0.0", "::"):
                # İkinci engel: joker adres hiçbir yoldan dinlenmez.
                self._network_failed(
                    NETWORK_ERROR, address, "Ağ dinleyicisi açılamadı.", "soket"
                )
                return
            server = _PanelHTTPServer(
                (str(target[0]), int(target[1])),
                self,
                listener=LISTENER_NETWORK,
                logical_host=address,
            )
        except OSError as exc:
            if _is_address_missing(exc):
                self._network_failed(
                    NETWORK_ADDRESS_MISSING, address, self._missing_text(address), NETWORK_ADDRESS_MISSING
                )
            elif _is_port_busy(exc):
                self._network_failed(
                    NETWORK_PORT_BUSY,
                    address,
                    f"Ağ adresinde ({address}) kapı {port} kullanımda; ağ paneli açılamadı. "
                    "Panel yalnız bu bilgisayardan açılıyor. Kapı numarasını değiştirin.",
                    "kapi_kullanimda",
                )
            else:
                self._network_failed(
                    NETWORK_ERROR,
                    address,
                    f"Ağ paneli açılamadı ({type(exc).__name__}). Panel yalnız bu "
                    "bilgisayardan açılıyor.",
                    "soket",
                )
            return
        except Exception as exc:
            self._network_failed(
                NETWORK_ERROR,
                address,
                f"Ağ paneli açılamadı ({type(exc).__name__}). Panel yalnız bu bilgisayardan açılıyor.",
                "bilinmiyor",
            )
            return
        bound = int(server.server_address[1])
        server.allowed_hosts = frozenset({f"{address}:{bound}"})
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="yerel-panel-ag",
            daemon=True,
        )
        try:
            thread.start()
        except Exception:
            try:
                server.server_close()
            except OSError:
                pass
            self._network_failed(NETWORK_ERROR, address, "Ağ dinleyicisi açılamadı.", "is_parcacigi")
            return
        self._net_server = server
        self._net_thread = thread
        self._net_state = NetworkState(NETWORK_LISTENING, address, f"http://{address}:{bound}", "")
        self._net_next_check = time.monotonic() + self._network_retry
        self._net_failure_pending = None
        self._events.write("panel_baslatildi", kapi=bound, dinleyici=LISTENER_NETWORK)

    def _prune_access(self) -> int:
        """Artık izinli olmayan adreslerin oturumlarını ve bağlantılarını kapatır."""

        def refused(client: str) -> bool:
            listener = LISTENER_LOCAL if is_loopback_client(client) else LISTENER_NETWORK
            return not self._decide(client, listener).allowed

        try:
            closed = self.sessions.remove_where(lambda session: refused(session.client))
        except Exception:
            closed = self.sessions.invalidate_all()
        scope, allowlist, own = self._access()

        def stale(entry: tuple[str, bool, str]) -> bool:
            return not entry[1] and not decide_client(scope, allowlist, entry[0], own_address=own).allowed

        self._close_connections(stale)
        return closed

    def apply_access_change(self) -> int:
        """Kapsam / izin listesi / bağlanma adresi değişikliğini HEMEN uygular.

        Ağ dinleyicisini yeni ayara göre açar ya da kapatır, artık izinli
        olmayan adreslerin oturumlarını ve açık bağlantılarını kapatır; kapatılan
        oturum sayısını döndürür. İstisna fırlatmaz. Çağrılmasa da yerel
        dinleyicinin döngüsü aynı işi en geç ~0,2 sn içinde yapar.
        """
        try:
            with self._net_lock:
                self._access_seen = self._access()
                self._sync_network(force=True)
                return self._prune_access()
        except Exception as exc:
            self._events.log("panel_isleyici_hatasi", "kritik", hata=type(exc).__name__)
            return 0

    def retry_network(self) -> NetworkState:
        """Ağ dinleyicisini beklemeden yeniden dener (yerel yönetici düğmesi)."""
        try:
            self._sync_network(force=True)
        except Exception:
            pass
        return self._net_state

    def _maintain(self) -> None:
        """Yerel dinleyicinin döngüsünden (~0,2 sn'de bir) çağrılan bakım adımı."""
        try:
            access = self._access()
            if access != self._access_seen:
                self.apply_access_change()
            else:
                self._sync_network()
        except Exception as exc:
            self._events.log("panel_isleyici_hatasi", "kritik", hata=type(exc).__name__)

    # --- yerel görünürlük (K8) ------------------------------------------------

    @staticmethod
    def _now_text() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _note_remote_login(self, client: str) -> None:
        event = RemoteEvent(client, "giris", self._now_text())
        with self._state_lock:
            self._last_remote_login = event
            if client not in self._announced:
                if len(self._announced) >= MAX_ANNOUNCED_CLIENTS:
                    self._announced.clear()
                self._announced.add(client)
                self._remote_login_pending.append(event)

    def _note_remote_action(self, client: str, what: str, ok: bool) -> None:
        event = RemoteEvent(client, what, self._now_text(), bool(ok))
        with self._state_lock:
            self._last_remote_action = event

    # --- işleyicinin kullandığı küçük durum ---------------------------------

    def _set_flash(self, session_id: str, ok: bool, message: str, *, keep: bool = False) -> None:
        with self._state_lock:
            if keep and _key(session_id) in self._flash:
                return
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

    def _allow_retry(self, session_id: str, action: str) -> None:
        with self._state_lock:
            self._recent.pop((_key(session_id), action), None)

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


_SELF_TEST_LAN = "192.168.1.10"
_SELF_TEST_ALLOWED_PEER = "192.168.1.25"
_SELF_TEST_OTHER_PEER = "192.168.1.26"
# Belgelerde örnek olarak ayrılmış genel adres (TEST-NET-3); hiçbir cihaza ait değildir.
_SELF_TEST_PUBLIC_PEER = "203.0.113.7"


def _self_test_network(
    server: "PanelServer", repository: RemoteAccessRepository, peer: list[str]
) -> str | None:
    """Öz-testin ağ kipi yarısı: kabul kararını GERİ DÖNGÜDE, enjekte karşı adresle sınar.

    Ağ dinleyicisi sınama kancasıyla 127.0.0.1'in boş bir kapısında açılır
    (127.0.0.1 dışında hiçbir adres dinlenmez); bağlantının "karşı adresi"
    ``peer[0]`` olarak bildirilir. Sorun yoksa ``None``, varsa kısa açıklama.
    """

    def answer(peer_address: str) -> bytes:
        state = server.network_state
        if not state.listening or not state.url:
            return b""
        port = int(state.url.rsplit(":", 1)[1])
        peer[0] = peer_address
        try:
            return _raw_request(port, f"{_SELF_TEST_LAN}:{port}")
        except OSError:
            # Kabul edilmeyen bağlantı yanıtsız kapatılır (sıfırlama dâhil).
            return b""

    def accepted(peer_address: str) -> bool:
        return answer(peer_address).startswith(b"HTTP/1.0 200 ")

    repository.configure_network(
        SCOPE_NETWORK, bind_address=_SELF_TEST_LAN, consent_version=RISK_TEXT_VERSION
    )
    server.apply_access_change()
    if not server.network_state.listening:
        return "Ağ dinleyicisi açılmadı."
    if not accepted(_SELF_TEST_ALLOWED_PEER):
        return "Yerel ağ kipinde okul ağındaki adres kabul edilmedi."
    if accepted(_SELF_TEST_PUBLIC_PEER):
        return "Yerel ağ kipinde okul ağı dışındaki adres reddedilmedi."
    repository.configure_network(SCOPE_LIST, allowlist=(_SELF_TEST_ALLOWED_PEER,))
    server.apply_access_change()
    if not accepted(_SELF_TEST_ALLOWED_PEER):
        return "Liste kipinde listedeki adres kabul edilmedi."
    if accepted(_SELF_TEST_OTHER_PEER):
        return "Liste kipinde liste dışındaki adres reddedilmedi."
    if accepted(_SELF_TEST_PUBLIC_PEER):
        return "Liste kipinde okul ağı dışındaki adres reddedilmedi."
    repository.configure_network(SCOPE_LOCAL)
    server.apply_access_change()
    if server.network_state.listening:
        return "Kapsam yalnız bu bilgisayara dönünce ağ dinleyicisi kapanmadı."
    return None


def self_test() -> tuple[bool, str]:
    """Paketli uygulamada sunucunun gerçekten çalıştığını sınar (``--panel-kontrol``).

    Geçici veri diziniyle 127.0.0.1 üzerinde boş bir kapıda sunucu açar; gerçek
    geri döngü isteğiyle ``/giris`` için 200, yanlış ``Host`` için 421 bekler,
    ağ kipindeki kabul kararını (yerel ağ / liste / ağ dışı) enjekte karşı
    adresle yine geri döngüde sınar ve durdurduktan sonra kapının kapandığını
    doğrular. 127.0.0.1 dışında hiçbir adres dinlenmez. İstisna fırlatmaz.
    """
    logger = logging.Logger("okul-zili-panel-kontrol")
    logger.addHandler(logging.NullHandler())
    server: PanelServer | None = None
    peer = [_SELF_TEST_ALLOWED_PEER]
    try:
        with tempfile.TemporaryDirectory(prefix="okul-zili-panel-") as directory:
            repository = RemoteAccessRepository.for_data_dir(Path(directory))
            repository.set_password(generate_password())
            repository.set_enabled(True)
            # Oturum açılmadığı için hizmet katmanı hiç çağrılmaz.
            server = PanelServer(
                None,
                repository,
                logger,
                port=0,
                network_bind=lambda address, port: (LOOPBACK_HOST, 0),
                peer_resolver=lambda address, listener: (
                    peer[0] if listener == LISTENER_NETWORK else str(address[0])
                ),
                address_lister=lambda: (_SELF_TEST_LAN,),
                network_retry_seconds=0.0,
            )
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
            network_problem = _self_test_network(server, repository, peer)
            if network_problem is not None:
                return False, f"Ağ kipi öz-testi başarısız: {network_problem}"
            server.stop()
            try:
                _loopback_connect(port, 1.0).close()
            except OSError:
                return True, f"Panel öz-testi başarılı (127.0.0.1:{port}; ağ kipi kabul kararı dâhil)."
            return False, "Panel durdurulduktan sonra kapı açık kaldı."
    except Exception as exc:
        return False, f"Panel öz-testi başarısız ({type(exc).__name__})."
    finally:
        if server is not None:
            server.stop()
