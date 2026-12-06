"""Yerel panelin yaşam döngüsü denetleyicisi (Faz 10–11, Tk'siz).

Uygulama ile ``remote_panel`` sunucusu arasındaki tek bağlantı noktasıdır:

* Bu modül ağ modülü içe AKTARMAZ. ``remote_panel`` (ve onunla birlikte
  ``http.server`` / ``socketserver``) yalnız panel gerçekten başlatılırken,
  ``_default_server_factory`` içinde tembel olarak yüklenir; panel kapalıyken
  süreçte sunucu kodu bulunmaz.
* Kapalı-varsayılan: ayar dosyası yoksa, okunamıyorsa, parola tanımsızsa ya
  da ayar kapalıysa sunucu hiç kurulmaz.
* Hiçbir yöntem zil motorunu etkileyemez: başlatma/durdurma yolları istisna
  sızdırmaz; kapı çakışması ya da sunucu hatası yalnız bir durum satırı ve
  bildirimdir. Ayar değiştiren yöntemler (``set_enabled`` / ``set_password``
  / ``set_port``) yalnız doğrulama ve yazım hatasını (``ValueError`` /
  ``RemoteAccessError``) çağırana iletir; onları yalnız yerel yönetici
  penceresi çağırır.
* Tk'ye dokunmaz; her iş parçacığından çağrılabilir (tek kilit).
* Faz 11: erişim kapsamı, izin listesi, bağlanma adresi ve risk onayı da
  buradan değiştirilir (``set_scope`` / ``set_allowlist`` /
  ``set_bind_address`` / ``record_consent`` / ``configure_network``). Ağ
  dinleyicisi açılamazsa yerel panel çalışmaya devam eder; durum
  ``PanelState.network_code`` ve ``take_network_failure`` ile okunur. Seçili
  adres kaybolursa sunucu ağ dinleyicisini kapatır ve aralıklarla yeniden
  dener; hiçbir yolda ``0.0.0.0`` dinlenmez.
* Günlüğe parola, belirteç ya da serbest metin yazılmaz.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Iterable, NamedTuple

from . import firewall
from .event_log import log_event
from .remote_access import (
    LOOPBACK_HOST,
    MAX_ALLOWLIST_ENTRIES,
    RISK_CONSENT_LABEL,
    RISK_INTRO,
    RISK_ITEMS,
    RISK_TEXT_VERSION,
    RISK_TITLE,
    SCOPE_FALLBACK_MESSAGES,
    SCOPE_LABELS,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    LocalInterface,
    RemoteAccessRepository,
    generate_password,
    local_ipv4_interfaces,
    normalize_allowlist,
    parse_allowlist,
)
from .scheduler import SchedulerNotice


CODE_RUNNING = "calisiyor"
CODE_DISABLED = "kapali"
CODE_UNREADABLE = "ayar_okunamadi"
CODE_REJECTED = "ayar_reddedildi"
CODE_NO_PASSWORD = "parola_yok"
CODE_START_FAILED = "baslatilamadi"

# remote_access okunamayan dosya için bu sabit önekle not üretir; biçimi doğru
# ama bu sürümde kabul edilmeyen içerik ("yumuşak" durum) başka cümleyle gelir.
# Eşleşme tests/test_app_panel.py içinde gerçek depoyla sınanır.
_UNREADABLE_PREFIX = "Panel ayar dosyası okunamadı"

# Giriş uyarıları (K6). Kim kilitlenir, kim kilitlenmez açıkça yazılır: ağ kilidi
# yalnız panele bu çalışmada doğru parolayla GİRMEMİŞ ağ cihazlarını kapatır;
# zil bilgisayarının kendisi ve daha önce giriş yapmış cihazlar etkilenmez.
_ALARM_TAIL = (
    " Zil motoru etkilenmedi. Denemeler sizden kaynaklanmıyorsa paneli Yönetim "
    "merkezinden kapatın ve panel parolasını değiştirin; beklemeyi kaldırmak için "
    "Yönetim merkezi › Yerel panel › “Giriş kilidini sıfırla” düğmesini kullanın."
)
GLOBAL_ALARM_MESSAGE = (
    "Panele ağdan kısa sürede çok sayıda hatalı giriş denemesi yapıldı. Panele daha "
    "önce doğru parolayla girmemiş ağ cihazlarının girişi 5 dakika kilitlendi; bu "
    "bilgisayar ve daha önce giriş yapmış cihazlar etkilenmez." + _ALARM_TAIL
)
# Tek adresten süren hatalı denemeler ağ kilidini kuramaz; yalnız o adresin
# beklemesi uzar. Bu yüzden ayrı eşik ve ayrı ileti vardır.
CLIENT_ALARM_MESSAGE = (
    "Panele tek bir cihazdan art arda hatalı parola giriliyor; o cihazın bekleme "
    "süresi her hatada uzuyor (en çok 5 dakika). Başka cihazlardan giriş "
    "etkilenmez." + _ALARM_TAIL
)
# Uzun pencere (son 24 saat), AĞ KİLİDİ: birden çok ağ cihazına dağılmış denemeler.
SUSTAINED_ALARM_MESSAGE = (
    "Panele son 24 saatte birden çok ağ cihazından çok sayıda hatalı giriş denemesi "
    "yapıldı. Bundan sonra, panele daha önce doğru parolayla girmemiş bir ağ "
    "cihazının her hatalı denemesi bu tür cihazların girişini 5 dakika kilitler; "
    "bu bilgisayar ve daha önce giriş yapmış cihazlar etkilenmez." + _ALARM_TAIL
)
# Uzun pencere (son 24 saat), ADRESİN KENDİ KİLİDİ: tek cihaz sınırı tek başına aştı.
SUSTAINED_CLIENT_ALARM_MESSAGE = (
    "Panele tek bir cihazdan son 24 saatte çok sayıda hatalı giriş denemesi yapıldı. "
    "O cihazın bundan sonraki her hatalı denemesi yalnız o cihazı 5 dakika kilitler; "
    "başka cihazlardan giriş etkilenmez." + _ALARM_TAIL
)
ALARM_GLOBAL = "genel"
ALARM_CLIENT = "adres"
ALARM_SUSTAINED = "surekli"
ALARM_SUSTAINED_CLIENT = "surekli_adres"
ALARM_MESSAGES: dict[str, str] = {
    ALARM_GLOBAL: GLOBAL_ALARM_MESSAGE,
    ALARM_CLIENT: CLIENT_ALARM_MESSAGE,
    ALARM_SUSTAINED: SUSTAINED_ALARM_MESSAGE,
    ALARM_SUSTAINED_CLIENT: SUSTAINED_CLIENT_ALARM_MESSAGE,
}

# Ağ dinleyicisinin durum kodları (``PanelState.network_code``); sunucudaki
# ``remote_panel.NETWORK_*`` sabitleriyle aynıdır (o modül burada içe aktarılmaz).
NETWORK_OFF = "kapali"
NETWORK_LISTENING = "dinliyor"
NETWORK_ADDRESS_MISSING = "adres_yok"
NETWORK_PORT_BUSY = "kapi_kullanimda"
NETWORK_ERROR = "hata"
# Güvenlik duvarı kuralı kurulana/düzeltilene kadar ağ dinleyicisi bilerek kapalı (K7).
NETWORK_FIREWALL = "duvar_kurali"
# Ağ kapsamı isteniyor ama koşulları sağlanmıyor (onay/adres/liste): yalnız bu bilgisayar.
NETWORK_NOT_EFFECTIVE = "etkin_degil"

_SCOPE_DETAILS: dict[str, str] = {
    SCOPE_LIST: "yalnız izin listesindeki adreslerden erişilir",
}
_SCOPE_DETAIL_DEFAULT = "okul ağındaki cihazlardan erişilir"

REMOTE_LOGIN_MESSAGE = (
    "Panele ağdaki bir cihazdan giriş yapıldı: {adres} (saat {saat}). Bu giriş "
    "bilginiz dışındaysa paneli Yönetim merkezinden kapatın ve panel parolasını "
    "değiştirin."
)
NETWORK_FAILURE_PREFIX = "Ağ paneli açılamadı. "


def remote_login_message(event: object) -> str:
    """İlk uzak giriş bildiriminin metni (``take_remote_login`` sonucu için)."""
    client = str(getattr(event, "client", "") or "bilinmeyen adres")
    when = str(getattr(event, "when", "") or "")
    clock = when[11:16] if len(when) >= 16 else "bilinmiyor"
    return REMOTE_LOGIN_MESSAGE.format(adres=client, saat=clock)


# --- Ayar penceresinin Tk'siz yardımcıları (Faz 11 bağlama) ------------------
# dialogs.py ayar deposunu (remote_access) doğrudan içe aktarmaz; kapsam
# seçenekleri, risk bilgilendirmesi ve liste denetimi buradan geçer.

SCOPE_OPTIONS: tuple[tuple[str, str, str], ...] = (
    (
        SCOPE_LOCAL,
        SCOPE_LABELS[SCOPE_LOCAL],
        "Panel yalnız zil bilgisayarının kendi tarayıcısından açılır. En güvenli seçenek.",
    ),
    (
        SCOPE_LIST,
        SCOPE_LABELS[SCOPE_LIST],
        "Yalnız aşağıya adresini yazdığınız bilgisayarlar (ör. müdür yardımcısı odası) "
        "panele ulaşır. Parola yine gerekir.",
    ),
    (
        SCOPE_NETWORK,
        SCOPE_LABELS[SCOPE_NETWORK],
        "Okul ağına bağlı her cihaz giriş sayfasını görür; panele girmek için parola "
        "yine gerekir.",
    ),
)
ALLOWLIST_HINT = (
    "Her satıra bir adres ya da alt ağ yazın. Örnek: 192.168.1.25 (tek bilgisayar) "
    f"ya da 192.168.1.0/24 (o ağdaki bütün cihazlar). En çok {MAX_ALLOWLIST_ENTRIES} satır."
)
ALLOWLIST_TITLE = "İzin listesi (yalnız “Yalnız listedeki adresler” seçiliyken uygulanır)"
ALLOWLIST_IGNORED_NOTICE = (
    "“Yerel ağdaki tüm cihazlar” seçiliyken izin listesi uygulanmaz: okul ağındaki her "
    "cihaz giriş sayfasına ulaşır. Erişimi belirli bilgisayarlarla sınırlamak için "
    "“Yalnız listedeki adresler”i seçin."
)
PASSWORD_REQUIRED_HINT = (
    "Paneli açmak için önce panel parolası belirleyin: bu pencerede aşağıdaki "
    "“Panel parolası” satırında “Parola belirle” düğmesine basın."
)
_ALLOWLIST_SPLIT = re.compile(r"[\s,;]+")


@dataclass(frozen=True, slots=True)
class RiskNotice:
    """Risk bilgilendirmesinin gösterilecek hâli (tek kaynak: ``remote_access``)."""

    version: int
    title: str
    intro: str
    items: tuple[str, ...]
    consent_label: str

    @property
    def text(self) -> str:
        lines = [self.title, "", self.intro, ""]
        lines.extend(f"{index}. {item}" for index, item in enumerate(self.items, start=1))
        return "\n".join(lines)


def risk_notice() -> RiskNotice:
    """Geçerli risk bilgilendirmesi (başlık, giriş, dokuz madde, onay cümlesi, sürüm)."""
    return RiskNotice(
        RISK_TEXT_VERSION, RISK_TITLE, RISK_INTRO, tuple(RISK_ITEMS), RISK_CONSENT_LABEL
    )


@dataclass(frozen=True, slots=True)
class AllowlistCheck:
    """İzin listesi metninin satır bazlı denetimi.

    ``errors`` ``(satır numarası, Türkçe ileti)`` çiftleridir; satır numarası
    0 ise ileti listenin bütününe aittir (ör. satır sayısı sınırı).
    """

    entries: tuple[str, ...]
    errors: tuple[tuple[int, str], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def message(self) -> str:
        return "\n".join(
            f"Satır {line}: {text}" if line else text for line, text in self.errors
        )


def check_allowlist(text: object) -> AllowlistCheck:
    """Yöneticinin yazdığı listeyi satır satır doğrular; istisna fırlatmaz."""
    if not isinstance(text, str):
        return AllowlistCheck((), ((0, "İzin listesi metin olmalıdır."),))
    errors: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for part in _ALLOWLIST_SPLIT.split(line):
            if not part:
                continue
            try:
                # Katı kip: "192.168.1.25/24" gibi tek adres + alt ağ karışımı
                # sessizce bütün alt ağa genişlemez, yöneticiye sorulur.
                normalize_allowlist([part], strict=True)
            except ValueError as exc:
                errors.append((number, str(exc)))
    if errors:
        return AllowlistCheck((), tuple(errors))
    try:
        return AllowlistCheck(parse_allowlist(text))
    except ValueError as exc:
        return AllowlistCheck((), ((0, str(exc)),))


def needs_consent(state: object, scope: str) -> bool:
    """Bu kapsam değişikliği risk bilgilendirmesinin (yeniden) onaylanmasını gerektirir mi?

    Panel "yalnız bu bilgisayar"dan çıkarılırken her seferinde; ayrıca metnin
    geçerli sürümü onaylı değilse. Ağ kipleri arasında geçişte (onay güncelse)
    yeniden sorulmaz.
    """
    if scope == SCOPE_LOCAL:
        return False
    if not bool(getattr(state, "consent_current", False)):
        return True
    return getattr(state, "effective_scope", SCOPE_LOCAL) == SCOPE_LOCAL


@dataclass(frozen=True, slots=True)
class AccessPlan:
    """“Erişim ayarını kaydet” öncesi denetim sonucu (saf; hiçbir şeyi değiştirmez).

    ``errors`` boş değilse kayıt yapılmaz ve iletiler gösterilir. ``allowlist``
    ``None`` ise liste olduğu gibi bırakılır (geçersiz metin, kapsam yereldeyken
    kaydedilmez). ``needs_consent`` doğruysa önce risk bilgilendirmesi gösterilir.
    ``notice`` kayıttan sonra gösterilecek bilgidir (ör. "bu seçenekte izin
    listesi uygulanmaz"); hata değildir.
    """

    scope: str
    errors: tuple[str, ...] = ()
    allowlist: tuple[str, ...] | None = None
    bind_address: str | None = None
    needs_consent: bool = False
    notice: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors


def plan_access(state: object, scope: str, allowlist_text: str, bind_address: str) -> AccessPlan:
    """Seçilen kapsam, liste metni ve ağ adresini kaydetmeden önce denetler."""
    check = check_allowlist(allowlist_text)
    if scope == SCOPE_LOCAL:
        # Yerele dönüş her zaman kaydedilir; liste yalnız geçerliyse güncellenir.
        return AccessPlan(scope, allowlist=check.entries if check.ok else None)
    if scope not in (SCOPE_LIST, SCOPE_NETWORK):
        return AccessPlan(scope, ("Geçersiz erişim kapsamı.",))
    errors: list[str] = []
    if not bool(getattr(state, "has_password", False)):
        errors.append("Paneli okul ağına açmadan önce panel parolası belirleyin.")
    address = (bind_address or "").strip()
    if not address:
        errors.append(
            "Panelin okul ağında dinleyeceği adresi seçin (bu bilgisayarın ağ adresi)."
        )
    if scope == SCOPE_NETWORK:
        # Bu kapsamda izin listesi UYGULANMAZ: kutudaki metin (geçerli olsa da)
        # kaydı engellemez, liste olduğu gibi bırakılır ve yönetici uyarılır.
        if errors:
            return AccessPlan(scope, tuple(errors))
        saved = tuple(getattr(state, "allowlist", ()) or ())
        return AccessPlan(
            scope,
            allowlist=None,
            bind_address=address,
            needs_consent=needs_consent(state, scope),
            notice=(
                ALLOWLIST_IGNORED_NOTICE if (saved or str(allowlist_text or "").strip()) else ""
            ),
        )
    if not check.ok:
        errors.append("İzin listesinde düzeltilmesi gereken satır var:\n" + check.message)
    elif not check.entries:
        errors.append(
            "“Yalnız listedeki adresler” için izin listesine en az bir adres yazın. "
            "Örnek: 192.168.1.25"
        )
    if errors:
        return AccessPlan(scope, tuple(errors))
    return AccessPlan(
        scope,
        allowlist=check.entries,
        bind_address=address,
        needs_consent=needs_consent(state, scope),
    )


def consent_summary(state: object) -> str:
    """Risk bilgilendirmesi onayının ayar penceresindeki tek satırlık özeti."""
    stamp = str(getattr(state, "consent_at", "") or "")
    if not stamp:
        return "Risk bilgilendirmesi henüz onaylanmadı."
    shown = stamp
    try:
        shown = datetime.fromisoformat(stamp).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        pass
    if bool(getattr(state, "consent_current", False)):
        return f"Risk bilgilendirmesi {shown} tarihinde onaylandı."
    return (
        f"Risk bilgilendirmesi metni değişti (eski onay: {shown}); panel şimdi yalnız bu "
        "bilgisayara açık. Yeniden onaylamak için “Erişim ayarını kaydet”e basın: metin "
        "gösterilir ve onayınız istenir."
    )


def interface_choices(
    interfaces: Iterable[Any], saved: str = ""
) -> tuple[tuple[tuple[str, str], ...], str]:
    """Ağ adresi seçim listesi: ``((gösterilen metin, adres), …)`` ve önseçili adres.

    Kayıtlı adres bilgisayarda yoksa listede "şu anda yok" notuyla durur (seçim
    sessizce başka adrese kaymaz). Kayıt yoksa ve tek adres varsa o önseçilidir.
    """
    choices: list[tuple[str, str]] = []
    seen: set[str] = set()
    for interface in interfaces:
        address = str(getattr(interface, "address", "") or "")
        if not address or address in seen:
            continue
        seen.add(address)
        network = getattr(interface, "network", None)
        choices.append((f"{address}  (ağ {network})" if network else address, address))
    if saved and saved not in seen:
        choices.insert(0, (f"{saved}  (şu anda bu bilgisayarda yok)", saved))
    selected = saved or (choices[0][1] if len(choices) == 1 else "")
    return tuple(choices), selected


def open_confirmation(state: object) -> str:
    """“Paneli aç” onay metni; kapsam ağa açıksa bunu açıkça söyler."""
    lines = ["Yerel panel açılsın mı?", ""]
    effective = getattr(state, "effective_scope", SCOPE_LOCAL)
    if effective in (SCOPE_LIST, SCOPE_NETWORK):
        lines.append(
            f"• Panel OKUL AĞINA AÇIK başlayacak ({SCOPE_LABELS[effective]}); "
            "bağlantı şifresizdir."
        )
        lines.append(
            "• Windows'ta ağ paneli, güvenlik duvarı kuralı kurulduktan sonra açılır; "
            "kural birazdan önerilecek."
        )
    else:
        lines.append(
            "• Panel yalnız bu bilgisayarın tarayıcısından açılır; okul ağındaki başka "
            "cihazlar erişemez."
        )
    lines.extend(
        (
            "• Panel parolasını bilen kişi zil çalabilir, sesi durdurabilir, bugünü "
            "sessize alabilir ve sonraki zili erteleyebilir.",
            "• Tören, tatbikat ve ikaz sesleri panelden çalınamaz.",
            "• Kullanmadığınız dönemde paneli kapatın.",
        )
    )
    return "\n".join(lines)


def network_wanted(state: object) -> bool:
    """Panel açık VE etkin kapsamı ağ mı (güvenlik duvarı kuralı gerekli mi)?"""
    return bool(getattr(state, "enabled", False)) and getattr(
        state, "effective_scope", SCOPE_LOCAL
    ) in (SCOPE_LIST, SCOPE_NETWORK)


def badge_text(state: object) -> str | None:
    """Ana penceredeki kalıcı rozetin metni; panel çalışmıyorsa ``None`` (K8)."""
    if not bool(getattr(state, "running", False)):
        return None
    network_url = getattr(state, "network_url", None)
    if getattr(state, "network_code", NETWORK_OFF) == NETWORK_LISTENING and network_url:
        return f"●  Ağ paneli AÇIK · {str(network_url).split('://', 1)[-1]}"
    return f"●  Yerel panel AÇIK · kapı {getattr(state, 'port', '')}"


def panel_address(state: object) -> str | None:
    """Kopyalanacak panel adresi: ağ açıksa ağ adresi, değilse yerel adres."""
    return getattr(state, "network_url", None) or getattr(state, "url", None)


# --- Güvenlik duvarı görünümü (K7) -------------------------------------------

FIREWALL_OK = "uygun"
FIREWALL_MISSING = "kural_yok"
FIREWALL_UNKNOWN = "bilinmiyor"
FIREWALL_MISMATCH = "kural_farkli"
FIREWALL_STALE = "kural_gereksiz"
FIREWALL_NOT_NEEDED = "gerekmez"
FIREWALL_MANUAL = "elle"
FIREWALL_CHECKING = "denetleniyor"
FIREWALL_CACHE_SECONDS = 60.0
# Ağ dinleyicisi kapısı kuralı kendiliğinden bu aralıkla yeniden okur (kural
# dışarıdan silinir ya da devre dışı bırakılırsa birkaç dakikada fark edilir).
FIREWALL_GATE_REFRESH_SECONDS = 300.0
# Yükseltilmiş alt sürecin sonucu en çok bu süre beklenir; sonra bekleyen istek
# sessizce bırakılır (sonradan elle eklenen kural bu isteğe yazılmaz).
FIREWALL_PENDING_SECONDS = 600.0


class _FirewallRequest(NamedTuple):
    """Sonucu henüz görülmemiş kural kurma/kaldırma isteği."""

    action: str  # "kur" | "kaldir"
    port: int
    # İstek anında önbellekteki kural durumu: "kur" sonucu bundan farklı bir
    # sorgu gelmeden kaydedilmez (alt süreç bitmeden eski kural "yazıldı" sayılmaz).
    baseline: Any
    # İstek nesli: yalnız bu nesilde ya da sonra BAŞLATILAN sorgu sonucu değerlendirir.
    generation: int
    started: float

# Ağ dinleyicisi kapısı (K7): Windows'ta kural yokken ağ adresinde dinlemeye
# başlamak Windows'un kendi "erişime izin ver" penceresini açar; o pencere
# programa bütün kapılar için (Ortak ağ dâhil) geniş izin ya da engelleme kuralı
# yazar. Bu yüzden kural kurulmadan ağ dinleyicisi açılmaz.
FIREWALL_GATE_CHECKING = (
    "Güvenlik duvarı kuralı denetleniyor; kural uygunsa ağ paneli birkaç saniye "
    "içinde kendiliğinden açılır."
)
FIREWALL_GATE_MISSING = (
    "Ağ paneli henüz açılmadı: önce güvenlik duvarı kuralı kurulmalı. Yönetim "
    "merkezi › Yerel panel › “Kuralı kur” düğmesine basın; kural kurulunca ağ paneli "
    "kendiliğinden açılır."
)
FIREWALL_GATE_MISMATCH = (
    "Ağ paneli açılmadı: güvenlik duvarı kuralı bu ayara uymuyor (başka kapı için "
    "yazılmış, devre dışı ya da gereğinden geniş). Yönetim merkezi › Yerel panel › "
    "“Kuralı güncelle” düğmesine basın; kural düzelince ağ paneli kendiliğinden açılır."
)
# Ağ profili kapısı (K7, "Ortak profil asla"): kural yalnız Özel/Etki alanı
# profilinde geçerlidir; seçili adresin ağı "Ortak" ise ağda dinlemek Windows'un
# geniş izin isteyen penceresini açabilir. Bu yüzden Ortak profilde ağ
# dinleyicisi açılmaz. Profil okunamazsa engel yoktur, kartta uyarı çıkar.
NETWORK_PROFILE_REFRESH_SECONDS = 120.0
FIREWALL_PROFILE_CHECKING = (
    "Bu bilgisayarın ağ profili (Özel/Ortak) denetleniyor; uygunsa ağ paneli birkaç "
    "saniye içinde kendiliğinden açılır."
)
FIREWALL_PROFILE_PUBLIC = (
    "Ağ paneli açılmadı: seçili ağ adresinin bağlı olduğu ağ Windows'ta “Ortak” ağ "
    "olarak tanımlı. Güvenlik duvarı kuralı bilinçli olarak Ortak ağlarda geçerli "
    "değildir. Bu ağ gerçekten okulun kendi iç ağıysa Windows Ayarlar › Ağ ve İnternet "
    "bölümünden ağ profili türünü “Özel” yapın (SORUN-GIDERME, “Panel başka "
    "bilgisayardan açılmıyor”, 4. madde); profil değişince ağ paneli birkaç dakika "
    "içinde kendiliğinden açılır (beklemeden denemek için Güvenlik duvarı kartında "
    "“Yeniden denetle”ye basın)."
)
FIREWALL_PROFILE_UNKNOWN = (
    "Bu bilgisayarın ağ profili (Özel/Ortak) okunamadı. Ağ profili “Ortak” ise "
    "güvenlik duvarı kuralı geçerli olmaz ve Windows izin penceresi çıkabilir; "
    "Windows Ayarlar › Ağ ve İnternet bölümünden profile bakın."
)

# Windows'un kendi penceresi: hangi düğmeye basılırsa basılsın Windows program
# adına KENDİ kuralını yazar ve bu kural "Kuralı kur / kaldır" ile değişmez.
# "İptal" iki seçenekten dar olanıdır (engelleme kuralı yazar: ağ paneli açılmaz
# ama hiçbir şey gereğinden geniş açılmaz); ardından o kural yönetici tarafından
# silinmelidir. Aynı gerçek KULLANIM.md ve SORUN-GIDERME.md madde 8'de yazılıdır
# (tests/test_panel_docs.py eşler).
FIREWALL_WINDOWS_ALERT_NOTE = (
    "Windows ayrıca “Windows Güvenlik Duvarı bu uygulamanın bazı özelliklerini "
    "engelledi” diye bir pencere gösterirse “İptal”e basın; iki seçenekten dar olanı "
    "budur. Ancak hangi düğmeye basılırsa basılsın Windows program için kendi kuralını "
    "yazar: “İptal” bir engelleme kuralı yazar ve o kural silinene kadar ağ paneli "
    "başka bilgisayarlardan açılmaz. Bu kuralı bilgisayarın yöneticisi, SORUN-GIDERME "
    "belgesindeki “Windows'un kendi kuralları” maddesine göre siler."
)
# Kural uygun göründüğü hâlde sayfa açılmıyorsa en olası neden (kart ipucu).
FIREWALL_OWN_RULES_HINT = (
    "Kural uygun olduğu hâlde başka bilgisayarlardan sayfa açılmıyorsa Windows'un "
    "program için kendi yazdığı bir engelleme kuralı olabilir: SORUN-GIDERME belgesindeki "
    "“Windows'un kendi kuralları” maddesine bakın."
)


def firewall_block_reason(status: Any | None, port: int, *, checked: bool = True) -> str | None:
    """Ağ dinleyicisi bu kural durumuyla açılabilir mi? Açılamazsa nedeni, açılabilirse ``None``.

    Saf işlevdir. Engel yalnız KESİN durumlarda vardır: kural yok, başka kapı
    için yazılmış, devre dışı/engelleyen/giden yönlü, Ortak profili kapsıyor,
    yerel alt ağla sınırlı değil ya da aynı adla birden çok kural var. Sorgu
    hiç yapılmadıysa (``checked=False``) sonuç gelene kadar beklenir. Durumu
    okunamayan kural (``bilinmiyor``) engellenmez: kanıt yokken özellik
    kapatılmaz, uyarı satırı gösterilir.
    """
    if status is None:
        return None if checked else FIREWALL_GATE_CHECKING
    value = str(getattr(getattr(status, "state", None), "value", "bilinmiyor"))
    if value == "yok":
        return FIREWALL_GATE_MISSING
    if value != "var":
        return None
    rule_port = getattr(status, "port", None)
    defect = (
        int(getattr(status, "rule_count", 1) or 1) > 1
        or getattr(status, "usable", True) is False
        or getattr(status, "public_profile", None) is True
        or getattr(status, "local_subnet_only", None) is False
        or (rule_port is not None and rule_port != port)
    )
    return FIREWALL_GATE_MISMATCH if defect else None


def _rule_suitable(status: Any | None, port: int) -> bool:
    """Kural bu kapı için kesin ve kusursuz mu (kartın "uygun" ölçütü)?"""
    if status is None:
        return False
    try:
        exact = bool(status.matches(port))
    except Exception:
        return False
    return exact and firewall_block_reason(status, port) is None

FIREWALL_UAC_NOTE = (
    "Windows “Bu uygulamanın cihazınızda değişiklik yapmasına izin veriyor musunuz?” "
    "diye soracak; “Evet”i seçin. Bilgisayarın yönetici parolası istenebilir."
)
FIREWALL_NOT_OPEN_MESSAGE = (
    "Panel okul ağına açık değilken güvenlik duvarı kuralı kurulmaz. Önce erişim "
    "kapsamını seçip paneli açın."
)


@dataclass(frozen=True, slots=True)
class FirewallView:
    """Güvenlik duvarı satırının gösterilecek hâli (ayar penceresi ve sistem kontrolü)."""

    code: str
    level: str  # "iyi" | "uyarı"
    text: str
    supported: bool
    can_install: bool = False
    can_remove: bool = False
    # Windows dışında: yöneticinin elle yapacağı işlemi anlatan metin.
    instructions: str = ""


def _manual_instructions(backend: Any, state: object, interfaces: Iterable[Any]) -> str:
    port = int(getattr(state, "port", 0) or 0)
    address = str(getattr(state, "bind_address", "") or "")
    subnet: str | None = None
    for interface in interfaces:
        if str(getattr(interface, "address", "")) == address:
            subnet = getattr(interface, "network", None)
            break
    note = ""
    if not subnet and address.count(".") == 3:
        subnet = address.rsplit(".", 1)[0] + ".0/24"
        note = (
            f"Not: bu bilgisayarın alt ağı okunamadı; aşağıdaki {subnet} değerini "
            "kendi ağınıza göre düzeltin.\n\n"
        )
    if not subnet:
        return ""
    try:
        return note + str(backend.linux_instructions(port, subnet))
    except Exception:
        return ""


def firewall_view(
    state: object,
    status: Any | None,
    *,
    supported: bool,
    backend: Any = firewall,
    interfaces: Iterable[Any] = (),
) -> FirewallView:
    """Panel durumu + kural sorgusu → gösterilecek satır (saf işlev).

    ``status`` ``firewall.RuleStatus`` ya da (henüz sorgulanmadıysa) ``None``.
    Kanıtsız "kural var" denmez: bilinmeyen durum ağ açıkken uyarıdır.
    """
    wanted = network_wanted(state)
    port = int(getattr(state, "port", 0) or 0)
    # Kart, ağ dinleyicisinin GERÇEK durumunu söyler: ayarlı ama dinlemiyorsa
    # "panel okul ağına açık" denmez.
    listening = getattr(state, "network_code", NETWORK_LISTENING) == NETWORK_LISTENING
    network_code = str(getattr(state, "network_code", ""))
    subject = (
        "Panel okul ağına açık"
        if listening
        else "Panel okul ağına açılacak şekilde ayarlı (şu anda ağda dinlemiyor)"
    )
    if not supported:
        if not wanted:
            return FirewallView(
                FIREWALL_NOT_NEEDED,
                "iyi",
                "Panel okul ağına açık değil; güvenlik duvarında yapılacak bir şey yok.",
                False,
            )
        return FirewallView(
            FIREWALL_MANUAL,
            "iyi",
            "Bu bilgisayarda güvenlik duvarını Okul Zili değiştirmez. Ağdaki cihazlar "
            "panele ulaşamıyorsa Yönetim merkezi › Yerel panel › “Yönergeyi göster” "
            "ile açıklanan komutu bilgisayarın yöneticisi çalıştırmalıdır.",
            False,
            instructions=_manual_instructions(backend, state, interfaces),
        )
    value = str(getattr(getattr(status, "state", None), "value", "bilinmiyor"))
    detail = str(getattr(status, "detail", "") or "")
    if status is None:
        value, detail = "bilinmiyor", "Güvenlik duvarı kuralının durumu henüz okunmadı."
    if wanted:
        if value == "var":
            try:
                exact = bool(status.matches(port))  # type: ignore[union-attr]
            except Exception:
                exact = False
            unsafe = (
                getattr(status, "public_profile", None) is True
                or getattr(status, "local_subnet_only", None) is False
            )
            # Devre dışı, "engelle" eylemli ya da giden yönlü kural "uygun" değildir.
            usable = getattr(status, "usable", True) is True
            if exact and not unsafe:
                if not listening and network_code in (
                    NETWORK_ADDRESS_MISSING,
                    NETWORK_PORT_BUSY,
                    NETWORK_ERROR,
                ):
                    detail += (
                        " Kural uygun; ağ paneli başka bir nedenle açılamadı (yukarıdaki "
                        "durum satırına bakın)."
                    )
                elif listening:
                    detail += " " + FIREWALL_OWN_RULES_HINT
                return FirewallView(FIREWALL_OK, "iyi", detail, True, can_remove=True)
            rule_port = getattr(status, "port", None)
            if (
                not exact
                and not unsafe
                and usable
                and int(getattr(status, "rule_count", 1) or 1) == 1
            ):
                detail = (
                    f"Güvenlik duvarı kuralı başka bir kapı için yazılmış (kural: "
                    f"{rule_port if rule_port is not None else 'okunamadı'}, panel: {port}). "
                    "“Kuralı güncelle” ile düzeltin."
                )
            return FirewallView(
                FIREWALL_MISMATCH, "uyarı", detail, True, can_install=True, can_remove=True
            )
        if value == "yok":
            return FirewallView(
                FIREWALL_MISSING,
                "uyarı",
                f"{subject} ama güvenlik duvarı kuralı yok; kural kurulana kadar ağ paneli "
                "açılmaz. Yönetim merkezi › Yerel panel › “Kuralı kur” düğmesini kullanın.",
                True,
                can_install=True,
            )
        return FirewallView(
            FIREWALL_UNKNOWN,
            "uyarı",
            f"{subject}; {detail[:1].lower()}{detail[1:]}" if detail else
            f"{subject}; güvenlik duvarı kuralının durumu okunamadı.",
            True,
            can_install=True,
            can_remove=True,
        )
    if value == "var":
        return FirewallView(
            FIREWALL_STALE,
            "uyarı",
            "Güvenlik duvarı kuralı duruyor ama panel okul ağına açık değil. Paneli ağdan "
            "kullanmayacaksanız Yönetim merkezi › Yerel panel › “Kuralı kaldır” ile silin.",
            True,
            can_remove=True,
        )
    return FirewallView(
        FIREWALL_NOT_NEEDED,
        "iyi",
        "Panel okul ağına açık değil; güvenlik duvarı kuralı gerekmiyor.",
        True,
    )


def with_profile_note(view: FirewallView, category: Any | None) -> FirewallView:
    """Kart satırına seçili adresin ağ profili notunu ekler (saf işlev).

    ``category`` ``firewall.NetworkCategory`` ya da (sorgulanmadıysa, ağ
    istenmiyorsa) ``None``. Ortak profil ve okunamayan profil uyarıdır.
    """
    value = getattr(category, "value", None)
    if value == "ortak":
        note = FIREWALL_PROFILE_PUBLIC
    elif value == "bilinmiyor":
        note = FIREWALL_PROFILE_UNKNOWN
    else:
        return view
    return replace(view, level="uyarı", text=f"{view.text} {note}".strip())


@dataclass(frozen=True, slots=True)
class PanelState:
    """Panelin o anki durumu; arayüz rozeti ve sistem kontrolü bunu okur."""

    code: str
    level: str  # "iyi" | "uyarı" | "kritik"
    running: bool
    enabled: bool
    has_password: bool
    port: int
    url: str | None
    detail: str
    # --- Faz 11 (hepsi varsayılanlı: eski kurucu çağrıları çalışmaya devam eder) ---
    # Yöneticinin seçtiği ve gerçekte uygulanan kapsam (``remote_access.SCOPE_*``).
    scope: str = SCOPE_LOCAL
    effective_scope: str = SCOPE_LOCAL
    # Panelin açık olduğu adresler: önce ağ adresi (varsa), sonra yerel adres.
    urls: tuple[str, ...] = ()
    # Ağdaki cihazların kullanacağı adres (ağ dinleyicisi açıksa).
    network_url: str | None = None
    # ``NETWORK_*`` kodlarından biri ve kullanıcıya gösterilebilir nedeni.
    network_code: str = NETWORK_OFF
    network_detail: str = ""
    # Seçili bağlanma adresi ve izin listesi (ayar penceresi için).
    bind_address: str = ""
    allowlist: tuple[str, ...] = ()
    # Risk bilgilendirmesinin geçerli sürümü onaylı mı; onay zamanı (ISO).
    consent_current: bool = False
    consent_at: str = ""
    # Açık panel oturumu sayısı.
    session_count: int = 0
    # Bu bilgisayar dışından son giriş ve son eylem (``client`` / ``what`` /
    # ``when`` / ``ok`` / ``role`` alanlı kayıt) ya da ``None``.
    last_remote_login: Any = field(default=None, compare=False)
    last_remote_action: Any = field(default=None, compare=False)

    @property
    def network_open(self) -> bool:
        """Panel şu anda bu bilgisayarın dışındaki cihazlara açık mı (rozet için)."""
        return self.running and self.network_code == NETWORK_LISTENING


ServerFactory = Callable[[Any, RemoteAccessRepository, logging.Logger, int], Any]


def _default_server_factory(
    service: Any, repository: RemoteAccessRepository, logger: logging.Logger, port: int
) -> Any:
    # Tembel içe aktarma: sunucu modülleri yalnız panel açılırken yüklenir.
    from . import remote_panel

    return remote_panel.PanelServer(service, repository, logger, port=port)


class PanelController:
    """Panel ayarını sunucunun çalışma durumuyla eşitler.

    ``service`` hizmet katmanıdır (``BellService``); ``notify`` uygulamanın
    bildirim kuyruğudur (``SchedulerNotice`` alır) ve verilmezse bildirim
    üretilmez. ``server_factory`` sınamalar içindir.
    """

    def __init__(
        self,
        service: Any,
        data_dir: Path,
        logger: logging.Logger,
        *,
        notify: Callable[[SchedulerNotice], None] | None = None,
        repository: RemoteAccessRepository | None = None,
        server_factory: ServerFactory | None = None,
        password_context: Callable[[], Iterable[str]] | None = None,
        firewall_backend: Any | None = None,
    ) -> None:
        self._service = service
        self._logger = logger
        self._notify = notify
        # Güvenlik duvarı arka ucu (sınamalarda sahtelenir); sorgu sonucu kısa
        # süre önbellekte tutulur ki sistem kontrolü her turda alt süreç açmasın.
        self._firewall = firewall_backend if firewall_backend is not None else firewall
        self._fw_lock = threading.Lock()
        self._fw_status: Any | None = None
        self._fw_checked_at: float | None = None
        self._fw_pending: _FirewallRequest | None = None
        # Her kur/kaldır isteğinde artar; sorgu başlarken okunur.
        self._fw_request_gen = 0
        self._fw_refreshing = False
        # Kural bu çalışmada en az bir kez sorgulandı mı (sonuç eskimiş olsa da)?
        self._fw_seen = False
        # Seçili adresin ağ profili önbelleği: (adres, NetworkCategory, zaman).
        self._profile: tuple[str, Any, float] | None = None
        self._profile_refreshing = False
        # Güvenlik duvarı durumu arka planda değişince çağrılır (uygulama, rozeti
        # ve sistem kontrolünü yenilemek için bağlar); her iş parçacığından gelebilir.
        self.on_firewall_change: Callable[[], None] | None = None
        # Okul adı gibi, paroladan türetilmesi kolay kuruma özgü sözcükler.
        self._password_context = password_context
        self._factory = server_factory or _default_server_factory
        self._lock = threading.RLock()
        self._server: Any | None = None
        self._last_error: str | None = None
        self.repository = (
            repository if repository is not None else RemoteAccessRepository.for_data_dir(data_dir)
        )

    # --- okuma -------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running_locked()

    def _running_locked(self) -> bool:
        server = self._server
        if server is None:
            return False
        try:
            return bool(server.is_running)
        except Exception:
            return False

    def _network_fields_locked(self) -> dict[str, Any]:
        """Durum kaydının Faz 11 alanları (kilit altında; istisna fırlatmaz)."""
        settings = self.repository.settings
        try:
            effective = self.repository.effective_scope
        except Exception:
            effective = SCOPE_LOCAL
        try:
            consent = bool(self.repository.consent_current)
        except Exception:
            consent = False
        fields: dict[str, Any] = dict(
            scope=str(getattr(settings, "scope", SCOPE_LOCAL)),
            effective_scope=effective,
            bind_address=str(getattr(settings, "bind_address", "")),
            allowlist=tuple(getattr(settings, "allowlist", ())),
            consent_current=consent,
            consent_at=str(getattr(settings, "consent_at", "")),
        )
        if fields["scope"] != SCOPE_LOCAL and effective == SCOPE_LOCAL:
            reason = self.repository.scope_fallback_reason
            fields["network_code"] = NETWORK_NOT_EFFECTIVE
            fields["network_detail"] = SCOPE_FALLBACK_MESSAGES.get(
                str(reason), "Ağ erişimi ayarı eksik."
            )
        elif getattr(self.repository, "network_note", None):
            fields["network_code"] = NETWORK_NOT_EFFECTIVE
            fields["network_detail"] = str(self.repository.network_note)
        return fields

    def _running_state_locked(self, base: dict[str, Any]) -> PanelState:
        server = self._server
        settings = self.repository.settings
        url = None
        try:
            url = server.url  # type: ignore[union-attr]
        except Exception:
            url = None
        url = url or f"http://{LOOPBACK_HOST}:{settings.port}"
        fields = self._network_fields_locked()
        try:
            fields["session_count"] = int(server.sessions.count())  # type: ignore[union-attr]
        except Exception:
            pass
        fields["last_remote_login"] = getattr(server, "last_remote_login", None)
        fields["last_remote_action"] = getattr(server, "last_remote_action", None)
        local_text = f"Yerel panel AÇIK: {url} — yalnız bu bilgisayardan erişilir."
        level = "iyi"
        detail = local_text
        network_url: str | None = None
        if fields.get("network_code") == NETWORK_NOT_EFFECTIVE:
            level = "uyarı"
            detail = f"{local_text} Ağ erişimi kapalı: {fields['network_detail']}"
        elif fields["effective_scope"] != SCOPE_LOCAL:
            net = getattr(server, "network_state", None)
            code = str(getattr(net, "code", NETWORK_OFF))
            fields["network_code"] = code
            fields["network_detail"] = str(getattr(net, "detail", "") or "")
            if code == NETWORK_LISTENING and getattr(net, "url", None):
                network_url = str(net.url)
                scope_text = _SCOPE_DETAILS.get(fields["effective_scope"], _SCOPE_DETAIL_DEFAULT)
                detail = (
                    f"Ağ paneli AÇIK: {network_url} — {scope_text}; bağlantı şifresizdir. "
                    f"Bu bilgisayardan: {url}"
                )
            elif code == NETWORK_FIREWALL:
                # Beklenen ara adım (kural kurulacak): uyarı, kritik değil.
                level = "uyarı"
                detail = f"{local_text} {fields['network_detail']}"
            elif code in (NETWORK_ADDRESS_MISSING, NETWORK_PORT_BUSY, NETWORK_ERROR):
                level = "kritik"
                detail = f"{local_text} {NETWORK_FAILURE_PREFIX}{fields['network_detail']}"
            else:
                level = "uyarı"
                detail = f"{local_text} Ağ paneli henüz açılmadı; birkaç saniye içinde denenecek."
        urls = tuple(item for item in (network_url, url) if item)
        return PanelState(
            CODE_RUNNING,
            level,
            True,
            url=url,
            detail=detail,
            urls=urls,
            network_url=network_url,
            **base,
            **fields,
        )

    def state(self) -> PanelState:
        """Durumu hesaplar; hiçbir şeyi değiştirmez, istisna fırlatmaz."""
        with self._lock:
            settings = self.repository.settings
            has_password = self.repository.has_password()
            base = dict(enabled=bool(settings.enabled), has_password=has_password, port=int(settings.port))
            if self._running_locked():
                return self._running_state_locked(base)
            base.update(self._network_fields_locked())
            note = self.repository.recovery_note
            if note:
                unreadable = note.startswith(_UNREADABLE_PREFIX)
                return PanelState(
                    CODE_UNREADABLE if unreadable else CODE_REJECTED,
                    "kritik" if unreadable else "uyarı",
                    False,
                    url=None,
                    detail=f"Yerel panel kapalı. {note}",
                    **base,
                )
            if settings.enabled and not has_password:
                return PanelState(
                    CODE_NO_PASSWORD,
                    "uyarı",
                    False,
                    url=None,
                    detail="Yerel panel kapalı: panel parolası tanımlı değil.",
                    **base,
                )
            if self.repository.panel_enabled:
                reason = self._last_error or "Panel sunucusu çalışmıyor."
                return PanelState(
                    CODE_START_FAILED,
                    "uyarı",
                    False,
                    url=None,
                    detail=(
                        f"Yerel panel başlatılamadı: {reason} Ziller etkilenmez. "
                        "Yönetim merkezi › Yerel panel bölümünden kapı numarasını değiştirin."
                    ),
                    **base,
                )
            return PanelState(
                CODE_DISABLED,
                "iyi",
                False,
                url=None,
                detail="Yerel panel kapalı; uygulama hiçbir gelen bağlantıyı kabul etmiyor.",
                **base,
            )

    # --- yaşam döngüsü -----------------------------------------------------

    def start_if_enabled(self) -> PanelState:
        """Açılışta çağrılır: ayar açıksa sunucuyu başlatır, sorun varsa bildirir."""
        with self._lock:
            state = self._reconcile_locked()
        checking = (
            state.network_code == NETWORK_FIREWALL
            and state.network_detail == FIREWALL_GATE_CHECKING
        )
        if state.level != "iyi" and not checking:
            # Kural denetimi sürüyorsa (birkaç saniye) uyarı üretilmez; sonuç
            # olumsuzsa arka plan denetimi bildirir.
            self._emit(state.level, state.detail)
            # Ağ dinleyicisi açılamadıysa bu ileti onu zaten bildirdi.
            self.take_network_failure()
        return state

    def stop(self) -> None:
        """Sunucuyu durdurur (yinelenebilir, süre sınırlı); istisna fırlatmaz."""
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        try:
            server.stop()
        except Exception as exc:
            log_event(self._logger, "panel_durdurma_hatasi", level="uyarı", hata=type(exc).__name__)

    def _start_locked(self) -> None:
        if self._running_locked():
            return
        # Ölmüş bir sunucu nesnesi kaldıysa önce bırakılır.
        self._stop_locked()
        self._last_error = None
        # Kapalı-varsayılan ikinci katman: ayar açılabilir değilse kurulmaz.
        if not self.repository.panel_enabled:
            return
        port = int(self.repository.settings.port)
        try:
            server = self._factory(self._service, self.repository, self._logger, port)
            # Ağ dinleyicisi güvenlik duvarı kuralı uygun olmadan açılmaz (K7).
            bind_gate = getattr(server, "set_network_gate", None)
            if callable(bind_gate):
                bind_gate(self._network_gate)
            started = bool(server.start())
        except Exception as exc:
            self._last_error = f"Panel başlatılamadı ({type(exc).__name__})."
            log_event(self._logger, "panel_baslatma_hatasi", level="uyarı", hata=type(exc).__name__)
            return
        if started:
            self._server = server
            return
        self._last_error = str(getattr(server, "last_error", None) or "Panel başlatılamadı.")
        try:
            server.stop()
        except Exception:
            pass

    def _reconcile_locked(self) -> PanelState:
        if self.repository.panel_enabled:
            self._start_locked()
        else:
            self._stop_locked()
            self._last_error = None
        return self.state()

    # --- ayar (yalnız yerel yönetici penceresi çağırır) ----------------------

    def set_enabled(self, enabled: bool) -> PanelState:
        """Paneli açar/kapatır (açık hedef durum). Parolasız açma ``ValueError`` verir."""
        with self._lock:
            self.repository.set_enabled(enabled)
            log_event(
                self._logger,
                "panel_ayari",
                etkin=bool(enabled),
                kapi=int(self.repository.settings.port),
            )
            return self._reconcile_locked()

    def set_password(
        self, password: str, is_local_pin: Callable[[str], bool] | None = None
    ) -> PanelState:
        """Panel parolasını değiştirir ve açık bütün panel oturumlarını kapatır.

        ``invalidate_all`` oturum kuşağını da ilerletir: o anda eski parolayla
        doğrulanmakta olan giriş oturum alamaz (bkz. ``SessionStore``).
        """
        with self._lock:
            context: tuple[str, ...] = ()
            if self._password_context is not None:
                try:
                    context = tuple(self._password_context())
                except Exception:
                    context = ()
            self.repository.set_password(password, is_local_pin, context_words=context)
            server = self._server
            if server is not None:
                try:
                    server.sessions.invalidate_all()
                except Exception:
                    # Oturumlar kapatılamıyorsa sunucu yeniden kurulur.
                    self._stop_locked()
                else:
                    # Eski parolayla "tanınmış" adresler ağ kilidi muafiyetini yitirir.
                    try:
                        server.throttle.forget_recognized()
                    except Exception:
                        pass
            log_event(self._logger, "panel_parolasi_degisti")
            return self._reconcile_locked()

    def set_port(self, port: int) -> PanelState:
        """Kapı numarasını değiştirir; panel açıksa yeni kapıda yeniden başlar."""
        with self._lock:
            self.repository.set_port(port)
            log_event(self._logger, "panel_ayari", etkin=bool(self.repository.settings.enabled), kapi=int(port))
            self._stop_locked()
            return self._reconcile_locked()

    @staticmethod
    def suggest_password() -> str:
        return generate_password()

    # --- ağ erişimi (Faz 11; yalnız yerel yönetici penceresi çağırır) ---------

    def _apply_access_locked(self) -> PanelState:
        """Ağ ayarı değişince: dinleyiciyi eşitle, izinsiz kalan oturumları kapat."""
        settings = self.repository.settings
        log_event(
            self._logger,
            "panel_ayari",
            etkin=bool(settings.enabled),
            kapi=int(settings.port),
            kapsam=str(settings.scope),
            etkin_kapsam=str(self.repository.effective_scope),
            liste_sayisi=len(settings.allowlist),
            # ``adres`` denetim izine düşer ve dışa aktarımda maskelenir.
            adres=str(settings.bind_address),
        )
        server = self._server
        if server is not None and self._running_locked():
            apply = getattr(server, "apply_access_change", None)
            try:
                if not callable(apply):
                    raise AttributeError("apply_access_change")
                apply()
            except Exception:
                # Uygulanamıyorsa sunucu yeni ayarla baştan kurulur (oturumlar kapanır).
                self._stop_locked()
        return self._reconcile_locked()

    def set_scope(self, scope: str) -> PanelState:
        """Erişim kapsamını değiştirir (``remote_access.SCOPE_*``).

        Ağ kapsamı için parola, güncel risk onayı, bağlanma adresi ve ("liste"
        kipinde) boş olmayan izin listesi gerekir; eksikse Türkçe iletili
        ``ValueError`` ve hiçbir şey değişmez. Kapsam daralınca artık izinli
        olmayan adreslerin oturumları kapanır.
        """
        with self._lock:
            self.repository.set_scope(scope)
            return self._apply_access_locked()

    def set_allowlist(self, entries: object) -> PanelState:
        """İzin listesini kaydeder (metin ya da dizi); geçersiz girdide ``ValueError``."""
        with self._lock:
            self.repository.set_allowlist(entries)
            return self._apply_access_locked()

    def set_bind_address(self, address: object) -> PanelState:
        """Panelin ağda dinleyeceği tek IPv4 adresini kaydeder (``""`` = seçimi sil)."""
        with self._lock:
            self.repository.set_bind_address(address)
            return self._apply_access_locked()

    def _log_consent_locked(self) -> None:
        """Risk onayı ayrı olay adıyla yazılır: denetim izinde sıradan ayardan ayırt edilir."""
        settings = self.repository.settings
        log_event(
            self._logger,
            "panel_risk_onayi",
            surum=int(settings.consent_version),
            kapsam=str(settings.scope),
            onay_zamani=str(settings.consent_at),
        )

    def record_consent(self, version: object = None) -> PanelState:
        """Risk bilgilendirmesi onayını kaydeder (sürüm + zaman dosyaya ve günlüğe)."""
        with self._lock:
            self.repository.record_consent(version)
            self._log_consent_locked()
            return self._apply_access_locked()

    def configure_network(
        self,
        scope: str,
        *,
        allowlist: object = None,
        bind_address: object = None,
        consent_version: object = None,
    ) -> PanelState:
        """Kapsam, liste, adres ve onayı tek atomik yazımla kaydeder ve uygular.

        ``None`` bırakılan alan değişmez; ``consent_version`` verilirse onay
        şimdi kaydedilir (günlüğe de yazılır). Koşullar ``set_scope`` ile aynıdır.
        """
        with self._lock:
            self.repository.configure_network(
                scope,
                allowlist=allowlist,
                bind_address=bind_address,
                consent_version=consent_version,
            )
            if consent_version is not None:
                self._log_consent_locked()
            return self._apply_access_locked()

    def close_all_sessions(self) -> int:
        """Açık bütün panel oturumlarını kapatır; kapatılan sayıyı döndürür.

        Panel açık kalır: herkes yeniden parola girmek zorunda kalır. Panel
        çalışmıyorsa 0 döner.
        """
        with self._lock:
            server = self._server
            if server is None or not self._running_locked():
                return 0
            try:
                closed = int(server.sessions.invalidate_all())
            except Exception:
                self._stop_locked()
                self._reconcile_locked()
                closed = 0
            log_event(
                self._logger,
                "panel_ayari",
                etkin=bool(self.repository.settings.enabled),
                kapi=int(self.repository.settings.port),
                kapatilan_oturum=closed,
            )
            return closed

    def retry_network(self) -> PanelState:
        """Ağ dinleyicisini beklemeden yeniden dener (adres geri geldiyse hemen açılır)."""
        with self._lock:
            server = self._server
            retry = getattr(server, "retry_network", None)
            if callable(retry):
                try:
                    retry()
                except Exception:
                    pass
            return self.state()

    @staticmethod
    def local_interfaces() -> tuple[LocalInterface, ...]:
        """Bu bilgisayarın okul ağına bakan IPv4 adresleri (adres seçim listesi için).

        Soket açmaz, ağa veri göndermez; okunamıyorsa boş demet döner.
        """
        return local_ipv4_interfaces()

    # --- güvenlik duvarı (K7; yalnız yerel yönetici penceresi değiştirir) ------

    @property
    def firewall_supported(self) -> bool:
        """Kuralı uygulamanın kendisi yazabiliyor mu (yalnız Windows)?"""
        try:
            return bool(self._firewall.is_supported())
        except Exception:
            return False

    def firewall_relevant(self) -> bool:
        """Sistem kontrolü kuralı sorgulamalı mı?

        Panel ağa hiç açılmamış kurulumlarda (varsayılan) alt süreç çalıştırılmaz:
        kural ancak ağ kapsamı seçilip risk onayı verildikten sonra yazılabilir.
        """
        state = self.state()
        return state.scope != SCOPE_LOCAL or bool(state.consent_at)

    def firewall_status(self, *, refresh: bool = False) -> Any | None:
        """Kuralın durumu (``firewall.RuleStatus``); Windows dışında ``None``.

        Yükseltme istemeyen sorgudur. Sonuç ``FIREWALL_CACHE_SECONDS`` süreyle
        önbellekte tutulur; ``refresh=True`` yeniden sorgular. İstisna fırlatmaz.
        """
        if not self.firewall_supported:
            return None
        now = time.monotonic()
        with self._fw_lock:
            fresh = (
                self._fw_checked_at is not None
                and now - self._fw_checked_at < FIREWALL_CACHE_SECONDS
            )
            if fresh and not refresh:
                return self._fw_status
            # Bu sorgu hangi istek neslinden SONRA başladı?
            generation = self._fw_request_gen
        try:
            status = self._firewall.query_rule()
        except Exception:
            status = None
        try:
            port = int(self.repository.settings.port)
        except Exception:
            port = 0
        with self._fw_lock:
            before = firewall_block_reason(
                self._fw_status, port, checked=self._fw_ever_checked_locked()
            )
            # Görünüm (kart, sistem kontrolü satırı) değişecek mi?
            differs = not self._fw_seen or status != self._fw_status
            self._fw_status = status
            self._fw_checked_at = time.monotonic()
            self._fw_seen = True
            after = firewall_block_reason(status, port)
            request = self._fw_pending
            reached = ""
            if request is not None and time.monotonic() - request.started > FIREWALL_PENDING_SECONDS:
                # Sonuç süresinde gelmedi (alt süreç başarısız olmuş olabilir):
                # istek sessizce bırakılır, günlüğe sonuç yazılmaz.
                self._fw_pending = request = None
            if request is not None and generation >= request.generation:
                value = str(getattr(getattr(status, "state", None), "value", ""))
                if request.action == "kur":
                    # Yalnız hedef kapıyla TAM ve kusursuz eşleşen kural "yazıldı"
                    # sayılır (kartın "uygun" ölçütü); istek anında da uygun olan
                    # kural, sorgu farklı bir durum görmeden sonuç sayılmaz.
                    if (
                        _rule_suitable(status, request.port)
                        and not (
                            _rule_suitable(request.baseline, request.port)
                            and status == request.baseline
                        )
                    ):
                        reached = "var"
                elif request.action == "kaldir" and value == "yok":
                    reached = "yok"
                if reached:
                    self._fw_pending = None
        if reached and request is not None:
            # Yükseltilmiş alt sürecin sonucu: kural gerçekten yazıldı / silindi.
            log_event(
                self._logger, "panel_guvenlik_duvari",
                eylem=request.action, kapi=request.port, durum=reached,
            )
        if before != after or differs:
            self._firewall_changed(before, after)
        return status

    def _fw_ever_checked_locked(self) -> bool:
        return self._fw_seen

    def _firewall_changed(self, before: str | None, after: str | None) -> None:
        """Kural durumu değişti: gerekiyorsa ağ dinleyicisini hemen eşitle, uygulamaya haber ver."""
        state = None
        if before != after:
            try:
                state = self.retry_network()
            except Exception:
                state = None
        if (
            before == FIREWALL_GATE_CHECKING
            and after
            and state is not None
            and network_wanted(state)
        ):
            # Açılışta kural yok/uygun değil: ağ paneli açılmadı, yönetici bilmeli.
            self._emit("uyarı", f"Yerel panel AÇIK: yalnız bu bilgisayardan erişilir. {after}")
        callback = self.on_firewall_change
        if callback is not None:
            try:
                callback()
            except Exception:
                pass

    def _fw_cached(self) -> tuple[Any | None, bool, bool]:
        """``(önbellekteki durum, taze mi, hiç sorgulandı mı)``; alt süreç açmaz."""
        with self._fw_lock:
            fresh = (
                self._fw_checked_at is not None
                and time.monotonic() - self._fw_checked_at < FIREWALL_CACHE_SECONDS
            )
            return self._fw_status, fresh, self._fw_ever_checked_locked()

    def _schedule_firewall_refresh(self) -> None:
        """Kural durumunu arka planda yeniden okur (aynı anda en çok bir sorgu)."""
        with self._fw_lock:
            if self._fw_refreshing:
                return
            self._fw_refreshing = True

        def work() -> None:
            try:
                self.firewall_status(refresh=True)
            except Exception:
                pass
            finally:
                with self._fw_lock:
                    self._fw_refreshing = False

        try:
            threading.Thread(target=work, name="guvenlik-duvari-denetim", daemon=True).start()
        except Exception:
            with self._fw_lock:
                self._fw_refreshing = False

    def _network_gate(self, port: int) -> str | None:
        """Sunucunun ağ dinleyicisi kapısı: kural uygun değilse nedenini döndürür.

        Sunucunun iş parçacığında ve kilit altında çağrılır; bu yüzden alt süreç
        AÇMAZ, yalnız önbelleğe bakar ve eskidiyse arka plan yenilemesi ister.
        Windows dışında (kuralı uygulama yazmıyorsa) engel yoktur.
        """
        if not self.firewall_supported:
            return None
        status, _fresh, checked = self._fw_cached()
        with self._fw_lock:
            stale = (
                self._fw_checked_at is None
                or time.monotonic() - self._fw_checked_at >= FIREWALL_GATE_REFRESH_SECONDS
            )
        if stale:
            self._schedule_firewall_refresh()
        try:
            # Kural AYARLI kapı için yazılır; görünüm (``firewall_view``) de onu
            # kullanır. Üretimde dinlenen kapıyla aynıdır.
            port = int(self.repository.settings.port)
        except Exception:
            port = int(port)
        # Profil sorgusu kural sorgusuyla birlikte başlatılır (kural kurulunca
        # ayrıca beklenmesin); önce kuralın engeli söylenir.
        profile_reason = self._profile_block_reason()
        return firewall_block_reason(status, port, checked=checked) or profile_reason

    # --- ağ profili kapısı (Ortak profilde ağ dinleyicisi açılmaz) -----------

    @property
    def _profile_supported(self) -> bool:
        return self.firewall_supported and callable(
            getattr(self._firewall, "query_network_category", None)
        )

    def _selected_address(self) -> str:
        try:
            return str(self.repository.settings.bind_address or "")
        except Exception:
            return ""

    def network_category(self) -> Any | None:
        """Seçili adresin önbellekteki ağ profili (``firewall.NetworkCategory``).

        Alt süreç AÇMAZ. Hiç sorgulanmadıysa, adres değiştiyse ya da profil
        sorgusu desteklenmiyorsa ``None``; sonuç eskidiyse arka plan yenilemesi
        ister.
        """
        if not self._profile_supported:
            return None
        address = self._selected_address()
        if not address:
            return None
        with self._fw_lock:
            cached = self._profile
        if cached is None or cached[0] != address:
            self._schedule_profile_refresh(address)
            return None
        if time.monotonic() - cached[2] >= NETWORK_PROFILE_REFRESH_SECONDS:
            self._schedule_profile_refresh(address)
        return cached[1]

    def _profile_block_reason(self) -> str | None:
        if not self._profile_supported or not self._selected_address():
            return None
        category = self.network_category()
        if category is None:
            return FIREWALL_PROFILE_CHECKING
        if getattr(category, "value", None) == "ortak":
            return FIREWALL_PROFILE_PUBLIC
        return None  # Özel / Etki alanı; okunamadıysa kanıt yok, uyarı kartta

    def _schedule_profile_refresh(self, address: str) -> None:
        """Ağ profilini arka planda okur (aynı anda en çok bir sorgu)."""
        with self._fw_lock:
            if self._profile_refreshing:
                return
            self._profile_refreshing = True

        def work() -> None:
            try:
                before = self._profile_block_reason_cached()
                try:
                    category = self._firewall.query_network_category(address)
                except Exception:
                    category = firewall.NetworkCategory.UNKNOWN
                with self._fw_lock:
                    previous = self._profile
                    self._profile = (address, category, time.monotonic())
                after = self._profile_block_reason_cached()
                changed = previous is None or previous[0] != address or previous[1] != category
                if before != after:
                    try:
                        state = self.retry_network()
                    except Exception:
                        state = None
                    if after == FIREWALL_PROFILE_PUBLIC and state is not None and network_wanted(state):
                        self._emit("uyarı", f"Yerel panel AÇIK: yalnız bu bilgisayardan erişilir. {after}")
                if changed:
                    callback = self.on_firewall_change
                    if callback is not None:
                        try:
                            callback()
                        except Exception:
                            pass
            finally:
                with self._fw_lock:
                    self._profile_refreshing = False

        try:
            threading.Thread(target=work, name="ag-profili-denetim", daemon=True).start()
        except Exception:
            with self._fw_lock:
                self._profile_refreshing = False

    def _profile_block_reason_cached(self) -> str | None:
        """``_profile_block_reason`` gibi, ama yenileme İSTEMEZ (iş parçacığı içinden)."""
        address = self._selected_address()
        if not address:
            return None
        with self._fw_lock:
            cached = self._profile
        if cached is None or cached[0] != address:
            return FIREWALL_PROFILE_CHECKING
        return FIREWALL_PROFILE_PUBLIC if getattr(cached[1], "value", None) == "ortak" else None

    def firewall_view(self, *, refresh: bool = False, cached_only: bool = False) -> FirewallView:
        """Güvenlik duvarı satırı (durum metni, hangi düğmeler etkin, Linux yönergesi).

        ``cached_only=True`` alt süreç AÇMAZ (arayüz iş parçacığı için): önbellekteki
        sonucu kullanır, sonuç eskiyse arka planda yenilenmesini ister ve hiç
        sorgulanmadıysa "denetleniyor" görünümü döndürür. Yenileme bitince
        ``on_firewall_change`` çağrılır.
        """
        state = self.state()
        supported = self.firewall_supported
        if supported and cached_only:
            status, fresh, checked = self._fw_cached()
            if not fresh:
                self._schedule_firewall_refresh()
            if not checked:
                return FirewallView(
                    FIREWALL_CHECKING, "iyi", "Güvenlik duvarı kuralı denetleniyor…", True
                )
        else:
            status = self.firewall_status(refresh=refresh) if supported else None
        interfaces: tuple[Any, ...] = ()
        # Yönerge metni için adres listesi Linux'ta alt süreç açabilir; yalnız
        # önbellekli görünümde (sistem kontrolü satırı) buna gerek yoktur.
        if not supported and network_wanted(state) and not cached_only:
            try:
                interfaces = tuple(self.local_interfaces())
            except Exception:
                interfaces = ()
        view = firewall_view(
            state, status, supported=supported, backend=self._firewall, interfaces=interfaces
        )
        if refresh and network_wanted(state) and self._profile_supported:
            # "Yeniden denetle": ağ profili de beklemeden yeniden okunur (arka planda;
            # sonuç gelince ``on_firewall_change`` çağrılır).
            address = self._selected_address()
            if address:
                self._schedule_profile_refresh(address)
        return with_profile_note(view, self.network_category() if network_wanted(state) else None)

    def _firewall_change(self, action: str, port: int, run: Callable[[], Any]) -> Any:
        try:
            result = run()
        except Exception as exc:
            result = firewall.FirewallResult(
                False, f"Güvenlik duvarı işlemi başlatılamadı ({type(exc).__name__})."
            )
        started = bool(getattr(result, "ok", False))
        with self._fw_lock:
            self._fw_checked_at = None
            # ``_fw_status`` sıfırlanmaz (ağ kapısı önbelleği kullanmaya devam eder);
            # nesil artar ki istekten önce başlamış bir sorgu sonucu belirlemesin.
            self._fw_request_gen += 1
            self._fw_pending = (
                _FirewallRequest(
                    action, int(port), self._fw_status, self._fw_request_gen, time.monotonic()
                )
                if started
                else None
            )
        log_event(
            self._logger,
            "panel_guvenlik_duvari",
            level="bilgi" if started else "uyarı",
            eylem=action,
            kapi=port,
            durum="istendi" if started else "yapilamadi",
        )
        return result

    def firewall_install(self) -> Any:
        """Kuralı panelin şimdiki kapısı için kurar/günceller (``firewall.FirewallResult``).

        Süreç yönetici değilse uygulama ``--guvenlik-duvari-kur <kapı>`` ile
        yükseltilmiş (UAC) alt süreç olarak başlatılır ve beklenmez: ``ok`` yalnız
        "izin verildi, süreç başladı" demektir; sonuç ``firewall_view(refresh=True)``
        ile okunur. Panel ağa açık değilken kural kurulmaz.
        """
        state = self.state()
        port = int(state.port)
        backend = self._firewall
        if not self.firewall_supported:
            return firewall.FirewallResult(False, firewall.MESSAGE_UNSUPPORTED)
        if not network_wanted(state):
            return firewall.FirewallResult(False, FIREWALL_NOT_OPEN_MESSAGE)

        def run() -> Any:
            if backend.needs_elevation():
                return backend.run_elevated(backend.elevated_install_command(port))
            return backend.install_rule(port)

        return self._firewall_change("kur", port, run)

    def firewall_remove(self) -> Any:
        """Kuralı kaldırır (gerekirse yükseltilmiş alt süreçle); sonuç yine sorguyla okunur."""
        port = int(self.repository.settings.port)
        backend = self._firewall
        if not self.firewall_supported:
            return firewall.FirewallResult(False, firewall.MESSAGE_UNSUPPORTED)
        # Arayüz iş parçacığından çağrılır: alt süreç açılmaz, yalnız TAZE önbelleğe
        # bakılır. Kural zaten yoksa yönetici izni (UAC) boşuna istenmez; önbellek
        # eskiyse silme komutu yine güvenlidir (olmayan kuralı silmek zararsızdır).
        current, fresh, _checked = self._fw_cached()
        if fresh and str(getattr(getattr(current, "state", None), "value", "")) == "yok":
            return firewall.FirewallResult(True, firewall.MESSAGE_ALREADY_ABSENT)

        def run() -> Any:
            if backend.needs_elevation():
                return backend.run_elevated(backend.elevated_remove_command())
            return backend.remove_rule()

        return self._firewall_change("kaldir", port, run)

    # --- izleme ------------------------------------------------------------

    def take_alarm_kind(self) -> str | None:
        """Yeni bir giriş uyarısı varsa türünü bir kez döndürür, yoksa ``None``.

        ``ALARM_SUSTAINED``: son 24 saatte birden çok ağ cihazına dağılmış hatalı
        denemeler sınırı aştı (ağ kilidi; tanınmayan ağ cihazlarını etkiler).
        ``ALARM_SUSTAINED_CLIENT``: tek cihaz 24 saatlik sınırı tek başına aştı
        (yalnız o cihaz kilitlenir). ``ALARM_GLOBAL``: kısa pencereli ağ kilidi
        tetiklendi. ``ALARM_CLIENT``: tek cihaz art arda hata eşiğine ulaştı.
        Birden çoğu beklemedeyse bu sırayla ilki bildirilir, öbürleri de
        tüketilir. İleti metni ``ALARM_MESSAGES[tür]`` ile alınır.
        """
        with self._lock:
            server = self._server
        if server is None:
            return None
        try:
            throttle = server.throttle
            take_kind = getattr(throttle, "take_sustained_alarm_kind", None)
            if callable(take_kind):
                sustained_kind = take_kind()
                sustained_alarm = sustained_kind is not None
            else:
                sustained_kind = None
                sustained_alarm = bool(throttle.take_sustained_alarm())
            global_alarm = bool(throttle.take_global_alarm())
            client_alarm = bool(throttle.take_client_alarm())
        except Exception:
            return None
        if sustained_alarm:
            return ALARM_SUSTAINED_CLIENT if sustained_kind == "adres" else ALARM_SUSTAINED
        if global_alarm:
            return ALARM_GLOBAL
        return ALARM_CLIENT if client_alarm else None

    def take_alarm(self) -> bool:
        """Herhangi bir giriş uyarısı yeni tetiklendiyse bir kez ``True`` döner."""
        return self.take_alarm_kind() is not None

    def take_remote_login(self) -> Any | None:
        """Bir adresin bu çalışmadaki İLK uzak girişi olduysa kaydını bir kez döndürür.

        Kayıt ``client`` / ``when`` alanlıdır; bildirim metni için
        ``remote_login_message`` kullanılır. Yoksa ``None``.
        """
        with self._lock:
            server = self._server
        take = getattr(server, "take_remote_login", None)
        if not callable(take):
            return None
        try:
            return take()
        except Exception:
            return None

    def take_network_failure(self) -> str | None:
        """Ağ dinleyicisi yeni açılamadıysa ya da düştüyse açıklamasını bir kez döndürür.

        Uygulama bunu kritik bildirim olarak gösterir; yerel panel bu sırada
        çalışmaya devam eder. Yoksa ``None``.
        """
        with self._lock:
            server = self._server
        take = getattr(server, "take_network_failure", None)
        if not callable(take):
            return None
        try:
            detail = take()
        except Exception:
            return None
        return f"{NETWORK_FAILURE_PREFIX}{detail}" if detail else None

    def reset_login_throttle(self) -> bool:
        """Panel giriş beklemelerini ve genel kilidi siler (yalnız yerel yönetici).

        Bu bilgisayardan gelen bütün istekler tek deneme anahtarını paylaşır
        (geri döngü): hatalı denemeler doğru parolayı bilen kullanıcıyı da
        bekletir. Bu yöntem bütün adreslerin beklemesini, kendi kilitlerini, ağ
        kilidini ve 24 saatlik deneme sayacını siler; panel çalışmıyorsa ``False``.
        """
        with self._lock:
            server = self._server
            if server is None or not self._running_locked():
                return False
            try:
                server.throttle.reset()
            except Exception:
                return False
            log_event(self._logger, "panel_giris_kilidi_sifirlandi")
            return True

    def _emit(self, level: str, message: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(SchedulerNotice(level, message))
        except Exception:
            pass
