"""Yerel panel sunucusu testleri (Faz 10.3 / 10.5; Faz 11 ağ çekirdeği).

Gerçek sunucu yalnız 127.0.0.1 üzerinde, işletim sisteminin verdiği boş kapıda
(0) açılır; her istemci çağrısı zaman aşımlıdır ve her sunucu ``addCleanup`` ile
durdurulur. Gerçek ses çalınmaz, eşgüdüm için uyku kullanılmaz.

Faz 11 ağ davranışı da GERİ DÖNGÜDE sınanır: ağ dinleyicisi sınama kancasıyla
127.0.0.1'in boş bir kapısında açılır, bağlantının "karşı adresi" enjekte
edilir (bkz. ``NetworkMixin``). 127.0.0.1 dışında hiçbir adres dinlenmez.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime
import errno
import http.client
import json
import logging
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from okul_zili import remote_access, remote_panel
from okul_zili.remote_access import (
    RISK_TEXT_VERSION,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    PanelThrottle,
    RemoteAccessRepository,
    RemoteAccessSettings,
    SessionStore,
    generate_password,
)
from okul_zili.remote_panel import PanelServer, self_test
from okul_zili.services import DRILL_SOUNDS, CONFIRM_SOUNDS, ServiceResult, StatusSnapshot
from tests.test_services import ServiceTestCase


TIMEOUT = 5.0
HOST = "127.0.0.1"
PASSWORD = "dogru-parola-2026"
# Sınamalarda panelin "seçili ağ adresi" (uydurma; bu adres gerçekte dinlenmez).
LAN = "192.168.1.10"
XSS = "<script>alert(1)</script>\"'&"

SECURITY_HEADERS = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "x-frame-options": "DENY",
    "content-security-policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
}

_UNSET = object()


class ManualClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeRepository:
    """``PanelServer``'ın kullandığı iki üyeyi taşır; PBKDF2 koşmaz."""

    def __init__(self) -> None:
        self.panel_enabled = True
        self.verified: list[object] = []

    def verify_password(self, password: object) -> bool:
        self.verified.append(password)
        return password == PASSWORD


def snapshot(**changes: object) -> StatusSnapshot:
    base = StatusSnapshot(
        school_name="Deneme Anadolu Lisesi",
        server_time="2026-11-30T10:00:00",
        version="9.9.9",
        next_event_label="3. ders giriş",
        next_event_time="2026-11-30T10:12:05",
        playing_label=None,
        playing_source=None,
        playing_since=None,
        playing_protected=False,
        muted_today=False,
        paused=False,
        deferral_remaining_count=3,
        deferral_remaining_minutes=25,
        notices=(),
    )
    return replace(base, **changes)  # type: ignore[arg-type]


class FakeService:
    def __init__(self) -> None:
        self.snapshot = snapshot()
        self.calls: list[tuple] = []
        self.result = ServiceResult(True, "tamam", "İşlem yapıldı.")
        self.status_error: Exception | None = None
        self.action_error: Exception | None = None

    def status(self) -> StatusSnapshot:
        if self.status_error is not None:
            raise self.status_error
        return self.snapshot

    def _record(self, *call: object) -> ServiceResult:
        self.calls.append(call)
        if self.action_error is not None:
            raise self.action_error
        return self.result

    def ring(self, actor, sound_id, **kwargs):
        return self._record("ring", actor, sound_id, kwargs)

    def stop_audio(self, actor, **kwargs):
        return self._record("stop_audio", actor, kwargs)

    def set_muted_today(self, actor, muted):
        return self._record("set_muted_today", actor, muted)

    def set_paused(self, actor, paused):
        return self._record("set_paused", actor, paused)

    def defer_next(self, actor, minutes=5):
        return self._record("defer_next", actor, minutes)


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class Reply:
    def __init__(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.status = status
        self.headers = [(name.lower(), value) for name, value in headers]
        self.body = body

    def header(self, name: str) -> str | None:
        values = [value for key, value in self.headers if key == name.lower()]
        return values[0] if values else None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


def parse_raw(data: bytes) -> Reply:
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers = [tuple(part.strip() for part in line.split(":", 1)) for line in lines[1:]]
    return Reply(status, headers, body)  # type: ignore[arg-type]


class PanelMixin:
    """Sunucu kurma ve istek yardımcıları."""

    def start_panel(self, service: object, repository: object, **options: object) -> PanelServer:
        self.log_handler = _ListHandler()
        logger = logging.Logger(f"okul-zili-panel-test-{id(self)}")
        logger.addHandler(self.log_handler)
        server = PanelServer(service, repository, logger, port=0, **options)  # type: ignore[arg-type]
        self.addCleanup(server.stop)  # type: ignore[attr-defined]
        self.assertTrue(server.start(), server.last_error)  # type: ignore[attr-defined]
        return server

    @property
    def port(self) -> int:
        address = self.server.address  # type: ignore[attr-defined]
        assert address is not None
        return address[1]

    @property
    def origin(self) -> str:
        return f"http://{HOST}:{self.port}"

    def request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        host: object = _UNSET,
        cookie: str | None = None,
    ) -> Reply:
        sent = dict(headers or {})
        if host is _UNSET:
            sent["Host"] = f"{HOST}:{self.port}"
        elif host is not None:
            sent["Host"] = str(host)
        if cookie is not None:
            sent["Cookie"] = cookie
        connection = http.client.HTTPConnection(HOST, self.port, timeout=TIMEOUT)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in sent.items():
                connection.putheader(name, value)
            if body is not None and "Content-Length" not in sent:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            return Reply(response.status, response.getheaders(), response.read())
        finally:
            connection.close()

    def post(
        self,
        path: str,
        fields: dict[str, str],
        *,
        cookie: str | None = None,
        origin: object = _UNSET,
        referer: str | None = None,
        content_type: str = "application/x-www-form-urlencoded",
        host: object = _UNSET,
    ) -> Reply:
        headers = {"Content-Type": content_type}
        if origin is _UNSET:
            headers["Origin"] = self.origin
        elif origin is not None:
            headers["Origin"] = str(origin)
        if referer is not None:
            headers["Referer"] = referer
        return self.request(
            "POST",
            path,
            body=urlencode(fields).encode("ascii"),
            headers=headers,
            host=host,
            cookie=cookie,
        )

    def raw(self, data: bytes) -> bytes:
        with socket.create_connection((HOST, self.port), timeout=TIMEOUT) as client:
            client.settimeout(TIMEOUT)
            chunks: list[bytes] = []
            try:
                client.sendall(data)
            except ConnectionError:
                return b""
            while True:
                try:
                    chunk = client.recv(4096)
                except ConnectionError:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)

    def open_session(self) -> tuple[str, str]:
        """Parola doğrulamadan geçerli bir oturum açar: (çerez, csrf)."""
        session = self.server.sessions.create(HOST)  # type: ignore[attr-defined]
        return f"oz_panel={session.session_id}", session.csrf_token

    def assert_security_headers(self, reply: Reply) -> None:
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(value, reply.header(name), name)  # type: ignore[attr-defined]
        self.assertIn("charset=utf-8", reply.header("content-type") or "")  # type: ignore[attr-defined]
        self.assertIsNone(reply.header("server"))  # type: ignore[attr-defined]
        self.assertEqual(str(len(reply.body)), reply.header("content-length"))  # type: ignore[attr-defined]
        self.assertEqual("close", reply.header("connection"))  # type: ignore[attr-defined]

    def log_text(self) -> str:
        return "\n".join(self.log_handler.lines)

    def log_records(self, event: str) -> list[dict[str, object]]:
        records = [json.loads(line) for line in self.log_handler.lines]
        return [item for item in records if item.get("olay") == event]


class PanelTestCase(PanelMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.service = FakeService()
        self.repository = FakeRepository()
        self.clock = ManualClock()
        self.throttle = PanelThrottle(clock=self.clock)
        self.sessions = SessionStore(clock=self.clock)
        self.server = self.start_panel(
            self.service,
            self.repository,
            throttle=self.throttle,
            sessions=self.sessions,
            clock=self.clock,
        )


class LoginTests(PanelTestCase):
    def test_login_page_shows_only_a_password_field(self) -> None:
        reply = self.request("GET", "/giris")
        self.assertEqual(200, reply.status)
        self.assert_security_headers(reply)
        text = reply.text
        self.assertIn('<html lang="tr">', text)
        self.assertEqual(1, text.count("<input"))
        self.assertIn('type="password"', text)
        self.assertIn('autocomplete="off"', text)
        # Kimlik doğrulamadan önce okul adı, sürüm ya da durum görünmez.
        self.assertNotIn(self.service.snapshot.school_name, text)
        self.assertNotIn(self.service.snapshot.version, text)
        self.assertNotIn("Okul Zili", text)
        self.assertNotIn("<script", text)

    def test_successful_login_sets_hardened_cookie_and_opens_panel(self) -> None:
        reply = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual(303, reply.status)
        self.assertEqual("/", reply.header("location"))
        self.assert_security_headers(reply)
        cookie = reply.header("set-cookie") or ""
        self.assertRegex(cookie, r"^oz_panel=[A-Za-z0-9_-]{40,}; HttpOnly; SameSite=Strict; Path=/$")
        self.assertNotIn("max-age", cookie.lower())
        self.assertNotIn("expires", cookie.lower())
        panel = self.request("GET", "/", cookie=cookie.split(";")[0])
        self.assertEqual(200, panel.status)
        self.assertIn("Deneme Anadolu Lisesi", panel.text)
        self.assertIn("Zil bilgisayarının saati", panel.text)
        self.assertEqual(1, self.sessions.count())

    def test_wrong_password_is_refused_without_cookie(self) -> None:
        reply = self.post("/giris", {"parola": "yanlis-parola-123"})
        self.assertEqual(303, reply.status)
        self.assertEqual("/giris?m=hatali", reply.header("location"))
        self.assertIsNone(reply.header("set-cookie"))
        self.assertEqual(0, self.sessions.count())
        page = self.request("GET", "/giris?m=hatali")
        self.assertIn("Parola hatalı.", page.text)

    def test_login_message_code_is_never_reflected(self) -> None:
        page = self.request("GET", "/giris?m=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertEqual(200, page.status)
        self.assertNotIn("alert", page.text)

    def test_per_client_backoff_refuses_even_the_right_password(self) -> None:
        for _ in range(5):
            self.assertEqual(
                "/giris?m=hatali", self.post("/giris", {"parola": "yanlis"}).header("location")
            )
        attempts = len(self.repository.verified)
        blocked = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual("/giris?m=bekle", blocked.header("location"))
        self.assertIsNone(blocked.header("set-cookie"))
        # Bekleme sırasında parola hiç denenmez.
        self.assertEqual(attempts, len(self.repository.verified))
        page = self.request("GET", "/giris?m=bekle")
        self.assertIn("saniye bekleyin", page.text)
        self.clock.advance(3)
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))

    def test_network_lockout_raises_alarm_but_never_locks_this_computer(self) -> None:
        # Faz 11 (K6): ağ adreslerinin hatalı denemeleri ağ kilidini kurar ve uyarı
        # üretir; zil bilgisayarının kendi girişi bundan etkilenmez. Tanınmayan
        # ağ adresinin kilitlendiği NetworkAccessTests içinde sınanır.
        for index in range(11):
            self.throttle.attempt(f"10.0.0.{index}", lambda: False)
        self.assertTrue(self.server.throttle.take_global_alarm())
        self.assertGreater(self.throttle.global_lockout_remaining, 0)
        self.assertGreater(self.throttle.wait_seconds("10.0.0.200"), 0)
        reply = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual("/", reply.header("location"))
        self.assertIsNotNone(reply.header("set-cookie"))
        self.assertIn("geçici olarak kapatıldı", self.request("GET", "/giris?m=kilitli").text)

    def test_single_address_brute_force_over_http_raises_client_alarm(self) -> None:
        # Gerçek istemci yolu: her istek 127.0.0.1'den gelir. Genel kilide hiç
        # ulaşılamaz; süren deneme adres başı uyarıyla görünür olur.
        failures = 0
        for _ in range(60):
            location = self.post("/giris", {"parola": "yanlis-tahmin"}).header("location")
            if location == "/giris?m=hatali":
                failures += 1
                if failures == remote_access.CLIENT_ALARM_FAILURES:
                    break
                self.assertFalse(self.throttle.take_client_alarm(), failures)
            else:
                self.assertEqual("/giris?m=bekle", location)
            self.clock.advance(max(1, self.throttle.wait_seconds(HOST)))
        self.assertEqual(remote_access.CLIENT_ALARM_FAILURES, failures)
        self.assertEqual(0, self.throttle.global_trip_count)
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertTrue(self.throttle.take_client_alarm())
        self.assertFalse(self.throttle.take_client_alarm())
        self.assertEqual(
            remote_access.CLIENT_ALARM_FAILURES,
            len([item for item in self.log_records("panel_giris") if item["sonuc"] == "hatali"]),
        )

    def test_every_loopback_source_shares_the_http_login_backoff(self) -> None:
        # Başka geri döngü adreslerinden yapılmış beş hata, 127.0.0.1'den gelen
        # gerçek HTTP girişini de bekletir (adres döndürme yeni hak getirmez).
        for index in range(5):
            self.throttle.attempt(f"127.0.9.{index + 1}", lambda: False)
        blocked = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual("/giris?m=bekle", blocked.header("location"))
        self.assertEqual([], self.repository.verified)
        self.assertIn("saniye bekleyin", self.request("GET", "/giris?m=bekle").text)

    def test_sustained_failures_over_http_lock_logins_and_raise_alarm(self) -> None:
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        failures = 0
        for _ in range(limit * 3):
            location = self.post("/giris", {"parola": "yanlis-tahmin"}).header("location")
            if location == "/giris?m=hatali":
                failures += 1
                if failures == limit:
                    break
            self.clock.advance(max(1, self.throttle.wait_seconds(HOST)))
        self.assertEqual(limit, failures)
        self.assertTrue(self.throttle.take_sustained_alarm())
        attempts = len(self.repository.verified)
        self.assertEqual(
            "/giris?m=kilitli", self.post("/giris", {"parola": PASSWORD}).header("location")
        )
        self.assertEqual(attempts, len(self.repository.verified))

    def test_refused_login_flood_cannot_hide_a_drill_sound_attempt(self) -> None:
        # Oturumsuz süreç güvenlik kovasını "bekle" kayıtlarıyla doldurur;
        # oturum içi ret (tatbikat sesi denemesi) kendi kovasına yazılır.
        for _ in range(5):
            self.post("/giris", {"parola": "yanlis-tahmin"})
        for _ in range(remote_panel.LOG_BURST + 5):
            self.assertEqual(
                "/giris?m=bekle", self.post("/giris", {"parola": "x"}).header("location")
            )
        self.assertEqual(
            remote_panel.LOG_BURST,
            [item["sonuc"] for item in self.log_records("panel_giris")].count("bekle"),
        )
        cookie, csrf = self.open_session()
        reply = self.post("/eylem/zil", {"csrf": csrf, "ses": "tatbikat_deprem"}, cookie=cookie)
        self.assertEqual(303, reply.status)
        self.assertEqual([], self.service.calls)
        records = self.log_records("panel_ses_reddi")
        self.assertEqual(1, len(records))
        self.assertEqual("tatbikat_deprem", records[0]["ses"])
        self.assertEqual(HOST, records[0]["kaynak"])

    def test_session_reject_bucket_is_itself_rate_limited(self) -> None:
        cookie, csrf = self.open_session()
        for _ in range(remote_panel.LOG_BURST + 5):
            self.post("/eylem/zil", {"csrf": csrf, "ses": "tatbikat_deprem"}, cookie=cookie)
        self.assertEqual(remote_panel.LOG_BURST, len(self.log_records("panel_ses_reddi")))
        # Oturum kovası dolu olsa da giriş reddi kovası kendi hakkını korur.
        for _ in range(5):
            self.post("/giris", {"parola": "yanlis-tahmin"})
        self.post("/giris", {"parola": "x"})
        self.assertEqual("bekle", self.log_records("panel_giris")[-1]["sonuc"])

    def test_noise_flood_cannot_suppress_the_login_audit_trail(self) -> None:
        # Kimliği doğrulanmamış ret seli (404) gürültü kovasını doldurur; giriş
        # ve çıkış kayıtları yine yazılır.
        for _ in range(remote_panel.LOG_BURST + 5):
            self.assertEqual(404, self.request("GET", "/yok").status)
        self.assertEqual(remote_panel.LOG_BURST, len(self.log_records("panel_istek_reddi")))
        for _ in range(4):
            self.post("/giris", {"parola": "yanlis-tahmin"})
        reply = self.post("/giris", {"parola": PASSWORD})
        cookie = (reply.header("set-cookie") or "").split(";")[0]
        csrf = re.search(r'name="csrf" value="([^"]+)"', self.request("GET", "/", cookie=cookie).text)
        assert csrf is not None
        self.post("/eylem/zil", {"csrf": csrf.group(1), "ses": "tatbikat_deprem"}, cookie=cookie)
        self.post("/cikis", {"csrf": csrf.group(1)}, cookie=cookie)
        self.assertEqual(
            ["hatali"] * 4 + ["tamam"],
            [item["sonuc"] for item in self.log_records("panel_giris")],
        )
        self.assertEqual({HOST}, {item["kaynak"] for item in self.log_records("panel_giris")})
        self.assertEqual(1, len(self.log_records("panel_ses_reddi")))
        self.assertEqual(1, len(self.log_records("panel_cikis")))

    def test_refused_login_flood_is_limited_without_hiding_tried_logins(self) -> None:
        # Parolası denenmeyen girişler (bekle) kendi kovasında seyreltilir;
        # sonraki denenmiş giriş yine yazılır.
        for _ in range(5):
            self.post("/giris", {"parola": "yanlis-tahmin"})
        for _ in range(remote_panel.LOG_BURST + 10):
            self.assertEqual(
                "/giris?m=bekle", self.post("/giris", {"parola": PASSWORD}).header("location")
            )
        results = [item["sonuc"] for item in self.log_records("panel_giris")]
        self.assertEqual(5, results.count("hatali"))
        self.assertEqual(remote_panel.LOG_BURST, results.count("bekle"))
        self.clock.advance(remote_access.PANEL_DELAY_CAP_SECONDS)
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))
        self.assertEqual("tamam", self.log_records("panel_giris")[-1]["sonuc"])
        # Güvenlik kovası dolu olsa da gürültü kovası kendi hakkını korur.
        self.assertEqual(404, self.request("GET", "/yok").status)
        self.assertEqual(1, len(self.log_records("panel_istek_reddi")))

    def test_login_requires_same_origin_and_does_not_touch_throttle(self) -> None:
        reply = self.post("/giris", {"parola": PASSWORD}, origin="http://saldirgan.example")
        self.assertEqual(403, reply.status)
        self.assertEqual([], self.repository.verified)
        self.assertEqual(0, self.sessions.count())

    def test_new_login_drops_the_previous_session(self) -> None:
        first = (self.post("/giris", {"parola": PASSWORD}).header("set-cookie") or "").split(";")[0]
        second = (
            self.post("/giris", {"parola": PASSWORD}, cookie=first).header("set-cookie") or ""
        ).split(";")[0]
        self.assertNotEqual(first, second)
        self.assertEqual(303, self.request("GET", "/", cookie=first).status)
        self.assertEqual(200, self.request("GET", "/", cookie=second).status)

    def test_logout_ends_session_and_clears_cookie(self) -> None:
        cookie, csrf = self.open_session()
        reply = self.post("/cikis", {"csrf": csrf}, cookie=cookie)
        self.assertEqual(303, reply.status)
        self.assertEqual("/giris?m=cikis", reply.header("location"))
        self.assertIn("oz_panel=;", reply.header("set-cookie") or "")
        self.assertEqual(303, self.request("GET", "/", cookie=cookie).status)
        self.assertEqual(401, self.request("GET", "/durum.json", cookie=cookie).status)

    def test_logged_in_user_is_sent_from_login_page_to_panel(self) -> None:
        cookie, _ = self.open_session()
        reply = self.request("GET", "/giris", cookie=cookie)
        self.assertEqual((303, "/"), (reply.status, reply.header("location")))

    def test_secrets_never_reach_the_log(self) -> None:
        self.post("/giris", {"parola": "yanlis-gizli-parola"})
        reply = self.post("/giris", {"parola": PASSWORD})
        session_id = (reply.header("set-cookie") or "").split(";")[0].split("=", 1)[1]
        cookie, csrf = self.open_session()
        self.post("/eylem/zil", {"csrf": csrf, "ses": "ogrenci"}, cookie=cookie)
        self.post("/eylem/zil", {"csrf": "yanlis-belirtec", "ses": "ogrenci"}, cookie=cookie)
        log = self.log_text()
        self.assertIn("panel_giris", log)
        for secret in (PASSWORD, "yanlis-gizli-parola", session_id, csrf, "yanlis-belirtec"):
            self.assertNotIn(secret, log)
        self.assertNotIn(cookie.split("=", 1)[1], log)


class BlockingRepository(FakeRepository):
    """Doğrulamayı sınamanın izin verdiği ana kadar bekletir (yavaş PBKDF2 yerine)."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def verify_password(self, password: object) -> bool:
        self.entered.set()
        self.release.wait(TIMEOUT)
        return super().verify_password(password)


class PasswordChangeRaceTests(PanelMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.repository = BlockingRepository()
        self.addCleanup(self.repository.release.set)
        self.server = self.start_panel(FakeService(), self.repository)

    def _login_in_background(self) -> tuple[threading.Thread, list[Reply]]:
        replies: list[Reply] = []

        def login() -> None:
            try:
                replies.append(self.post("/giris", {"parola": PASSWORD}))
            except (OSError, http.client.HTTPException):
                # Sunucu durdurulursa bağlantı yanıtsız kapanır.
                pass

        worker = threading.Thread(target=login, daemon=True)
        worker.start()
        self.assertTrue(self.repository.entered.wait(TIMEOUT))
        return worker, replies

    def test_login_verified_across_a_password_change_gets_no_session(self) -> None:
        # Giriş eski parolayı doğrularken parola değişir: PanelController
        # yeni kaydı yazıp ``invalidate_all`` çağırır. Doğrulaması süren giriş
        # bundan SONRA oturum açmaya çalışır ve reddedilmelidir.
        worker, replies = self._login_in_background()
        self.server.sessions.invalidate_all()
        self.repository.release.set()
        worker.join(TIMEOUT)
        self.assertFalse(worker.is_alive())
        reply = replies[0]
        self.assertEqual((303, "/giris?m=degisti"), (reply.status, reply.header("location")))
        self.assertIsNone(reply.header("set-cookie"))
        self.assertEqual(0, self.server.sessions.count())
        self.assertEqual(["degisti"], [item["sonuc"] for item in self.log_records("panel_giris")])
        self.assertEqual("uyarı", self.log_records("panel_giris")[0]["seviye"])
        self.assertIn("yeniden giriş yapın", self.request("GET", "/giris?m=degisti").text)
        # Sonraki giriş (yeni kuşakta) olağan çalışır.
        reply = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual((303, "/"), (reply.status, reply.header("location")))
        self.assertEqual(1, self.server.sessions.count())

    def test_login_verified_across_a_stop_gets_no_session(self) -> None:
        worker, replies = self._login_in_background()
        sessions = self.server.sessions
        self.server.stop()
        self.repository.release.set()
        worker.join(TIMEOUT)
        self.assertFalse(worker.is_alive())
        self.assertEqual([], [reply.header("set-cookie") for reply in replies if reply.header("set-cookie")])
        self.assertEqual(0, sessions.count())

    def test_real_controller_password_change_bumps_the_generation(self) -> None:
        from okul_zili.panel_control import PanelController

        with tempfile.TemporaryDirectory() as directory:
            logger = logging.Logger("okul-zili-panel-yaris")
            logger.addHandler(logging.NullHandler())
            created: list[PanelServer] = []

            def factory(service: object, repository: object, log: object, port: int) -> PanelServer:
                server = PanelServer(service, repository, log, port=0)  # type: ignore[arg-type]
                created.append(server)
                return server

            controller = PanelController(
                FakeService(), Path(directory), logger, server_factory=factory
            )
            self.addCleanup(controller.stop)
            controller.set_password(generate_password())
            self.assertTrue(controller.set_enabled(True).running)
            sessions = created[0].sessions
            generation = sessions.generation
            sessions.create(HOST)
            controller.set_password(generate_password())
            self.assertEqual(generation + 1, sessions.generation)
            self.assertEqual(0, sessions.count())
            self.assertIsNone(sessions.create_if_current(HOST, generation))


class AccessControlTests(PanelTestCase):
    def test_unauthenticated_panel_redirects_and_status_is_401(self) -> None:
        panel = self.request("GET", "/")
        self.assertEqual((303, "/giris"), (panel.status, panel.header("location")))
        self.assertEqual(b"", panel.body)
        status = self.request("GET", "/durum.json")
        self.assertEqual(401, status.status)
        self.assertEqual({"hata": "oturum"}, json.loads(status.body))
        self.assertNotIn(b"Deneme", status.body)
        forged = self.request("GET", "/", cookie="oz_panel=" + "A" * 43)
        self.assertEqual(303, forged.status)

    def test_unauthenticated_action_is_redirected_and_not_executed(self) -> None:
        reply = self.post("/eylem/zil", {"csrf": "x", "ses": "ogrenci"})
        self.assertEqual((303, "/giris?m=oturum"), (reply.status, reply.header("location")))
        self.assertEqual([], self.service.calls)

    def test_wrong_host_is_421_with_empty_body_before_authentication(self) -> None:
        cookie, csrf = self.open_session()
        hosts = (
            "saldirgan.example",
            f"saldirgan.example:{self.port}",
            HOST,
            f"{HOST}:{self.port + 1}",
            f"LOCALHOST:{self.port}",
            f"127.0.0.1.saldirgan.example:{self.port}",
            f"[::1]:{self.port}",
            "",
            None,
        )
        for host in hosts:
            with self.subTest(host=host):
                # Geçerli oturum çerezi olsa da yanıt 421'dir ve hiçbir şey sızmaz.
                reply = self.request("GET", "/", host=host, cookie=cookie)
                self.assertEqual(421, reply.status)
                self.assertEqual(b"", reply.body)
                self.assert_security_headers(reply)
                self.assertIsNone(reply.header("location"))
        # Host denetimi yöntemden ve oturumdan önce gelir.
        self.assertEqual(421, self.request("DELETE", "/", host="saldirgan.example").status)
        posted = self.post(
            "/eylem/zil", {"csrf": csrf, "ses": "ogrenci"}, cookie=cookie, host="saldirgan.example"
        )
        self.assertEqual(421, posted.status)
        self.assertEqual([], self.service.calls)
        doubled = parse_raw(
            self.raw(
                f"GET /giris HTTP/1.1\r\nHost: {HOST}:{self.port}\r\nHost: saldirgan.example\r\n\r\n".encode()
            )
        )
        self.assertEqual(421, doubled.status)

    def test_localhost_name_is_accepted(self) -> None:
        reply = self.request("GET", "/giris", host=f"localhost:{self.port}")
        self.assertEqual(200, reply.status)
        cookie, csrf = self.open_session()
        posted = self.post(
            "/eylem/ertele",
            {"csrf": csrf},
            cookie=cookie,
            host=f"localhost:{self.port}",
            origin=f"http://localhost:{self.port}",
        )
        self.assertEqual(303, posted.status)
        self.assertEqual(1, len(self.service.calls))
        # Host ile Origin aynı adı taşımalıdır.
        mixed = self.post(
            "/eylem/durdur", {"csrf": csrf}, cookie=cookie, host=f"localhost:{self.port}"
        )
        self.assertEqual(403, mixed.status)

    def test_missing_or_wrong_csrf_token_is_403(self) -> None:
        cookie, csrf = self.open_session()
        other = self.sessions.create(HOST)
        for fields in (
            {"ses": "ogrenci"},
            {"csrf": "", "ses": "ogrenci"},
            {"csrf": "yanlis", "ses": "ogrenci"},
            {"csrf": other.csrf_token, "ses": "ogrenci"},
            {"csrf": csrf + "x", "ses": "ogrenci"},
        ):
            with self.subTest(fields=fields):
                reply = self.post("/eylem/zil", fields, cookie=cookie)
                self.assertEqual(403, reply.status)
                self.assert_security_headers(reply)
        for path in ("/eylem/durdur", "/eylem/sustur", "/eylem/ertele", "/cikis"):
            with self.subTest(path=path):
                self.assertEqual(403, self.post(path, {"hedef": "ac"}, cookie=cookie).status)
        self.assertEqual([], self.service.calls)
        self.assertEqual(200, self.request("GET", "/", cookie=cookie).status)

    def test_origin_and_referer_rules(self) -> None:
        cookie, csrf = self.open_session()
        fields = {"csrf": csrf}
        refused = (
            {"origin": "http://saldirgan.example"},
            {"origin": f"https://{HOST}:{self.port}"},
            {"origin": f"http://{HOST}:{self.port + 1}"},
            {"origin": f"http://localhost:{self.port}"},
            {"origin": "null"},
            {"origin": f"http://{HOST}:{self.port}/"},
            # İkisi de yok.
            {"origin": None},
            {"origin": None, "referer": "http://saldirgan.example/"},
            {"origin": None, "referer": f"http://{HOST}:{self.port}.saldirgan.example/"},
            {"origin": None, "referer": f"http://{HOST}:{self.port}0/"},
            # Origin varsa Referer onu kurtaramaz.
            {"origin": "http://saldirgan.example", "referer": f"http://{HOST}:{self.port}/"},
        )
        for options in refused:
            with self.subTest(options=options):
                reply = self.post("/eylem/ertele", fields, cookie=cookie, **options)  # type: ignore[arg-type]
                self.assertEqual(403, reply.status)
                self.assert_security_headers(reply)
        self.assertEqual([], self.service.calls)
        accepted = self.post(
            "/eylem/ertele", fields, cookie=cookie, origin=None, referer=f"{self.origin}/"
        )
        self.assertEqual(303, accepted.status)
        self.assertEqual(1, len(self.service.calls))

    def test_form_content_type_is_required(self) -> None:
        cookie, csrf = self.open_session()
        for content_type in ("text/plain", "multipart/form-data; boundary=x", "application/json"):
            with self.subTest(content_type=content_type):
                reply = self.post(
                    "/eylem/ertele", {"csrf": csrf}, cookie=cookie, content_type=content_type
                )
                self.assertEqual(415, reply.status)
        self.assertEqual([], self.service.calls)

    def test_session_expires_with_injected_clock(self) -> None:
        cookie, csrf = self.open_session()
        self.clock.advance(14 * 60)
        self.assertEqual(200, self.request("GET", "/", cookie=cookie).status)
        # Kendiliğinden durum yoklaması boşta kalma süresini uzatmaz.
        self.clock.advance(10 * 60)
        self.assertEqual(200, self.request("GET", "/durum.json", cookie=cookie).status)
        self.clock.advance(6 * 60)
        self.assertEqual(401, self.request("GET", "/durum.json", cookie=cookie).status)
        self.assertEqual(303, self.request("GET", "/", cookie=cookie).status)
        expired = self.post("/eylem/zil", {"csrf": csrf, "ses": "ogrenci"}, cookie=cookie)
        self.assertEqual((303, "/giris?m=oturum"), (expired.status, expired.header("location")))
        self.assertEqual([], self.service.calls)

    def test_absolute_session_limit(self) -> None:
        cookie, _ = self.open_session()
        for _ in range(8 * 6):
            self.clock.advance(10 * 60 - 1)
            self.request("GET", "/", cookie=cookie)
        self.clock.advance(8 * 60)
        self.assertEqual(303, self.request("GET", "/", cookie=cookie).status)

    def test_disabled_setting_closes_running_panel(self) -> None:
        cookie, _ = self.open_session()
        self.repository.panel_enabled = False
        for path in ("/", "/giris", "/durum.json", "/panel.css"):
            with self.subTest(path=path):
                reply = self.request("GET", path, cookie=cookie)
                self.assertEqual(503, reply.status)
                self.assert_security_headers(reply)
                self.assertNotIn("Deneme", reply.text)

    def test_non_loopback_peer_is_refused_at_connection_level(self) -> None:
        inner = self.server._server
        assert inner is not None
        for address in ("10.0.0.5", "192.168.1.20", "8.8.8.8", "::1", "", "0127.0.0.1"):
            with self.subTest(address=address):
                self.assertFalse(inner.verify_request(None, (address, 5000)))
        self.assertTrue(inner.verify_request(None, ("127.0.0.1", 5000)))


class NetworkRepository(FakeRepository):
    """Ağ ayarı taşıyan sahte depo: ``PanelServer`` ayarı her bağlantıda canlı okur."""

    def __init__(
        self,
        scope: str = SCOPE_NETWORK,
        allowlist: tuple[str, ...] = (),
        bind_address: str = LAN,
    ) -> None:
        super().__init__()
        self.settings = RemoteAccessSettings(
            enabled=True,
            scope=scope,
            allowlist=tuple(allowlist),
            bind_address=bind_address,
            consent_version=RISK_TEXT_VERSION,
            consent_at="2026-11-28T10:00:00+03:00",
        )

    @property
    def effective_scope(self) -> str:
        return remote_access.effective_scope(self.settings)

    def change(self, **changes: object) -> None:
        self.settings = replace(self.settings, **changes)  # type: ignore[arg-type]


class NetworkMixin(PanelMixin):
    """Ağ davranışını GERİ DÖNGÜDE sınar.

    Bu makinede 127.0.0.1 dışında hiçbir adres dinlenmez: ``network_bind``
    kancası ağ dinleyicisini 127.0.0.1'in boş bir kapısında açar,
    ``peer_resolver`` o dinleyiciye gelen bağlantının "karşı adresini"
    ``self.peer`` olarak bildirir, ``address_lister`` bu bilgisayarın
    adreslerini ``self.present`` listesinden verir.
    """

    def network_options(self) -> dict[str, object]:
        self.peer = "192.168.1.20"
        self.present: object = [LAN]
        self.bind_error: OSError | None = None
        self.bind_requests: list[tuple[str, int]] = []
        return dict(
            network_bind=self._bind,
            peer_resolver=self._resolve,
            address_lister=self._list_addresses,
            network_retry_seconds=0.0,
        )

    def _bind(self, host: str, port: int) -> tuple[str, int]:
        self.bind_requests.append((host, port))
        if self.bind_error is not None:
            raise self.bind_error
        return (HOST, 0)

    def _resolve(self, address: tuple, listener: str) -> str:
        return self.peer if listener == remote_panel.LISTENER_NETWORK else str(address[0])

    def _list_addresses(self) -> object:
        # ``None`` = adres tablosu okunamadı; boş demet = okundu, okul ağı adresi yok.
        if isinstance(self.present, Exception):
            raise self.present
        if self.present is None:
            return None
        return tuple(self.present)  # type: ignore[arg-type]

    @property
    def lan_port(self) -> int:
        url = self.server.network_url  # type: ignore[attr-defined]
        assert url is not None, self.server.network_state  # type: ignore[attr-defined]
        return int(url.rsplit(":", 1)[1])

    @property
    def lan_origin(self) -> str:
        return f"http://{self.server.network_state.address}:{self.lan_port}"  # type: ignore[attr-defined]

    def lan_request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        host: object = _UNSET,
        cookie: str | None = None,
    ) -> Reply:
        port = self.lan_port
        sent = dict(headers or {})
        if host is _UNSET:
            sent["Host"] = self.lan_origin[len("http://") :]
        elif host is not None:
            sent["Host"] = str(host)
        if cookie is not None:
            sent["Cookie"] = cookie
        connection = http.client.HTTPConnection(HOST, port, timeout=TIMEOUT)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in sent.items():
                connection.putheader(name, value)
            if body is not None:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            return Reply(response.status, response.getheaders(), response.read())
        finally:
            connection.close()

    def lan_post(
        self,
        path: str,
        fields: dict[str, str],
        *,
        cookie: str | None = None,
        origin: object = _UNSET,
        headers: dict[str, str] | None = None,
    ) -> Reply:
        sent = {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
        if origin is _UNSET:
            sent["Origin"] = self.lan_origin
        elif origin is not None:
            sent["Origin"] = str(origin)
        return self.lan_request(
            "POST", path, body=urlencode(fields).encode("ascii"), headers=sent, cookie=cookie
        )

    def lan_raw(self, data: bytes, port: int | None = None) -> bytes:
        with socket.create_connection((HOST, port or self.lan_port), timeout=TIMEOUT) as client:
            client.settimeout(TIMEOUT)
            chunks: list[bytes] = []
            try:
                client.sendall(data)
            except ConnectionError:
                return b""
            while True:
                try:
                    chunk = client.recv(4096)
                except ConnectionError:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)

    def lan_login(self) -> str:
        reply = self.lan_post("/giris", {"parola": PASSWORD})
        self.assertEqual("/", reply.header("location"))  # type: ignore[attr-defined]
        return (reply.header("set-cookie") or "").split(";")[0]

    def wait_for(self, condition, message: str = "koşul gerçekleşmedi") -> None:
        """Sunucunun bakım döngüsünü (0,2 sn) süre sınırıyla bekler."""
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            if condition():
                return
            threading.Event().wait(0.02)
        self.fail(message)  # type: ignore[attr-defined]

    def assert_port_closed(self, port: int) -> None:
        with self.assertRaises(OSError):  # type: ignore[attr-defined]
            socket.create_connection((HOST, port), timeout=0.5).close()


class NetworkPanelCase(NetworkMixin, unittest.TestCase):
    SCOPE = SCOPE_NETWORK
    ALLOWLIST: tuple[str, ...] = ()
    OPTIONS: dict[str, object] = {}

    def setUp(self) -> None:
        self.service = FakeService()
        self.repository = NetworkRepository(self.SCOPE, self.ALLOWLIST)
        self.clock = ManualClock()
        self.throttle = PanelThrottle(clock=self.clock)
        self.sessions = SessionStore(clock=self.clock)
        options = {**self.network_options(), **self.OPTIONS}
        self.server = self.start_panel(
            self.service,
            self.repository,
            throttle=self.throttle,
            sessions=self.sessions,
            clock=self.clock,
            **options,
        )


class NetworkListenerTests(NetworkPanelCase):
    def test_network_listener_uses_the_selected_address_and_the_same_port(self) -> None:
        state = self.server.network_state
        self.assertEqual(remote_panel.NETWORK_LISTENING, state.code)
        self.assertTrue(state.listening)
        self.assertFalse(state.failed)
        self.assertEqual(LAN, state.address)
        # Bağlanma isteği yöneticinin seçtiği adrese ve yerel dinleyiciyle AYNI kapıya yapılır.
        self.assertEqual([(LAN, self.port)], self.bind_requests)
        self.assertEqual(f"http://{LAN}:{self.lan_port}", self.server.network_url)
        self.assertEqual((self.server.network_url, f"http://{HOST}:{self.port}"), self.server.urls)
        self.assertEqual(f"http://{HOST}:{self.port}", self.server.url)
        self.assertEqual(SCOPE_NETWORK, self.server.scope)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        self.assertEqual(200, self.request("GET", "/giris").status)
        records = self.log_records("panel_baslatildi")
        self.assertEqual(2, len(records))
        self.assertEqual(["ag"], [item["dinleyici"] for item in records if "dinleyici" in item])

    def test_wildcard_address_is_never_bound(self) -> None:
        # İkinci engel: kanca joker adres döndürse bile soket açılmaz.
        for wildcard in ("0.0.0.0", "", "::"):
            with self.subTest(wildcard=wildcard):
                logger = logging.Logger("okul-zili-panel-test-joker")
                server = PanelServer(
                    self.service,
                    NetworkRepository(),
                    logger,
                    port=0,
                    network_bind=lambda host, port, wildcard=wildcard: (wildcard, 0),
                    address_lister=lambda: (LAN,),
                )
                self.addCleanup(server.stop)
                self.assertTrue(server.start())
                self.assertEqual(remote_panel.NETWORK_ERROR, server.network_state.code)
                self.assertIsNone(server.network_url)
                self.assertIsNone(server._net_server)
                server.stop()
        source = Path(remote_panel.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        constants = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and node.value == "0.0.0.0"
        ]
        self.assertEqual(1, len(constants))  # yalnız yukarıdaki ret denetimi
        self.assertNotIn("AF_INET6", source)
        self.assertNotIn("INADDR_ANY", source)

    def test_local_scope_opens_no_network_listener(self) -> None:
        for repository in (FakeRepository(), NetworkRepository(SCOPE_LOCAL)):
            with self.subTest(repository=type(repository).__name__):
                logger = logging.Logger("okul-zili-panel-test-yerel")
                calls: list[tuple[str, int]] = []
                server = PanelServer(
                    self.service,
                    repository,  # type: ignore[arg-type]
                    logger,
                    port=0,
                    network_bind=lambda host, port: calls.append((host, port)) or (HOST, 0),
                    address_lister=lambda: (LAN,),
                    network_retry_seconds=0.0,
                )
                self.addCleanup(server.stop)
                self.assertTrue(server.start())
                threading.Event().wait(0.5)  # bakım döngüsü birkaç tur dönsün
                self.assertEqual(remote_panel.NETWORK_OFF, server.network_state.code)
                self.assertIsNone(server.network_url)
                self.assertEqual((server.url,), server.urls)
                self.assertEqual(SCOPE_LOCAL, server.scope)
                self.assertEqual([], calls)
                self.assertIsNone(server._net_server)
                server.stop()

    def test_network_scope_without_prerequisites_stays_local(self) -> None:
        # Etkin kapsam hesabı sunucuda da geçerlidir: onay yok / adres geçersiz → ağ yok.
        cases = [
            dict(consent_version=0, consent_at=""),
            dict(consent_version=RISK_TEXT_VERSION + 1),
            dict(bind_address=""),
            dict(bind_address="0.0.0.0"),
            dict(bind_address="8.8.8.8"),
            dict(scope=SCOPE_LIST, allowlist=()),
            dict(scope=SCOPE_LIST, allowlist=("8.8.8.8",)),
            dict(scope="herkes"),
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                repository = NetworkRepository()
                repository.change(**changes)
                server = PanelServer(
                    self.service,
                    repository,
                    logging.Logger("okul-zili-panel-test-eksik"),
                    port=0,
                    network_bind=lambda host, port: (HOST, 0),
                    address_lister=lambda: (LAN,),
                )
                self.addCleanup(server.stop)
                self.assertTrue(server.start())
                self.assertEqual(remote_panel.NETWORK_OFF, server.network_state.code)
                self.assertEqual(SCOPE_LOCAL, server.scope)
                self.assertFalse(server._decide("192.168.1.20", remote_panel.LISTENER_NETWORK).allowed)
                server.stop()

    def test_stop_closes_both_listeners_and_restart_reopens_them(self) -> None:
        local_port, lan_port = self.port, self.lan_port
        self.server.stop()
        self.assert_port_closed(local_port)
        self.assert_port_closed(lan_port)
        self.assertEqual(remote_panel.NETWORK_OFF, self.server.network_state.code)
        self.assertIsNone(self.server.network_url)
        self.assertEqual(0, self.server.active_connections)
        self.assertTrue(self.server.start(), self.server.last_error)
        self.assertTrue(self.server.network_state.listening)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)

    def test_disabled_setting_closes_the_network_listener(self) -> None:
        lan_port = self.lan_port
        self.repository.panel_enabled = False
        self.wait_for(lambda: self.server.network_state.code == remote_panel.NETWORK_OFF)
        self.assert_port_closed(lan_port)
        self.assertEqual(503, self.request("GET", "/giris").status)


class NetworkAccessTests(NetworkPanelCase):
    def test_lan_client_logs_in_acts_and_is_recorded(self) -> None:
        self.assertIsNone(self.server.take_remote_login())
        cookie = self.lan_login()
        panel = self.lan_request("GET", "/", cookie=cookie)
        self.assertEqual(200, panel.status)
        self.assert_security_headers(panel)
        self.assertIn("okul ağındaki cihazlardan erişilir", panel.text)
        self.assertIn("bağlantı şifresizdir", panel.text)
        self.assertNotIn("yalnız bu bilgisayardan", panel.text)
        csrf = re.search(r'name="csrf" value="([^"]+)"', panel.text).group(1)  # type: ignore[union-attr]
        sound = remote_panel.safe_sound_ids()[0]
        done = self.lan_post("/eylem/zil", {"csrf": csrf, "ses": sound}, cookie=cookie)
        self.assertEqual("/", done.header("location"))
        call = self.service.calls[-1]
        self.assertEqual("ring", call[0])
        self.assertEqual(("nobetci", "panel", "192.168.1.20"), (call[1].role, call[1].label, call[1].origin))
        self.assertFalse(call[1].is_local)
        # Günlükte ve yerel görünürlükte adres soketin karşı adresidir.
        login = [item for item in self.log_records("panel_giris") if item["sonuc"] == "tamam"]
        self.assertEqual(["192.168.1.20"], [item["kaynak"] for item in login])
        event = self.server.take_remote_login()
        self.assertEqual(("192.168.1.20", "giris", True), (event.client, event.what, event.ok))
        self.assertIsNotNone(datetime.fromisoformat(event.when).tzinfo)
        self.assertIsNone(self.server.take_remote_login())
        self.assertEqual("192.168.1.20", self.server.last_remote_login.client)
        action = self.server.last_remote_action
        self.assertEqual(("192.168.1.20", "zil", True, "nobetci"), (action.client, action.what, action.ok, action.role))
        # Oturum adrese bağlıdır: aynı çerez başka adresten geçmez.
        self.peer = "192.168.1.21"
        self.assertEqual(303, self.lan_request("GET", "/", cookie=cookie).status)
        self.assertEqual(401, self.lan_request("GET", "/durum.json", cookie=cookie).status)

    def test_two_first_logins_in_one_polling_interval_are_both_reported(self) -> None:
        # Uygulama saniyede bir yoklar; aynı saniyede giren iki adres de bildirilmelidir.
        self.lan_login()
        self.peer = "192.168.1.21"
        self.lan_login()
        taken = [self.server.take_remote_login() for _ in range(3)]
        self.assertEqual(["192.168.1.20", "192.168.1.21"], [item.client for item in taken[:2]])
        self.assertIsNone(taken[2])
        # Kuyruk sınırlıdır: çok sayıda adres belleği büyütmez.
        for index in range(remote_panel.MAX_PENDING_REMOTE_LOGINS + 5):
            self.server._note_remote_login(f"192.168.9.{index + 1}")
        drained = 0
        while self.server.take_remote_login() is not None:
            drained += 1
        self.assertEqual(remote_panel.MAX_PENDING_REMOTE_LOGINS, drained)

    def test_first_remote_login_is_flagged_once_per_address(self) -> None:
        self.lan_login()
        self.assertEqual("192.168.1.20", self.server.take_remote_login().client)
        self.lan_login()
        self.assertIsNone(self.server.take_remote_login())  # aynı adres yeniden bildirilmez
        self.peer = "192.168.1.21"
        self.lan_login()
        self.assertEqual("192.168.1.21", self.server.take_remote_login().client)
        # Bu bilgisayardan giriş "uzak giriş" değildir.
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))
        self.assertIsNone(self.server.take_remote_login())
        self.assertEqual("192.168.1.21", self.server.last_remote_login.client)

    def test_local_footer_and_local_actions_are_not_remote(self) -> None:
        cookie, csrf = self.open_session()
        page = self.request("GET", "/", cookie=cookie)
        self.assertIn("okul ağındaki cihazlardan erişilir", page.text)  # kapsam ağ: sayfa bunu söyler
        self.post("/eylem/durdur", {"csrf": csrf}, cookie=cookie)
        self.assertIsNone(self.server.last_remote_action)

    def test_refused_peer_is_closed_before_any_http_parsing(self) -> None:
        request = f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n\r\n".encode()
        for peer in ("8.8.8.8", "100.64.0.9", "169.254.3.3", "1.2.3.4", "", "::1", "0127.0.0.1"):
            with self.subTest(peer=peer):
                self.peer = peer
                self.assertEqual(b"", self.lan_raw(request))
                # HTTP olmayan girdi de yanıtsız kapanır: ayrıştırıcıya hiç ulaşılmaz.
                self.assertEqual(b"", self.lan_raw(b"\x16\x03\x01\x00\xa5\x01\x00\x00"))
                self.assertEqual(b"", self.lan_raw(b""))
        self.assertEqual([], self.log_records("panel_istek_reddi"))
        self.assertEqual([], self.log_records("panel_giris"))
        refused = self.log_records("panel_baglanti_reddi")
        self.assertTrue(refused)
        self.assertEqual({"adres"}, {item["neden"] for item in refused})
        self.assertLessEqual({item["ayrinti"] for item in refused}, {"ag_disi", "adres_gecersiz"})
        self.assertEqual([], self.service.calls)
        self.assertEqual(0, self.sessions.count())
        # Aynı anda izinli adres hizmet alır.
        self.peer = "192.168.1.20"
        self.assertTrue(self.lan_raw(request).startswith(b"HTTP/1.0 200 "))

    def test_loopback_peer_on_the_network_listener_is_refused(self) -> None:
        # Ağ dinleyicisine geri döngü adresiyle gelen bağlantı sahte/yanlış yönlenmiştir.
        self.peer = "127.0.0.1"
        self.assertEqual(
            b"", self.lan_raw(f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n\r\n".encode())
        )
        self.assertEqual("dinleyici", self.log_records("panel_baglanti_reddi")[-1]["ayrinti"])
        self.assertEqual(200, self.request("GET", "/giris").status)
        # Yerel dinleyici de ağ adresli bağlantıyı kabul etmez.
        self.assertFalse(self.server._decide("192.168.1.20", remote_panel.LISTENER_LOCAL).allowed)

    def test_forwarding_headers_are_ignored_for_refused_peers(self) -> None:
        # K2: genel adresli istemci, "ben yerelim" diyen başlıklarla içeri giremez.
        self.peer = "8.8.8.8"
        for name, value in (
            ("X-Forwarded-For", "127.0.0.1"),
            ("X-Forwarded-For", "192.168.1.20, 127.0.0.1"),
            ("Forwarded", "for=127.0.0.1;proto=http"),
            ("X-Real-IP", "192.168.1.20"),
            ("X-Client-IP", "127.0.0.1"),
            ("Client-IP", "127.0.0.1"),
            ("True-Client-IP", "10.0.0.1"),
        ):
            with self.subTest(header=name, value=value):
                data = (
                    f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n{name}: {value}\r\n\r\n"
                ).encode()
                self.assertEqual(b"", self.lan_raw(data))

    def test_forwarding_headers_do_not_change_the_recorded_client(self) -> None:
        forged = {
            "X-Forwarded-For": "127.0.0.1",
            "Forwarded": "for=127.0.0.1",
            "X-Real-IP": "127.0.0.1",
        }
        # İzinli istemcinin başlıkları yok sayılır: günlük, oturum ve deneme sayacı
        # soketin karşı adresini kullanır.
        for _ in range(remote_access.PANEL_FREE_FAILURES):
            reply = self.lan_post("/giris", {"parola": "yanlis-tahmin"}, headers=forged)
            self.assertEqual("/giris?m=hatali", reply.header("location"))
        self.assertEqual({"192.168.1.20"}, {item["kaynak"] for item in self.log_records("panel_giris")})
        self.assertGreater(self.throttle.wait_seconds("192.168.1.20"), 0)
        self.assertEqual(0, self.throttle.wait_seconds("127.0.0.1"))
        # Bekleme ağ adresine yazıldı; bu bilgisayardan giriş etkilenmedi.
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))
        # Yerel dinleyicide de başlık adresi değiştirmez (yerel istemci "dışarıdan" sayılmaz).
        page = self.request("GET", "/giris", headers={"X-Forwarded-For": "8.8.8.8"})
        self.assertEqual(200, page.status)
        source = Path(remote_panel.__file__).read_text(encoding="utf-8").lower()
        for header in ('"x-forwarded-for"', '"forwarded"', '"x-real-ip"'):
            self.assertNotIn(header, source)

    def test_host_allowlist_is_per_listener(self) -> None:
        lan_port, port = self.lan_port, self.port
        self.assertEqual(200, self.lan_request("GET", "/giris", host=f"{LAN}:{lan_port}").status)
        for host in (
            f"127.0.0.1:{lan_port}",
            f"localhost:{lan_port}",
            LAN,
            f"{LAN}:{lan_port + 1}",
            f"{LAN}:80",
            f"192.168.1.11:{lan_port}",
            f"saldirgan.example:{lan_port}",
            f"{LAN}.saldirgan.example:{lan_port}",
            None,
        ):
            with self.subTest(listener="ag", host=host):
                reply = self.lan_request("GET", "/giris", host=host)
                self.assertEqual(421, reply.status)
                self.assertEqual(b"", reply.body)
        self.assertEqual(200, self.request("GET", "/giris", host=f"127.0.0.1:{port}").status)
        self.assertEqual(200, self.request("GET", "/giris", host=f"localhost:{port}").status)
        for host in (f"{LAN}:{port}", f"{LAN}:{lan_port}", f"saldirgan.example:{port}"):
            with self.subTest(listener="yerel", host=host):
                self.assertEqual(421, self.request("GET", "/giris", host=host).status)

    def test_origin_must_match_the_network_address(self) -> None:
        for origin in (
            f"http://127.0.0.1:{self.lan_port}",
            f"http://localhost:{self.lan_port}",
            f"https://{LAN}:{self.lan_port}",
            "http://saldirgan.example",
            "null",
            None,
        ):
            with self.subTest(origin=origin):
                reply = self.lan_post("/giris", {"parola": PASSWORD}, origin=origin)
                self.assertEqual(403, reply.status)
        self.assertEqual([], self.repository.verified)
        self.assertEqual("/", self.lan_post("/giris", {"parola": PASSWORD}).header("location"))

    def test_own_lan_address_is_this_computer(self) -> None:
        # Zil bilgisayarının kendi tarayıcısı ağ adresini yazarsa karşı adres
        # panelin kendi adresidir: her kapsamda izinli, deneme sayacında "yerel".
        self.repository.change(scope=SCOPE_LIST, allowlist=("192.168.1.99",))
        self.peer = LAN
        for _ in range(remote_access.PANEL_FREE_FAILURES):
            self.assertEqual(
                "/giris?m=hatali", self.lan_post("/giris", {"parola": "yanlis"}).header("location")
            )
        self.assertGreater(self.throttle.wait_seconds("127.0.0.1"), 0)
        self.assertEqual("/giris?m=bekle", self.post("/giris", {"parola": PASSWORD}).header("location"))
        self.clock.advance(3)
        self.lan_login()
        self.assertIsNone(self.server.take_remote_login())
        self.assertFalse(self.throttle.is_recognized(LAN))

    def test_network_lock_blocks_unknown_addresses_but_not_this_computer(self) -> None:
        # K6: dağıtık hatalı denemeler ağ kilidini kurar; zil bilgisayarının kendi
        # girişi ve daha önce giriş yapmış adres kilitlenmez.
        known = self.lan_login()
        self.assertTrue(known)
        for index in range(remote_access.GLOBAL_FAILURE_LIMIT + 1):
            self.throttle.attempt(f"10.0.0.{index + 1}", lambda: False)
        self.assertTrue(self.server.throttle.take_global_alarm())
        attempts = len(self.repository.verified)
        self.peer = "192.168.1.77"
        blocked = self.lan_post("/giris", {"parola": PASSWORD})
        self.assertEqual("/giris?m=kilitli", blocked.header("location"))
        self.assertIsNone(blocked.header("set-cookie"))
        self.assertEqual(attempts, len(self.repository.verified))
        self.assertIn("geçici olarak kapatıldı", self.lan_request("GET", "/giris?m=kilitli").text)
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))
        self.peer = "192.168.1.20"
        self.assertEqual("/", self.lan_post("/giris", {"parola": PASSWORD}).header("location"))

    def test_one_address_cannot_lock_out_another_over_http(self) -> None:
        self.peer = "192.168.1.66"
        failures = 0
        for _ in range(400):
            location = self.lan_post("/giris", {"parola": "yanlis-tahmin"}).header("location")
            failures += location == "/giris?m=hatali"
            if failures >= remote_access.SUSTAINED_FAILURE_LIMIT + 2:
                break
            self.clock.advance(max(1, self.throttle.wait_seconds(self.peer)))
        self.assertGreaterEqual(failures, remote_access.SUSTAINED_FAILURE_LIMIT + 2)
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertEqual(
            "/giris?m=kilitli", self.lan_post("/giris", {"parola": PASSWORD}).header("location")
        )
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.peer = "192.168.1.20"
        self.assertEqual("/", self.lan_post("/giris", {"parola": PASSWORD}).header("location"))


class AllowlistScopeTests(NetworkPanelCase):
    SCOPE = SCOPE_LIST
    ALLOWLIST = ("192.168.1.20", "192.168.5.0/24")

    def test_only_listed_addresses_are_served(self) -> None:
        request = f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n\r\n".encode()
        for peer, served in (
            ("192.168.1.20", True),
            ("192.168.5.1", True),
            ("192.168.5.254", True),
            ("192.168.1.21", False),
            ("192.168.6.1", False),
            ("10.0.0.1", False),
            ("8.8.8.8", False),
        ):
            with self.subTest(peer=peer):
                self.peer = peer
                answer = self.lan_raw(request)
                self.assertEqual(served, answer.startswith(b"HTTP/1.0 200 "), answer[:40])
                if not served:
                    self.assertEqual(b"", answer)
        records = self.log_records("panel_baglanti_reddi")
        reasons = {item["ayrinti"] for item in records}
        self.assertEqual({"liste_disi", "ag_disi"}, reasons)
        # Ret kaydı kapıyı kimin çaldığını söyler (kaynak adres).
        self.assertEqual(
            {"192.168.1.21", "192.168.6.1", "10.0.0.1", "8.8.8.8"},
            {item.get("kaynak") for item in records},
        )
        # Bu bilgisayar listede olmasa da her zaman izinlidir.
        self.assertEqual(200, self.request("GET", "/giris").status)

    def test_unlisted_peer_cannot_borrow_a_listed_address_from_headers(self) -> None:
        self.peer = "192.168.1.21"
        data = (
            f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n"
            "X-Forwarded-For: 192.168.1.20\r\nForwarded: for=192.168.1.20\r\n"
            "X-Real-IP: 192.168.1.20\r\n\r\n"
        ).encode()
        self.assertEqual(b"", self.lan_raw(data))

    def test_footer_names_the_list_scope(self) -> None:
        cookie = self.lan_login()
        page = self.lan_request("GET", "/", cookie=cookie)
        self.assertIn("yalnız izin verilen adreslerden erişilir", page.text)

    def test_narrowing_the_list_closes_sessions_of_addresses_no_longer_allowed(self) -> None:
        keep = self.sessions.create("192.168.1.20")
        drop = self.sessions.create("192.168.5.7")
        local = self.sessions.create(HOST)
        self.repository.change(allowlist=("192.168.1.20",))
        self.server.apply_access_change()
        self.assertIsNone(self.sessions.get(drop.session_id, "192.168.5.7"))
        self.assertIsNotNone(self.sessions.get(keep.session_id, "192.168.1.20"))
        self.assertIsNotNone(self.sessions.get(local.session_id, HOST))
        # Çerezi elinde tutan eski adres bağlantı düzeyinde de reddedilir.
        self.peer = "192.168.5.7"
        cookie = f"oz_panel={drop.session_id}"
        self.assertEqual(
            b"",
            self.lan_raw(
                f"GET / HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\nCookie: {cookie}\r\n\r\n".encode()
            ),
        )
        self.assertTrue(self.server.network_state.listening)

    def test_apply_access_change_reports_the_number_of_closed_sessions(self) -> None:
        # Başlatılmamış sunucuda bakım döngüsü yoktur: dönüş değeri kesindir.
        repository = NetworkRepository(SCOPE_LIST, self.ALLOWLIST)
        server = PanelServer(
            FakeService(), repository, logging.Logger("okul-zili-panel-test-sayim"), port=0
        )
        for client in ("192.168.1.20", "192.168.5.7", "192.168.5.8", HOST):
            server.sessions.create(client)
        self.assertEqual(0, server.apply_access_change())
        repository.change(allowlist=("192.168.1.20",))
        self.assertEqual(2, server.apply_access_change())
        self.assertEqual({"192.168.1.20", HOST}, set(server.sessions.clients()))
        repository.change(scope=SCOPE_LOCAL)
        self.assertEqual(1, server.apply_access_change())
        self.assertEqual((HOST,), server.sessions.clients())
        repository.change(scope="herkes")
        self.assertEqual(0, server.apply_access_change())
        self.assertEqual((HOST,), server.sessions.clients())

    def test_setting_change_is_applied_without_an_explicit_call(self) -> None:
        # Uygulama ``apply_access_change`` çağırmasa da bakım döngüsü uygular.
        drop = self.sessions.create("192.168.5.7")
        local = self.sessions.create(HOST)
        lan_port = self.lan_port
        self.repository.change(scope=SCOPE_LOCAL)
        self.wait_for(lambda: self.server.network_state.code == remote_panel.NETWORK_OFF)
        self.wait_for(lambda: self.sessions.count() == 1)
        self.assert_port_closed(lan_port)
        self.assertIsNone(self.sessions.get(drop.session_id, "192.168.5.7"))
        self.assertIsNotNone(self.sessions.get(local.session_id, HOST))
        self.assertEqual(200, self.request("GET", "/giris").status)
        page = self.request("GET", "/", cookie=f"oz_panel={local.session_id}")
        self.assertIn("yalnız bu bilgisayardan erişilir", page.text)
        # Kapsam yeniden açılınca dinleyici kendiliğinden geri gelir.
        self.repository.change(scope=SCOPE_NETWORK)
        self.wait_for(lambda: self.server.network_state.listening)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)

    def test_open_connection_of_a_removed_address_is_closed(self) -> None:
        self.peer = "192.168.5.7"
        held = socket.create_connection((HOST, self.lan_port), timeout=TIMEOUT)
        self.addCleanup(held.close)
        held.settimeout(TIMEOUT)
        held.sendall(b"GET / HTTP/1.1\r\n")
        self.wait_for(lambda: self.server.active_connections == 1)
        self.repository.change(allowlist=("192.168.1.20",))
        self.server.apply_access_change()
        try:
            self.assertEqual(b"", held.recv(4096))
        except ConnectionError:
            pass
        self.wait_for(lambda: self.server.active_connections == 0)

    def test_changing_the_bind_address_moves_the_listener(self) -> None:
        old_port = self.lan_port
        self.present = [LAN, "192.168.1.11"]
        self.repository.change(bind_address="192.168.1.11")
        self.server.apply_access_change()
        state = self.server.network_state
        self.assertTrue(state.listening)
        self.assertEqual("192.168.1.11", state.address)
        self.assertEqual(("192.168.1.11", self.port), self.bind_requests[-1])
        self.assertNotEqual(old_port, 0)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        self.assertEqual(421, self.lan_request("GET", "/giris", host=f"{LAN}:{self.lan_port}").status)


class ConnectionLimitTests(NetworkMixin, unittest.TestCase):
    def make(self, **options: object) -> PanelServer:
        self.repository = NetworkRepository()
        self.server = self.start_panel(
            FakeService(), self.repository, **{**self.network_options(), **options}
        )
        return self.server

    def hold(self, port: int) -> socket.socket:
        """Başlığı yarım bırakılmış (yuvayı tutan) bağlantı açar."""
        client = socket.create_connection((HOST, port), timeout=TIMEOUT)
        self.addCleanup(client.close)
        client.settimeout(TIMEOUT)
        client.sendall(b"GET / HTTP/1.1\r\n")
        return client

    def lan_get(self) -> bytes:
        return self.lan_raw(f"GET /giris HTTP/1.1\r\nHost: {LAN}:{self.lan_port}\r\n\r\n".encode())

    def test_defaults(self) -> None:
        self.assertEqual(4, remote_panel.MAX_CONNECTIONS_PER_CLIENT)
        self.assertLess(remote_panel.MAX_NETWORK_CONNECTIONS, remote_panel.MAX_CONNECTIONS)
        server = self.make()
        self.assertEqual(remote_panel.MAX_CONNECTIONS_PER_CLIENT, server._max_per_client)
        self.assertEqual(remote_panel.MAX_NETWORK_CONNECTIONS, server._max_network)
        self.assertEqual(remote_panel.MAX_CONNECTIONS, server._max_connections)

    def test_one_address_is_limited_without_affecting_others(self) -> None:
        self.make(request_timeout=60.0, read_timeout=60.0)
        limit = remote_panel.MAX_CONNECTIONS_PER_CLIENT
        for _ in range(limit):
            self.hold(self.lan_port)
        self.wait_for(lambda: self.server.active_connections == limit)
        extra = parse_raw(self.lan_get())
        self.assertEqual(503, extra.status)
        self.assertEqual("3", extra.header("retry-after"))
        self.assertIn("meşgul", extra.text)
        self.assertEqual(limit, self.server.active_connections)
        refused = self.log_records("panel_baglanti_reddi")
        self.assertEqual([("sinir", "adres_basi")], [(item["neden"], item["ayrinti"]) for item in refused])
        # Başka bir adres ve bu bilgisayar hizmet almaya devam eder.
        self.peer = "192.168.1.21"
        self.assertTrue(self.lan_get().startswith(b"HTTP/1.0 200 "))
        self.assertEqual(200, self.request("GET", "/giris").status)

    def test_network_clients_cannot_take_the_slots_reserved_for_this_computer(self) -> None:
        self.make(
            request_timeout=60.0,
            read_timeout=60.0,
            max_connections=6,
            max_network_connections=4,
            max_connections_per_client=2,
        )
        held = 0
        for index in range(2):
            self.peer = f"192.168.1.{30 + index}"
            for _ in range(2):
                self.hold(self.lan_port)
                held += 1
                # Karşı adres kabul anında çözülür: adres değişmeden önce kabulü bekle.
                self.wait_for(lambda: self.server.active_connections == held)
        self.assertEqual(4, self.server._connection_count(remote_panel.LISTENER_NETWORK))
        self.peer = "192.168.1.40"
        self.assertEqual(503, parse_raw(self.lan_get()).status)
        self.assertEqual("ag_toplami", self.log_records("panel_baglanti_reddi")[-1]["ayrinti"])
        # Zil bilgisayarının kendi tarayıcısına yer kalmıştır.
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.assertEqual(200, self.request("GET", "/panel.css").status)

    def test_loopback_is_bound_only_by_the_total_limit(self) -> None:
        self.make(request_timeout=60.0, read_timeout=60.0)
        count = remote_panel.MAX_CONNECTIONS_PER_CLIENT + 3
        for _ in range(count):
            self.hold(self.port)
        self.wait_for(lambda: self.server.active_connections == count)
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.assertEqual([], self.log_records("panel_baglanti_reddi"))


class AddressLossTests(NetworkMixin, unittest.TestCase):
    """K3: seçili adres bu bilgisayarda yoksa ağ dinleyicisi açılmaz; yerel sürer."""

    def make(self, **options: object) -> PanelServer:
        self.repository = NetworkRepository()
        defaults = self.network_options()
        self.log_handler = _ListHandler()
        logger = logging.Logger(f"okul-zili-panel-test-{id(self)}")
        logger.addHandler(self.log_handler)
        self.server = PanelServer(
            FakeService(), self.repository, logger, port=0, **{**defaults, **options}  # type: ignore[arg-type]
        )
        self.addCleanup(self.server.stop)
        return self.server

    def test_bind_failure_keeps_the_local_listener_and_retries(self) -> None:
        server = self.make()
        self.present = None  # adres listesi okunamıyor: bağlanma denenir
        self.bind_error = OSError(errno.EADDRNOTAVAIL, "adres yok")
        self.assertTrue(server.start(), server.last_error)
        self.assertIsNone(server.last_error)
        state = server.network_state
        self.assertEqual(remote_panel.NETWORK_ADDRESS_MISSING, state.code)
        self.assertTrue(state.failed)
        self.assertEqual(LAN, state.address)
        self.assertIsNone(state.url)
        self.assertIn(LAN, state.detail)
        self.assertIn("yeniden denenir", state.detail)
        self.assertIsNone(server.network_url)
        self.assertEqual((server.url,), server.urls)
        self.assertNotIn("0.0.0.0", [host for host, _ in self.bind_requests])
        # Yerel panel çalışmaya devam eder.
        self.assertTrue(server.is_running)
        self.assertEqual(200, self.request("GET", "/giris").status)
        # Bildirim bir kez üretilir; sonraki başarısız denemeler yinelemez.
        failure = server.take_network_failure()
        self.assertIn(LAN, failure or "")
        self.wait_for(lambda: len(self.bind_requests) >= 3, "yeniden deneme olmadı")
        self.assertIsNone(server.take_network_failure())
        records = self.log_records("panel_baslatilamadi")
        self.assertEqual(1, len(records))
        # Adres yokluğu soket hatası değildir: neden de "adres_yok" yazılır.
        self.assertEqual(("adres_yok", "ag", "adres_yok"), (records[0]["neden"], records[0]["dinleyici"], records[0]["ayrinti"]))
        # Adres geri gelince kendiliğinden açılır.
        self.bind_error = None
        self.wait_for(lambda: server.network_state.listening, "ağ dinleyicisi geri gelmedi")
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        self.assertIsNone(server.take_network_failure())

    def test_windows_error_code_is_recognised_as_missing_address(self) -> None:
        missing = OSError("adres yok")
        missing.winerror = 10049  # type: ignore[attr-defined]
        self.assertTrue(remote_panel._is_address_missing(missing))
        self.assertTrue(remote_panel._is_address_missing(OSError(errno.EADDRNOTAVAIL, "x")))
        self.assertFalse(remote_panel._is_address_missing(OSError(errno.EADDRINUSE, "x")))
        self.assertTrue(remote_panel._is_port_busy(OSError(errno.EADDRINUSE, "x")))

    def test_known_missing_address_is_not_even_bound(self) -> None:
        server = self.make()
        self.present = ["192.168.1.99"]
        self.assertTrue(server.start())
        self.assertEqual(remote_panel.NETWORK_ADDRESS_MISSING, server.network_state.code)
        self.assertEqual([], self.bind_requests)
        self.assertIsNotNone(server.take_network_failure())
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.present = [LAN]
        self.wait_for(lambda: server.network_state.listening)
        self.assertEqual([(LAN, self.port)], self.bind_requests)

    def test_port_in_use_on_the_network_address_is_reported(self) -> None:
        server = self.make()
        self.bind_error = OSError(errno.EADDRINUSE, "dolu")
        self.assertTrue(server.start())
        state = server.network_state
        self.assertEqual(remote_panel.NETWORK_PORT_BUSY, state.code)
        self.assertIn("kullanımda", state.detail)
        self.assertEqual("kapi_kullanimda", self.log_records("panel_baslatilamadi")[0]["neden"])
        self.assertEqual(200, self.request("GET", "/giris").status)

    def test_address_disappearing_closes_only_the_network_listener(self) -> None:
        server = self.make()
        self.assertTrue(server.start())
        self.assertTrue(server.network_state.listening)
        lan_port = self.lan_port
        session = server.sessions.create(HOST)
        self.present = ["192.168.1.99"]
        self.wait_for(lambda: server.network_state.code == remote_panel.NETWORK_ADDRESS_MISSING)
        self.assert_port_closed(lan_port)
        self.assertIn(LAN, server.take_network_failure() or "")
        self.assertIsNone(server.take_network_failure())
        # Yerel dinleyici ve yerel oturum etkilenmez.
        self.assertEqual(200, self.request("GET", "/", cookie=f"oz_panel={session.session_id}").status)
        self.present = [LAN]
        self.assertTrue(server.retry_network().listening)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)

    def test_single_card_computer_losing_its_only_address_is_detected(self) -> None:
        # Tek ağ kartlı bilgisayarda kablo çekilir: tablo OKUNUR ama yalnız geri
        # döngü kalır (okul ağı adresi yok). Bu "bilinmiyor" değil, "adres yok"tur.
        server = self.make()
        self.assertTrue(server.start())
        self.assertTrue(server.network_state.listening)
        lan_port = self.lan_port
        self.present = ()
        self.wait_for(lambda: server.network_state.code == remote_panel.NETWORK_ADDRESS_MISSING)
        self.assert_port_closed(lan_port)
        failure = server.take_network_failure()
        self.assertIn(LAN, failure or "")
        self.assertIsNone(server.take_network_failure())  # tek seferlik bildirim
        self.assertIsNone(server.network_url)
        self.assertEqual(200, self.request("GET", "/giris").status)  # yerel sürer
        # Kablo takılınca kendiliğinden yeniden açılır.
        self.present = [LAN]
        self.wait_for(lambda: server.network_state.listening)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)

    def test_real_parser_reports_only_loopback_as_no_lan_address(self) -> None:
        import struct

        def row(address: str, kind: int = 1) -> bytes:
            return struct.pack(
                "<4sI4sIIHH", bytes(int(part) for part in address.split(".")), 1,
                bytes((255, 255, 255, 0)), 1, 65535, 0, kind,
            )

        only_loopback = struct.pack("<I", 1) + row("127.0.0.1")
        disconnected = struct.pack("<I", 2) + row("127.0.0.1") + row(LAN, kind=0x0008)
        with mock.patch.object(remote_access.sys, "platform", "win32"):
            for table in (only_loopback, disconnected):
                with mock.patch.object(remote_access, "_windows_address_table", return_value=table):
                    self.assertEqual((), remote_access.read_local_ipv4_addresses())
            with mock.patch.object(remote_access, "_windows_address_table", return_value=b""):
                self.assertIsNone(remote_access.read_local_ipv4_addresses())
                self.assertEqual((), remote_access.local_ipv4_interfaces())
            with mock.patch.object(remote_access, "_windows_address_table", side_effect=OSError("x")):
                self.assertIsNone(remote_access.read_local_ipv4_addresses())
        with mock.patch.object(remote_access.sys, "platform", "linux"):
            with mock.patch.object(remote_access, "_linux_address_pairs", return_value=[("127.0.0.1", 8)]):
                self.assertEqual((), remote_access.read_local_ipv4_addresses())
            with mock.patch.object(remote_access, "_linux_address_pairs", return_value=[]):
                self.assertIsNone(remote_access.read_local_ipv4_addresses())
            with mock.patch.object(
                remote_access, "_linux_address_pairs", return_value=[("127.0.0.1", 8), (LAN, 24)]
            ):
                self.assertEqual((LAN,), remote_access.read_local_ipv4_addresses())
        # Sunucunun varsayılan adres okuyucusu "okunamadı"yı ayırt eden işlevdir.
        self.assertIs(
            remote_access.read_local_ipv4_addresses,
            PanelServer(FakeService(), NetworkRepository(), logging.Logger("x"), port=0)._address_lister,
        )

    def test_firewall_gate_keeps_the_network_listener_closed_until_the_rule_exists(self) -> None:
        # K7: kural yokken ağ adresinde HİÇ dinlenmez (Windows'un kendi izin
        # penceresi ve onun yazacağı geniş/engelleyen kurallar oluşmasın).
        answers: list[str | None] = ["Kural yok; önce kuralı kurun."]
        asked: list[int] = []

        def gate(port: int) -> str | None:
            asked.append(port)
            return answers[0]

        server = self.make(network_gate=gate)
        self.assertTrue(server.start())
        state = server.network_state
        self.assertEqual(remote_panel.NETWORK_FIREWALL, state.code)
        self.assertEqual("Kural yok; önce kuralı kurun.", state.detail)
        self.assertEqual(LAN, state.address)
        self.assertIsNone(server.network_url)
        self.assertEqual([], self.bind_requests)  # bağlanma denenmedi
        self.assertEqual([self.port], sorted(set(asked)))
        self.assertIsNone(server.take_network_failure())  # beklenen ara adım: kritik bildirim yok
        self.assertEqual(200, self.request("GET", "/giris").status)
        record = self.log_records("panel_baslatilamadi")[0]
        self.assertEqual(("guvenlik_duvari", "ag"), (record["neden"], record["dinleyici"]))
        # Kural kuruldu: ağ dinleyicisi açılır.
        answers[0] = None
        self.assertTrue(server.retry_network().listening)
        lan_port = self.lan_port
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        # Kural kaldırıldı / bozuldu: dinleyici kapanır.
        answers[0] = "Kural bu ayara uymuyor."
        self.assertEqual(remote_panel.NETWORK_FIREWALL, server.retry_network().code)
        self.assert_port_closed(lan_port)
        # Günlüğe yalnız durum DEĞİŞİNCE yazılır (ilk engel + yeniden engel).
        self.assertEqual(2, len(self.log_records("panel_baslatilamadi")))
        # Kapı işlevi hata verirse engel sayılmaz (özellik kanıtsız kapatılmaz).
        server.set_network_gate(lambda port: (_ for _ in ()).throw(RuntimeError("x")))
        self.assertTrue(server.retry_network().listening)

    def test_unreadable_address_list_does_not_close_a_working_listener(self) -> None:
        server = self.make()
        self.assertTrue(server.start())
        for unknown in (None, RuntimeError("okunamadı")):
            self.present = unknown
            requests = len(self.bind_requests)
            threading.Event().wait(0.6)  # bakım döngüsü birkaç tur dönsün
            self.assertTrue(server.network_state.listening)
            self.assertEqual(requests, len(self.bind_requests))
        self.assertIsNone(server.take_network_failure())
        self.assertEqual(200, self.lan_request("GET", "/giris").status)


class _NoFirewall:
    """Kuralı uygulamanın yazmadığı platform (Windows dışı) gibi davranır."""

    def is_supported(self) -> bool:
        return False


class _GateFirewall:
    """Windows gibi davranan sahte güvenlik duvarı: hiçbir komut çalıştırmaz."""

    def __init__(self) -> None:
        from okul_zili import firewall

        self.firewall = firewall
        self.status = firewall.RuleStatus(firewall.RuleState.ABSENT, firewall.MESSAGE_RULE_MISSING)
        self.queries = 0

    def is_supported(self) -> bool:
        return True

    def needs_elevation(self) -> bool:
        return True

    def query_rule(self) -> object:
        self.queries += 1
        return self.status

    def elevated_install_command(self, port: int) -> object:
        return self.firewall.ElevatedCommand("OkulZili.exe", (self.firewall.INSTALL_FLAG, str(port)))

    def run_elevated(self, command: object) -> object:
        return self.firewall.FirewallResult(True, self.firewall.MESSAGE_ELEVATION_STARTED)


class ControllerFirewallGateTests(NetworkMixin, unittest.TestCase):
    """K7: denetleyici + gerçek sunucu — ağ dinleyicisi kural kurulmadan açılmaz."""

    def setUp(self) -> None:
        from okul_zili.panel_control import PanelController

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = mock.patch.object(remote_access, "PASSWORD_ITERATIONS", 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log_handler = _ListHandler()
        logger = logging.Logger(f"okul-zili-panel-test-{id(self)}")
        logger.addHandler(self.log_handler)
        self.notices: list[object] = []
        self.options = self.network_options()
        self.backend = _GateFirewall()
        self.changes = 0
        self.controller = PanelController(
            FakeService(),
            Path(directory.name),
            logger,
            notify=self.notices.append,
            server_factory=self.factory,
            firewall_backend=self.backend,
        )
        self.controller.on_firewall_change = self._changed
        self.addCleanup(self.controller.stop)

    def _changed(self) -> None:
        self.changes += 1

    def factory(self, service: object, repository: object, logger: object, port: int) -> PanelServer:
        self.server = PanelServer(service, repository, logger, port=0, **self.options)  # type: ignore[arg-type]
        return self.server

    def rule(self, port: int, **fields: object) -> object:
        firewall = self.backend.firewall
        values = dict(port=port, local_subnet_only=True, public_profile=False, rule_count=1)
        values.update(fields)
        return firewall.RuleStatus(firewall.RuleState.PRESENT, f"Güvenlik duvarı kuralı var (kapı {port}).", **values)

    def open_to_network(self):
        self.controller.set_password(PASSWORD)
        self.controller.set_enabled(True)
        return self.controller.configure_network(
            SCOPE_NETWORK, bind_address=LAN, consent_version=RISK_TEXT_VERSION
        )

    def test_listener_waits_for_the_rule_and_opens_when_it_appears(self) -> None:
        from okul_zili import panel_control

        self.open_to_network()
        # İlk sorgu arka planda yapılır; sonuç "kural yok".
        self.wait_for(lambda: self.controller.state().network_detail == panel_control.FIREWALL_GATE_MISSING)
        state = self.controller.state()
        self.assertEqual(("duvar_kurali", "uyarı", True), (state.network_code, state.level, state.running))
        self.assertFalse(state.network_open)
        self.assertIsNone(state.network_url)
        self.assertEqual([], self.bind_requests)  # ağ adresinde hiç dinlenmedi
        self.assertEqual("Yerel panel AÇIK · kapı", (panel_control.badge_text(state) or "")[3:26])
        view = self.controller.firewall_view(cached_only=True)
        self.assertEqual("kural_yok", view.code)
        self.assertIn("kural kurulana kadar ağ paneli açılmaz", view.text)
        self.assertNotIn("Panel okul ağına açık ama", view.text)
        self.assertTrue(self.controller.firewall_install().ok)
        # Yükseltilmiş süreç kuralı yazdı; durum yenilenince ağ paneli kendiliğinden açılır.
        self.backend.status = self.rule(self.controller.state().port)
        self.assertEqual("uygun", self.controller.firewall_view(refresh=True).code)
        state = self.controller.state()
        self.assertEqual("dinliyor", state.network_code)
        self.assertTrue(state.network_open)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        self.assertGreaterEqual(self.changes, 1)
        # Kural dışarıdan silinirse (ya da devre dışı bırakılırsa) ağ dinleyicisi kapanır.
        lan_port = self.lan_port
        self.backend.status = self.rule(self.controller.state().port, usable=False)
        self.assertEqual("kural_farkli", self.controller.firewall_view(refresh=True).code)
        self.assertEqual("duvar_kurali", self.controller.state().network_code)
        self.assert_port_closed(lan_port)
        self.assertEqual(panel_control.FIREWALL_GATE_MISMATCH, self.controller.state().network_detail)

    def test_port_change_keeps_the_network_closed_until_the_rule_is_updated(self) -> None:
        from okul_zili import panel_control

        self.open_to_network()
        old_port = self.controller.state().port
        self.backend.status = self.rule(old_port)
        self.controller.firewall_view(refresh=True)
        self.assertTrue(self.controller.state().network_open)
        # Kapı değişti: kural eski kapıda kaldı; panel yeni kapıda ağa AÇILMAZ.
        new_port = old_port + 1
        state = self.controller.set_port(new_port)
        self.assertTrue(state.running)
        self.assertEqual("duvar_kurali", state.network_code)
        self.assertEqual(panel_control.FIREWALL_GATE_MISMATCH, state.network_detail)
        view = self.controller.firewall_view(cached_only=True)
        self.assertEqual(("kural_farkli", True), (view.code, view.can_install))
        self.assertIn(f"kural: {old_port}, panel: {new_port}", view.text)
        # "Kuralı güncelle" izin verildikten sonra ağ paneli yeni kapıda açılır.
        self.assertTrue(self.controller.firewall_install().ok)
        self.backend.status = self.rule(new_port)
        self.assertEqual("uygun", self.controller.firewall_view(refresh=True).code)
        self.assertTrue(self.controller.state().network_open)

    def test_gate_rechecks_a_stale_rule_in_the_background(self) -> None:
        from okul_zili import panel_control

        self.open_to_network()
        self.backend.status = self.rule(self.controller.state().port)
        self.controller.firewall_view(refresh=True)
        self.assertTrue(self.controller.state().network_open)
        lan_port = self.lan_port
        # Kural dışarıdan silindi; önbellek tazeyken kapı yeniden sormaz.
        self.backend.status = self.backend.firewall.RuleStatus(
            self.backend.firewall.RuleState.ABSENT, self.backend.firewall.MESSAGE_RULE_MISSING
        )
        queries = self.backend.queries
        threading.Event().wait(0.5)
        self.assertEqual(queries, self.backend.queries)
        self.assertTrue(self.controller.state().network_open)
        # Önbellek eskiyince bakım döngüsü arka planda yeniden okur ve dinleyiciyi kapatır.
        with mock.patch.object(panel_control, "FIREWALL_GATE_REFRESH_SECONDS", 0.0):
            self.wait_for(lambda: self.controller.state().network_code == "duvar_kurali")
        self.assert_port_closed(lan_port)
        self.assertEqual(panel_control.FIREWALL_GATE_MISSING, self.controller.state().network_detail)

    def test_gate_never_runs_the_query_on_the_calling_thread(self) -> None:
        import time as _time

        calls: list[str] = []
        original = self.backend.query_rule

        def slow() -> object:
            calls.append(threading.current_thread().name)
            _time.sleep(0.3)
            return original()

        self.backend.query_rule = slow  # type: ignore[method-assign]
        started = _time.monotonic()
        self.open_to_network()
        view = self.controller.firewall_view(cached_only=True)
        elapsed = _time.monotonic() - started
        self.assertLess(elapsed, 0.25, "ayar kaydı ve önbellek görünümü alt süreci beklememeli")
        self.assertEqual("denetleniyor", view.code)
        self.wait_for(lambda: self.controller.firewall_view(cached_only=True).code == "kural_yok")
        self.assertTrue(calls)
        self.assertNotIn(threading.current_thread().name, calls)
        # Sonuç gelince uygulamaya haber verilir (rozet ve sistem kontrolü yenilenir).
        self.wait_for(lambda: self.changes >= 1)

    def test_startup_without_a_rule_warns_once_and_stays_local(self) -> None:
        from okul_zili import panel_control

        self.open_to_network()
        self.wait_for(lambda: self.controller.state().network_detail == panel_control.FIREWALL_GATE_MISSING)
        self.controller.stop()
        self.notices.clear()
        # Yeniden açılış (yeni süreç gibi): kural hâlâ yok.
        with self.controller._fw_lock:
            self.controller._fw_status = None
            self.controller._fw_checked_at = None
            self.controller._fw_seen = False
        state = self.controller.start_if_enabled()
        self.assertTrue(state.running)
        self.wait_for(lambda: len(self.notices) >= 1)
        self.assertEqual(1, len(self.notices))
        notice = self.notices[0]
        self.assertEqual("uyarı", notice.level)  # type: ignore[attr-defined]
        self.assertIn("“Kuralı kur”", notice.message)  # type: ignore[attr-defined]
        self.assertEqual([], self.bind_requests)


class _ProfileFirewall(_GateFirewall):
    """Ağ profilini de bildiren sahte arka uç (hiçbir komut çalıştırmaz)."""

    def __init__(self) -> None:
        super().__init__()
        self.category = self.firewall.NetworkCategory.PUBLIC
        self.profile_queries: list[str] = []
        self.release = threading.Event()
        self.release.set()

    def query_network_category(self, address: str) -> object:
        self.profile_queries.append(address)
        self.release.wait(5.0)
        return self.category


class ControllerNetworkProfileGateTests(ControllerFirewallGateTests):
    """K7 "Ortak profil asla": kural uygun olsa da Ortak ağda ağ dinleyicisi açılmaz."""

    def setUp(self) -> None:
        super().setUp()
        self.backend = _ProfileFirewall()
        self.controller._firewall = self.backend

    def ready_rule(self) -> None:
        self.backend.status = self.rule(self.controller.state().port)

    def test_public_profile_keeps_the_listener_closed_until_it_becomes_private(self) -> None:
        from okul_zili import panel_control

        self.ready_rule()
        self.open_to_network()
        self.wait_for(lambda: self.controller.state().network_detail == panel_control.FIREWALL_PROFILE_PUBLIC)
        state = self.controller.state()
        self.assertEqual(("duvar_kurali", False), (state.network_code, state.network_open))
        self.assertEqual([], self.bind_requests)  # ağ adresinde hiç dinlenmedi
        self.assertEqual([LAN], self.backend.profile_queries[:1])
        view = self.controller.firewall_view(cached_only=True)
        self.assertEqual(("uygun", "uyarı"), (view.code, view.level))
        self.assertIn(panel_control.FIREWALL_PROFILE_PUBLIC, view.text)
        self.wait_for(lambda: any(panel_control.FIREWALL_PROFILE_PUBLIC in getattr(item, "message", "") for item in self.notices))
        # Yönetici profili "Özel" yaptı; yenilemede ağ paneli kendiliğinden açılır.
        self.backend.category = self.backend.firewall.NetworkCategory.PRIVATE
        with mock.patch.object(panel_control, "NETWORK_PROFILE_REFRESH_SECONDS", 0.0):
            self.wait_for(lambda: self.controller.state().network_open)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        view = self.controller.firewall_view(cached_only=True)
        self.assertEqual("iyi", view.level)
        self.assertNotIn(panel_control.FIREWALL_PROFILE_PUBLIC, view.text)

    def test_listener_waits_for_the_profile_answer(self) -> None:
        from okul_zili import panel_control

        self.backend.release.clear()
        self.addCleanup(self.backend.release.set)
        self.backend.category = self.backend.firewall.NetworkCategory.DOMAIN
        self.ready_rule()
        self.open_to_network()
        self.controller.firewall_view(refresh=True)
        self.wait_for(lambda: self.controller.state().network_detail == panel_control.FIREWALL_PROFILE_CHECKING)
        self.assertEqual([], self.bind_requests)
        self.backend.release.set()
        self.wait_for(lambda: self.controller.state().network_open)

    def test_unknown_profile_does_not_block_but_warns(self) -> None:
        from okul_zili import panel_control

        self.backend.category = self.backend.firewall.NetworkCategory.UNKNOWN
        self.ready_rule()
        self.open_to_network()
        self.controller.firewall_view(refresh=True)
        self.wait_for(lambda: self.controller.state().network_open)
        view = self.controller.firewall_view(cached_only=True)
        self.assertEqual("uyarı", view.level)
        self.assertIn(panel_control.FIREWALL_PROFILE_UNKNOWN, view.text)

    def test_profile_is_not_queried_while_the_panel_stays_local(self) -> None:
        self.controller.set_password(PASSWORD)
        self.controller.set_enabled(True)
        self.controller.firewall_view(cached_only=True)
        threading.Event().wait(0.3)
        self.assertEqual([], self.backend.profile_queries)

    # Üst sınıfın kural sınamaları bu sınıfta yinelenmez.
    test_listener_waits_for_the_rule_and_opens_when_it_appears = None  # type: ignore[assignment]
    test_port_change_keeps_the_network_closed_until_the_rule_is_updated = None  # type: ignore[assignment]
    test_gate_rechecks_a_stale_rule_in_the_background = None  # type: ignore[assignment]
    test_gate_never_runs_the_query_on_the_calling_thread = None  # type: ignore[assignment]
    test_startup_without_a_rule_warns_once_and_stays_local = None  # type: ignore[assignment]


class ControllerNetworkTests(NetworkMixin, unittest.TestCase):
    """``PanelController`` + gerçek ``PanelServer``: ağ ayarı uçtan uca (geri döngüde)."""

    def setUp(self) -> None:
        from okul_zili.panel_control import PanelController

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name)
        patcher = mock.patch.object(remote_access, "PASSWORD_ITERATIONS", 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log_handler = _ListHandler()
        self.logger = logging.Logger(f"okul-zili-panel-test-{id(self)}")
        self.logger.addHandler(self.log_handler)
        self.notices: list[object] = []
        self.options = self.network_options()
        self.controller = PanelController(
            FakeService(),
            self.data_dir,
            self.logger,
            notify=self.notices.append,
            server_factory=self.factory,
            # Bu sınıf ağ davranışını sınar; güvenlik duvarı kapısı ayrı sınanır.
            firewall_backend=_NoFirewall(),
        )
        self.addCleanup(self.controller.stop)

    def factory(self, service: object, repository: object, logger: object, port: int) -> PanelServer:
        self.server = PanelServer(service, repository, logger, port=0, **self.options)  # type: ignore[arg-type]
        return self.server

    def open_to_network(self, scope: str = SCOPE_NETWORK, allowlist: object = None):
        self.controller.set_password(PASSWORD)
        self.controller.set_enabled(True)
        return self.controller.configure_network(
            scope, allowlist=allowlist, bind_address=LAN, consent_version=RISK_TEXT_VERSION
        )

    def test_default_state_is_local_only(self) -> None:
        self.controller.set_password(PASSWORD)
        state = self.controller.set_enabled(True)
        self.assertTrue(state.running)
        self.assertEqual("iyi", state.level)
        self.assertEqual((SCOPE_LOCAL, SCOPE_LOCAL), (state.scope, state.effective_scope))
        self.assertEqual("kapali", state.network_code)
        self.assertFalse(state.network_open)
        self.assertIsNone(state.network_url)
        self.assertEqual((state.url,), state.urls)
        self.assertIn("yalnız bu bilgisayardan erişilir", state.detail)
        self.assertFalse(state.consent_current)
        self.assertEqual([], self.bind_requests)

    def test_scope_needs_consent_then_opens_the_network_listener(self) -> None:
        self.controller.set_password(PASSWORD)
        self.controller.set_enabled(True)
        with self.assertRaises(ValueError):
            self.controller.set_scope(SCOPE_NETWORK)
        state = self.controller.record_consent(RISK_TEXT_VERSION)
        self.assertTrue(state.consent_current)
        self.assertTrue(state.consent_at)
        with self.assertRaises(ValueError):
            self.controller.set_scope(SCOPE_NETWORK)
        with self.assertRaises(ValueError):
            self.controller.set_bind_address("0.0.0.0")
        self.controller.set_bind_address(LAN)
        self.assertEqual("kapali", self.controller.state().network_code)
        state = self.controller.set_scope(SCOPE_NETWORK)
        self.assertEqual("dinliyor", state.network_code)
        self.assertTrue(state.network_open)
        self.assertEqual("iyi", state.level)
        self.assertEqual((SCOPE_NETWORK, SCOPE_NETWORK), (state.scope, state.effective_scope))
        self.assertEqual(f"http://{LAN}:{self.lan_port}", state.network_url)
        self.assertEqual((state.network_url, state.url), state.urls)
        self.assertEqual(LAN, state.bind_address)
        self.assertIn("Ağ paneli AÇIK", state.detail)
        self.assertIn(state.network_url or "", state.detail)
        self.assertIn("şifresizdir", state.detail)
        self.assertEqual(200, self.lan_request("GET", "/giris").status)
        # Onay (sürüm + zaman) günlüğe yazıldı; parola yazılmadı.
        # Onay AYRI olay adıyla yazılır: denetim izinde sıradan ayardan ayırt edilir.
        consent = self.log_records("panel_risk_onayi")
        self.assertEqual([RISK_TEXT_VERSION], [item["surum"] for item in consent])
        self.assertEqual(state.consent_at, consent[0]["onay_zamani"])
        self.assertEqual(SCOPE_LOCAL, consent[0]["kapsam"])  # onay, kapsam seçilmeden önce verildi
        scope_records = [item for item in self.log_records("panel_ayari") if "kapsam" in item]
        self.assertEqual(SCOPE_NETWORK, scope_records[-1]["kapsam"])
        self.assertEqual(LAN, scope_records[-1]["adres"])
        self.assertNotIn("ag_adresi", scope_records[-1])
        self.assertEqual(SCOPE_NETWORK, scope_records[-1]["etkin_kapsam"])
        self.assertNotIn(PASSWORD, self.log_text())

    def test_list_scope_allowlist_changes_and_return_to_local(self) -> None:
        state = self.open_to_network(SCOPE_LIST, "192.168.1.20, 192.168.5.0/24")
        self.assertEqual(("192.168.1.20", "192.168.5.0/24"), state.allowlist)
        self.assertIn("izin listesindeki adreslerden", state.detail)
        kept = self.server.sessions.create("192.168.1.20")
        dropped = self.server.sessions.create("192.168.5.9")
        self.assertEqual(2, self.controller.state().session_count)
        with self.assertRaises(ValueError):
            self.controller.set_allowlist("")
        with self.assertRaises(ValueError):
            self.controller.set_allowlist("192.168.1.20 8.8.8.8")
        state = self.controller.set_allowlist("192.168.1.20")
        self.assertEqual(1, state.session_count)
        self.assertIsNone(self.server.sessions.get(dropped.session_id, "192.168.5.9"))
        self.assertIsNotNone(self.server.sessions.get(kept.session_id, "192.168.1.20"))
        lan_port = self.lan_port
        state = self.controller.set_scope(SCOPE_LOCAL)
        self.assertEqual("kapali", state.network_code)
        self.assertEqual(0, state.session_count)
        self.assertTrue(state.running)
        self.assertIn("yalnız bu bilgisayardan erişilir", state.detail)
        self.assert_port_closed(lan_port)
        self.assertEqual(200, self.request("GET", "/giris").status)

    def test_close_all_sessions_keeps_the_panel_open(self) -> None:
        self.assertEqual(0, self.controller.close_all_sessions())  # panel çalışmıyor
        self.open_to_network()
        self.server.sessions.create("192.168.1.20")
        self.server.sessions.create(HOST)
        generation = self.server.sessions.generation
        self.assertEqual(2, self.controller.close_all_sessions())
        self.assertEqual(0, self.controller.state().session_count)
        self.assertEqual(generation + 1, self.server.sessions.generation)
        self.assertTrue(self.controller.state().network_open)
        self.assertEqual(2, self.log_records("panel_ayari")[-1]["kapatilan_oturum"])

    def test_missing_address_at_startup_is_a_critical_notice_and_local_keeps_running(self) -> None:
        self.open_to_network()
        self.controller.stop()
        self.notices.clear()
        self.present = ["192.168.1.99"]
        state = self.controller.start_if_enabled()
        self.assertTrue(state.running)
        self.assertEqual("kritik", state.level)
        self.assertEqual("adres_yok", state.network_code)
        self.assertFalse(state.network_open)
        self.assertIsNone(state.network_url)
        self.assertIn("Ağ paneli açılamadı", state.detail)
        self.assertIn(LAN, state.detail)
        self.assertIn("Yerel panel AÇIK", state.detail)
        self.assertEqual(["kritik"], [notice.level for notice in self.notices])  # type: ignore[attr-defined]
        self.assertIsNone(self.controller.take_network_failure())  # açılış iletisi bildirdi
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.present = [LAN]
        self.assertTrue(self.controller.retry_network().network_open)

    def test_address_lost_while_running_raises_a_one_shot_failure(self) -> None:
        self.open_to_network()
        self.assertIsNone(self.controller.take_network_failure())
        self.present = ["192.168.1.99"]
        self.wait_for(lambda: self.controller.state().network_code == "adres_yok")
        message = self.controller.take_network_failure()
        self.assertIn("Ağ paneli açılamadı", message or "")
        self.assertIn(LAN, message or "")
        self.assertIsNone(self.controller.take_network_failure())
        self.assertTrue(self.controller.state().running)

    def test_risk_text_version_bump_drops_the_running_panel_to_local(self) -> None:
        self.open_to_network()
        lan_port = self.lan_port
        with mock.patch.object(remote_access, "RISK_TEXT_VERSION", RISK_TEXT_VERSION + 1):
            self.wait_for(lambda: self.server.network_state.code == remote_panel.NETWORK_OFF)
            state = self.controller.state()
            self.assertTrue(state.running)
            self.assertEqual("uyarı", state.level)
            self.assertEqual("etkin_degil", state.network_code)
            self.assertEqual((SCOPE_NETWORK, SCOPE_LOCAL), (state.scope, state.effective_scope))
            self.assertFalse(state.consent_current)
            self.assertIn("yeniden okuyup onaylamanız", state.detail)
            self.assert_port_closed(lan_port)
            self.assertEqual(200, self.request("GET", "/giris").status)
            state = self.controller.record_consent(RISK_TEXT_VERSION + 1)
            self.assertTrue(state.network_open)

    def test_remote_login_notice_and_last_remote_fields(self) -> None:
        from okul_zili.panel_control import remote_login_message

        self.open_to_network()
        self.assertIsNone(self.controller.take_remote_login())
        self.lan_login()
        event = self.controller.take_remote_login()
        self.assertEqual("192.168.1.20", event.client)
        self.assertIsNone(self.controller.take_remote_login())
        message = remote_login_message(event)
        self.assertIn("192.168.1.20", message)
        self.assertRegex(message, r"saat \d\d:\d\d")
        state = self.controller.state()
        self.assertEqual("192.168.1.20", state.last_remote_login.client)
        self.assertEqual(1, state.session_count)
        self.assertIn("bilinmeyen adres", remote_login_message(None))

    def test_password_change_forgets_recognised_addresses(self) -> None:
        self.open_to_network()
        self.lan_login()
        self.assertTrue(self.server.throttle.is_recognized("192.168.1.20"))
        self.controller.set_password("baska-parola-7-kirmizi")
        self.assertFalse(self.server.throttle.is_recognized("192.168.1.20"))
        self.assertEqual(0, self.controller.state().session_count)

    def test_phase_ten_settings_file_stays_local(self) -> None:
        # K11: şema 1 dosyası kayıpsız okunur; panel yalnız bu bilgisayarda açılır.
        self.controller.set_password(PASSWORD)
        self.controller.set_enabled(True)
        self.controller.stop()
        path = self.data_dir / remote_access.FILE_NAME
        raw = json.loads(path.read_text(encoding="utf-8"))
        for key in ("scope", "allowlist", "bind_address", "risk_consent"):
            del raw[key]
        raw["schema_version"] = 1
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.controller.repository.load()
        state = self.controller.start_if_enabled()
        self.assertTrue(state.running)
        self.assertEqual("iyi", state.level)
        self.assertEqual("kapali", state.network_code)
        self.assertEqual(SCOPE_LOCAL, state.effective_scope)
        self.assertEqual([], self.bind_requests)
        self.assertEqual("/", self.post("/giris", {"parola": PASSWORD}).header("location"))

    def test_local_interfaces_helper_lists_only_lan_addresses(self) -> None:
        for item in self.controller.local_interfaces():
            self.assertTrue(remote_access.is_lan_client(item.address))


class ProtocolTests(PanelTestCase):
    def test_other_methods_are_405(self) -> None:
        cookie, _ = self.open_session()
        for method in ("PUT", "DELETE", "HEAD", "OPTIONS", "PATCH", "TRACE"):
            with self.subTest(method=method):
                reply = parse_raw(
                    self.raw(
                        f"{method} / HTTP/1.1\r\nHost: {HOST}:{self.port}\r\n"
                        f"Cookie: {cookie}\r\nContent-Length: 0\r\n\r\n".encode()
                    )
                )
                self.assertEqual(405, reply.status)
                self.assertEqual("GET, POST", reply.header("allow"))
                self.assert_security_headers(reply)
        self.assertEqual(405, self.request("GET", "/eylem/zil").status)
        self.assertEqual(405, self.request("GET", "/cikis").status)
        self.assertEqual(405, self.post("/durum.json", {}).status)
        self.assertEqual([], self.service.calls)

    def test_missing_content_length_is_411(self) -> None:
        reply = parse_raw(
            self.raw(
                f"POST /giris HTTP/1.1\r\nHost: {HOST}:{self.port}\r\n"
                f"Origin: {self.origin}\r\n"
                "Content-Type: application/x-www-form-urlencoded\r\n\r\nparola=x".encode()
            )
        )
        self.assertEqual(411, reply.status)
        self.assert_security_headers(reply)
        self.assertEqual([], self.repository.verified)

    def test_oversize_body_is_413(self) -> None:
        cookie, csrf = self.open_session()
        declared = parse_raw(
            self.raw(
                f"POST /eylem/zil HTTP/1.1\r\nHost: {HOST}:{self.port}\r\n"
                "Content-Type: application/x-www-form-urlencoded\r\n"
                "Content-Length: 8193\r\n\r\n".encode()
            )
        )
        self.assertEqual(413, declared.status)
        self.assert_security_headers(declared)
        sent = self.request(
            "POST",
            "/eylem/zil",
            body=urlencode({"csrf": csrf, "ses": "ogrenci", "dolgu": "x" * 9000}).encode(),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.origin,
            },
            cookie=cookie,
        )
        self.assertEqual(413, sent.status)
        self.assertEqual([], self.service.calls)
        # Sınırdaki gövde kabul edilir (alan sayısı ve belirteç denetimine ulaşır).
        edge = urlencode({"csrf": csrf, "ses": "ogrenci"}).encode()
        edge += b"&dolgu=" + b"x" * (8192 - len(edge) - len(b"&dolgu="))
        self.assertEqual(8192, len(edge))
        accepted = self.request(
            "POST",
            "/eylem/zil",
            body=edge,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.origin,
            },
            cookie=cookie,
        )
        self.assertEqual(303, accepted.status)
        self.assertEqual(1, len(self.service.calls))

    def test_malformed_requests_are_400(self) -> None:
        host = f"Host: {HOST}:{self.port}\r\n"
        cases = {
            "chunked": f"POST /giris HTTP/1.1\r\n{host}Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            "bad_length": f"POST /giris HTTP/1.1\r\n{host}Content-Length: -1\r\n\r\n",
            "two_lengths": f"POST /giris HTTP/1.1\r\n{host}Content-Length: 1\r\nContent-Length: 2\r\n\r\nab",
            "plus_length": f"POST /giris HTTP/1.1\r\n{host}Content-Length: +5\r\n\r\nabcde",
            "get_with_body": f"GET /giris HTTP/1.1\r\n{host}Content-Length: 3\r\n\r\nabc",
            "absolute_target": f"GET http://saldirgan.example/ HTTP/1.1\r\n{host}\r\n",
            "bad_version": f"GET / HTTP/2.0\r\n{host}\r\n",
            "http09": "GET /\r\n\r\n",
            "folded_header": f"GET / HTTP/1.1\r\n{host}X-A: 1\r\n folded\r\n\r\n",
            "no_colon": f"GET / HTTP/1.1\r\n{host}bozuk-satir\r\n\r\n",
            "space_in_name": f"GET / HTTP/1.1\r\n{host}X A: 1\r\n\r\n",
            "nul_in_value": f"GET / HTTP/1.1\r\n{host}X-A: a\x00b\r\n\r\n",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                reply = parse_raw(self.raw(text.encode("latin-1")))
                self.assertEqual(400, reply.status)
                self.assert_security_headers(reply)
        self.assertEqual([], self.repository.verified)

    def test_bad_form_bodies_are_400(self) -> None:
        cookie, csrf = self.open_session()
        bodies = (
            f"csrf={csrf}&csrf={csrf}".encode(),
            f"csrf={csrf}&ses=%zz".encode(),
            f"csrf={csrf}&ses=%ff".encode(),
            f"csrf={csrf}&ses=ogrenci".encode() + "ş".encode("utf-8"),
            ("&".join(f"a{index}=1" for index in range(20))).encode(),
        )
        for body in bodies:
            with self.subTest(body=body[-24:]):
                reply = self.request(
                    "POST",
                    "/eylem/zil",
                    body=body,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Origin": self.origin,
                    },
                    cookie=cookie,
                )
                self.assertEqual(400, reply.status)
        self.assertEqual([], self.service.calls)

    def test_header_limits(self) -> None:
        host = f"Host: {HOST}:{self.port}\r\n"
        many = "".join(f"X-{index}: 1\r\n" for index in range(60))
        too_many = parse_raw(self.raw(f"GET /giris HTTP/1.1\r\n{host}{many}\r\n".encode()))
        self.assertEqual(431, too_many.status)
        big = parse_raw(
            self.raw(f"GET /giris HTTP/1.1\r\n{host}X-Big: {'a' * 9000}\r\n\r\n".encode())
        )
        self.assertEqual(431, big.status)
        self.assert_security_headers(big)
        long_line = parse_raw(
            self.raw(f"GET /{'a' * 3000} HTTP/1.1\r\n{host}\r\n".encode())
        )
        self.assertEqual(414, long_line.status)

    def test_static_files_are_fixed_and_traversal_is_404(self) -> None:
        asset_dir = Path(remote_panel.__file__).resolve().parent / "assets" / "panel"
        css = self.request("GET", "/panel.css")
        self.assertEqual(200, css.status)
        self.assertEqual((asset_dir / "panel.css").read_bytes(), css.body)
        self.assertEqual("text/css; charset=utf-8", css.header("content-type"))
        self.assert_security_headers(css)
        script = self.request("GET", "/panel.js")
        self.assertEqual((asset_dir / "panel.js").read_bytes(), script.body)
        self.assertEqual("text/javascript; charset=utf-8", script.header("content-type"))
        self.assert_security_headers(script)
        for path in (
            "/panel.css/../../../remote_access.py",
            "/../remote_access.py",
            "/..%2f..%2fremote_access.py",
            "/%2e%2e/%2e%2e/auth.py",
            "/assets/panel/panel.css",
            "//panel.css",
            "/panel.css/",
            "/PANEL.CSS",
            "/panel.css%00.js",
            "/..\\..\\app.py",
            "/uzak-erisim.json",
            "/favicon.ico",
            "/bilinmeyen",
        ):
            with self.subTest(path=path):
                reply = self.request("GET", path)
                self.assertEqual(404, reply.status)
                self.assert_security_headers(reply)
                self.assertNotIn("import", reply.text)

    def test_security_headers_on_every_response_type(self) -> None:
        cookie, csrf = self.open_session()
        replies = {
            "giris": self.request("GET", "/giris"),
            "panel": self.request("GET", "/", cookie=cookie),
            "json": self.request("GET", "/durum.json", cookie=cookie),
            "json401": self.request("GET", "/durum.json"),
            "yonlendirme": self.request("GET", "/"),
            "eylem": self.post("/eylem/ertele", {"csrf": csrf}, cookie=cookie),
            "403": self.post("/eylem/ertele", {}, cookie=cookie),
            "404": self.request("GET", "/yok"),
            "405": self.request("GET", "/cikis"),
            "421": self.request("GET", "/", host="x.example"),
            "css": self.request("GET", "/panel.css"),
        }
        self.assertEqual(
            [200, 200, 200, 401, 303, 303, 403, 404, 405, 421, 200],
            [reply.status for reply in replies.values()],
        )
        for name, reply in replies.items():
            with self.subTest(response=name):
                self.assert_security_headers(reply)
        self.service.status_error = RuntimeError("gizli ayrıntı")
        for path in ("/", "/durum.json"):
            with self.subTest(path=path):
                failed = self.request("GET", path, cookie=cookie)
                self.assertEqual(500, failed.status)
                self.assert_security_headers(failed)
                self.assertNotIn("gizli", failed.text)
        self.assertNotIn("gizli", self.log_text())

    def test_logging_never_touches_missing_stderr(self) -> None:
        # Penceresiz exe'de sys.stderr None'dır; her günlük yolu buna dayanmalı.
        cookie, _ = self.open_session()
        saved_err, saved_out = sys.stderr, sys.stdout
        sys.stderr = None
        sys.stdout = None
        try:
            ok = self.request("GET", "/giris")
            missing = self.request("GET", "/yok")
            broken = parse_raw(self.raw(b"BOZUK\r\n\r\n"))
            self.service.status_error = RuntimeError("x")
            failed = self.request("GET", "/", cookie=cookie)
            inner = self.server._server
            assert inner is not None
            try:
                raise ValueError("işleyici dışı hata")
            except ValueError:
                inner.handle_error(None, (HOST, 1))
            handler = remote_panel._PanelHandler.__new__(remote_panel._PanelHandler)
            handler.log_message("%s", "x")
            handler.log_error("%s", "x")
            handler.log_request(200, 1)
            after = self.request("GET", "/giris")
        finally:
            sys.stderr, sys.stdout = saved_err, saved_out
        self.assertEqual(
            [200, 404, 400, 500, 200],
            [ok.status, missing.status, broken.status, failed.status, after.status],
        )
        self.assertTrue(self.server.is_running)
        self.assertIn("panel_isleyici_hatasi", self.log_text())


class PanelPageTests(PanelTestCase):
    def test_panel_page_content(self) -> None:
        cookie, csrf = self.open_session()
        text = self.request("GET", "/", cookie=cookie).text
        self.assertIn('<html lang="tr">', text)
        self.assertIn("30.11.2026 10:00:00", text)
        self.assertIn('id="sonraki-saat">10:12<', text)
        self.assertIn('id="sonraki-ad">3. ders giriş<', text)
        self.assertIn('id="sonraki-sure">12 dk 5 sn sonra<', text)
        self.assertIn("Çalan ses yok.", text)
        self.assertIn("Ziller etkin", text)
        self.assertIn("Kalan erteleme hakkı: 3 kez, 25 dk.", text)
        self.assertIn("Sonraki zili 5 dk ertele", text)
        # Yalnız o an işe yarayan sessize alma düğmesi görünür.
        self.assertIn('id="form-sustur">', text)
        self.assertIn('id="form-kaldir" hidden>', text)
        self.assertIn(f'name="csrf" value="{csrf}"', text)
        # Yalnız güvenli sesler düğme olarak sunulur; duraklatma sunulmaz.
        offered = re.findall(r'name="ses" value="([^"]*)"', text)
        self.assertEqual(["ogrenci", "ogretmen", "teneffus", "blok_gecis", "anons"], offered)
        for sound_id in DRILL_SOUNDS | CONFIRM_SOUNDS:
            self.assertNotIn(f'value="{sound_id}"', text)
        self.assertNotIn("duraklat", re.sub(r"<p id=\"rozetler\">.*?</p>", "", text).lower())
        # Satır içi betik/biçem ve dış kaynak yoktur; sayfa betiksiz çalışır.
        self.assertNotIn("style=", text)
        self.assertNotIn("onclick", text)
        self.assertEqual(['<script src="/panel.js" defer>'], re.findall(r"<script[^>]*>", text))
        self.assertEqual(text.count("<form"), text.count('method="post"'))
        self.assertNotRegex(text, r"(?:href|src|action)=\"(?!/)")

    def test_state_badges_and_playing_line(self) -> None:
        cookie, _ = self.open_session()
        self.service.snapshot = snapshot(
            muted_today=True,
            paused=True,
            playing_label="Öğrenci zili",
            playing_source="panel",
            playing_since="2026-11-30T09:59:58",
            next_event_label=None,
            next_event_time=None,
            deferral_remaining_count=None,
            deferral_remaining_minutes=None,
            notices=({"level": "uyarı", "message": "Zil kaçırıldı", "time": "09:40:00"},),
        )
        text = self.request("GET", "/", cookie=cookie).text
        self.assertIn("Bugün ziller sessizde", text)
        self.assertIn("Ziller duraklatılmış", text)
        self.assertIn("Öğrenci zili · panelden · başlangıç 09:59:58", text)
        self.assertIn("Yaklaşan zil yok.", text)
        self.assertIn("Ertelenecek yaklaşan zil yok.", text)
        self.assertIn("09:40:00 · uyarı · Zil kaçırıldı", text)

    def test_next_day_event_shows_date(self) -> None:
        view = remote_panel._view(snapshot(next_event_time="2026-12-01T08:30:00"))
        self.assertEqual(
            {"saat": "yarın 08:30", "ad": "3. ders giriş", "sure": "22 sa 30 dk sonra"}, view["sonraki"]
        )
        for stamp, expected in (
            ("2026-12-04T08:30:00", "Cuma 08:30"),
            ("2026-12-07T08:30:00", "07.12.2026 08:30"),
        ):
            self.assertEqual(expected, remote_panel._view(snapshot(next_event_time=stamp))["sonraki"]["saat"])
        self.assertEqual("şimdi", remote_panel._countdown(-5))
        self.assertEqual("59 sn sonra", remote_panel._countdown(59.9))

    def test_no_countdown_for_a_bell_that_will_not_ring(self) -> None:
        # Geri sayım "zil çalacak" demektir; sessize alınmış ya da duraklatılmışken yanıltır.
        muted = remote_panel._view(snapshot(muted_today=True))["sonraki"]
        self.assertEqual(("10:12", "çalmayacak (bugün sessizde)"), (muted["saat"], muted["sure"]))
        paused = remote_panel._view(snapshot(paused=True))["sonraki"]
        self.assertEqual("çalmayacak (ziller duraklatıldı)", paused["sure"])
        # Sessize alma yalnız bugünü kapsar; yarının zili çalacaktır.
        tomorrow = remote_panel._view(snapshot(muted_today=True, next_event_time="2026-12-01T08:30:00"))
        self.assertEqual("22 sa 30 dk sonra", tomorrow["sonraki"]["sure"])

    def test_recess_music_is_reported_as_playing(self) -> None:
        self.assertEqual("Teneffüs müziği", remote_panel._view(snapshot(music_playing=True))["calan"])

    def test_dynamic_text_is_escaped_everywhere(self) -> None:
        cookie, csrf = self.open_session()
        self.service.snapshot = snapshot(
            school_name=XSS,
            version=XSS,
            next_event_label=XSS,
            playing_label=XSS,
            playing_source=XSS,
            playing_since="2026-11-30T09:59:58",
            notices=({"level": XSS, "message": XSS, "time": XSS},),
        )
        self.service.result = ServiceResult(False, "reddedildi", XSS)
        self.post("/eylem/ertele", {"csrf": csrf}, cookie=cookie)
        reply = self.request("GET", "/", cookie=cookie)
        text = reply.text
        self.assertEqual(200, reply.status)
        self.assertNotIn("<script>alert", text)
        self.assertNotIn("alert(1)</script>", text)
        self.assertGreaterEqual(
            text.count("&lt;script&gt;alert(1)&lt;/script&gt;&quot;&#x27;&amp;"), 7
        )
        self.assertEqual(['<script src="/panel.js" defer>'], re.findall(r"<script[^>]*>", text))
        status = self.request("GET", "/durum.json", cookie=cookie)
        self.assertEqual("application/json; charset=utf-8", status.header("content-type"))
        self.assertNotIn(b"<", status.body)
        payload = json.loads(status.body)
        self.assertEqual(XSS, payload["school_name"])
        self.assertEqual(XSS, payload["gorunum"]["sonraki"]["ad"])

    def test_status_json_shape(self) -> None:
        cookie, _ = self.open_session()
        reply = self.request("GET", "/durum.json", cookie=cookie)
        self.assertEqual(200, reply.status)
        payload = json.loads(reply.body)
        self.assertEqual("Deneme Anadolu Lisesi", payload["school_name"])
        self.assertEqual({"label": "3. ders giriş", "time": "2026-11-30T10:12:05"}, payload["next_event"])
        self.assertEqual(
            {"saat", "sonraki", "calan", "rozetler", "erteleme", "bildirimler", "zil", "sustur"},
            set(payload["gorunum"]),
        )
        self.assertEqual({"acik": False, "kaldirilabilir": True, "neden": ""}, payload["gorunum"]["sustur"])
        self.assertEqual([{"tur": "tamam", "metin": "Ziller etkin"}], payload["gorunum"]["rozetler"])
        # Yayın kapısı (K10) açık: düğmeler etkin, gerekçe yok.
        self.assertEqual({"izinli": True, "neden": ""}, payload["gorunum"]["zil"])
        self.assertEqual({"allowed": True, "code": None, "reason": None}, payload["ring"])

    def test_unmute_button_is_disabled_when_the_bell_computer_muted_the_day(self) -> None:
        from okul_zili.services import UNMUTE_REFUSED_MESSAGE

        cookie, _ = self.open_session()
        page = self.request("GET", "/", cookie=cookie).text
        self.assertIn('<button class="ikincil" id="sustur-kaldir">', page)
        self.assertIn('id="sustur-neden" hidden>', page)
        self.service.snapshot = snapshot(muted_today=True, unmute_allowed=False)
        page = self.request("GET", "/", cookie=cookie).text
        self.assertIn('<button class="ikincil" id="sustur-kaldir" disabled>', page)
        self.assertNotIn('id="sustur-neden" hidden', page)
        self.assertIn("zil bilgisayarından sessize alındı; panelden kaldırılamaz", page)
        # "Sesi durdur" ve erteleme açık kalır.
        today = page.split("<h2>Bugün</h2>", 1)[1].split("</section>", 1)[0]
        self.assertEqual(1, today.count("disabled"))
        payload = json.loads(self.request("GET", "/durum.json", cookie=cookie).body)
        self.assertEqual(
            {"acik": True, "kaldirilabilir": False, "neden": UNMUTE_REFUSED_MESSAGE}, payload["gorunum"]["sustur"]
        )
        self.assertFalse(payload["unmute_allowed"])
        script = (Path(remote_panel.__file__).parent / "assets" / "panel" / "panel.js").read_text(encoding="utf-8")
        self.assertIn('el("sustur-kaldir")', script)
        self.assertIn("kaldir.disabled = !kaldirilabilir", script)

    def test_ring_buttons_are_disabled_with_the_reason_while_the_gate_is_closed(self) -> None:
        cookie, _ = self.open_session()
        page = self.request("GET", "/", cookie=cookie).text
        ring_section = page.split('id="zil-dugmeleri"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn("disabled", ring_section)
        self.assertIn('id="zil-neden" hidden>', page)
        reason = "Okul saati dışında panelden zil çalınamaz <b>"
        self.service.snapshot = snapshot(
            ring_allowed=False, ring_blocked_code="kapi_saat_disi", ring_blocked_reason=reason
        )
        page = self.request("GET", "/", cookie=cookie).text
        ring_section = page.split('id="zil-dugmeleri"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(ring_section.count("<button disabled>"), ring_section.count("<button"))
        self.assertGreaterEqual(ring_section.count("<button disabled>"), 5)
        self.assertIn("Okul saati dışında panelden zil çalınamaz &lt;b&gt;</p>", page)
        self.assertNotIn('id="zil-neden" hidden', page)
        # "Sesi durdur" ve öbür eylemler açık kalır.
        self.assertIn("Sesi durdur</button>", page)
        self.assertNotIn("disabled", page.replace(ring_section, ""))
        payload = json.loads(self.request("GET", "/durum.json", cookie=cookie).body)
        self.assertEqual({"izinli": False, "neden": reason}, payload["gorunum"]["zil"])
        self.assertEqual("kapi_saat_disi", payload["ring"]["code"])


class ActionTests(PanelTestCase):
    def test_ring_safe_sound_calls_service_as_fixed_panel_actor(self) -> None:
        cookie, csrf = self.open_session()
        reply = self.post("/eylem/zil", {"csrf": csrf, "ses": "ogrenci"}, cookie=cookie)
        self.assertEqual((303, "/"), (reply.status, reply.header("location")))
        self.assertEqual(1, len(self.service.calls))
        name, actor, sound_id, kwargs = self.service.calls[0]
        self.assertEqual(("ring", "ogrenci", {}), (name, sound_id, kwargs))
        self.assertEqual(("nobetci", "panel", HOST), (actor.role, actor.label, actor.origin))
        page = self.request("GET", "/", cookie=cookie).text
        self.assertIn("İşlem yapıldı.", page)
        # İleti bir kez gösterilir.
        self.assertNotIn("İşlem yapıldı.", self.request("GET", "/", cookie=cookie).text)

    def test_ceremony_and_drill_sounds_posted_by_hand_are_refused(self) -> None:
        cookie, csrf = self.open_session()
        for sound_id in sorted(DRILL_SOUNDS | CONFIRM_SOUNDS) + ["", "yok", "../ogrenci", "OGRENCI"]:
            with self.subTest(sound=sound_id):
                reply = self.post(
                    "/eylem/zil",
                    {"csrf": csrf, "ses": sound_id, "confirmed": "true", "onay": "evet"},
                    cookie=cookie,
                )
                self.assertEqual(303, reply.status)
                self.assertIn(
                    "Bu ses panelden çalınamaz.", self.request("GET", "/", cookie=cookie).text
                )
        self.assertEqual([], self.service.calls)
        self.assertIn("panel_ses_reddi", self.log_text())
        self.assertNotIn("../ogrenci", self.log_text())

    def test_duplicate_submit_is_ignored_for_three_seconds(self) -> None:
        cookie, csrf = self.open_session()
        fields = {"csrf": csrf, "ses": "ogrenci"}
        self.post("/eylem/zil", fields, cookie=cookie)
        self.clock.advance(2.9)
        second = self.post("/eylem/zil", fields, cookie=cookie)
        self.assertEqual(303, second.status)
        self.assertEqual(1, len(self.service.calls))
        # Çift tıklamada ilk isteğin sonucu gösterilir, uyarı onu ezmez.
        self.assertIn("İşlem yapıldı.", self.request("GET", "/", cookie=cookie).text)
        self.post("/eylem/zil", fields, cookie=cookie)
        self.assertEqual(1, len(self.service.calls))
        self.assertIn(
            "Aynı istek az önce alındı; yinelenmedi.", self.request("GET", "/", cookie=cookie).text
        )
        # Başka eylem ve başka oturum yineleme sayılmaz.
        self.post("/eylem/zil", {"csrf": csrf, "ses": "ogretmen"}, cookie=cookie)
        other_cookie, other_csrf = self.open_session()
        self.post("/eylem/zil", {"csrf": other_csrf, "ses": "ogrenci"}, cookie=other_cookie)
        self.assertEqual(3, len(self.service.calls))
        self.clock.advance(0.2)
        self.post("/eylem/zil", fields, cookie=cookie)
        self.assertEqual(4, len(self.service.calls))

    def test_refused_action_can_be_retried_at_once(self) -> None:
        cookie, csrf = self.open_session()
        fields = {"csrf": csrf, "ses": "ogrenci"}
        self.service.result = ServiceResult(False, "mesgul", "Başka bir zil çalıyor.")
        self.post("/eylem/zil", fields, cookie=cookie)
        self.service.result = ServiceResult(True, "tamam", "Öğrenci zili çalınıyor.")
        self.post("/eylem/zil", fields, cookie=cookie)
        self.assertEqual(2, len(self.service.calls))
        self.assertIn("Öğrenci zili çalınıyor.", self.request("GET", "/", cookie=cookie).text)

    def test_stop_and_mute_are_never_swallowed_as_duplicates(self) -> None:
        # Durdurma ve susturma hedef durumludur: yinelenmesi zararsız, yutulması
        # zararlıdır (yanlış zil çalındıktan hemen sonra ikinci "Sesi durdur").
        cookie, csrf = self.open_session()
        self.post("/eylem/durdur", {"csrf": csrf}, cookie=cookie)
        self.post("/eylem/zil", {"csrf": csrf, "ses": "teneffus"}, cookie=cookie)
        self.post("/eylem/durdur", {"csrf": csrf}, cookie=cookie)
        self.post("/eylem/durdur", {"csrf": csrf}, cookie=cookie)
        self.assertEqual(
            ["stop_audio", "ring", "stop_audio", "stop_audio"],
            [call[0] for call in self.service.calls],
        )
        self.assertNotIn("yinelenmedi", self.request("GET", "/", cookie=cookie).text)
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "ac"}, cookie=cookie)
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "ac"}, cookie=cookie)
        self.assertEqual(2, [call[0] for call in self.service.calls].count("set_muted_today"))
        # Yan etkisi yinelenen erteleme korunur.
        self.post("/eylem/ertele", {"csrf": csrf}, cookie=cookie)
        self.request("GET", "/", cookie=cookie)
        self.post("/eylem/ertele", {"csrf": csrf}, cookie=cookie)
        self.assertEqual(1, [call[0] for call in self.service.calls].count("defer_next"))
        self.assertIn("yinelenmedi", self.request("GET", "/", cookie=cookie).text)

    def test_mute_uses_explicit_target_state(self) -> None:
        cookie, csrf = self.open_session()
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "ac"}, cookie=cookie)
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "kapat"}, cookie=cookie)
        self.assertEqual(
            [("set_muted_today", True), ("set_muted_today", False)],
            [(call[0], call[2]) for call in self.service.calls],
        )
        for target in ("", "degistir", "true", "1"):
            with self.subTest(target=target):
                reply = self.post("/eylem/sustur", {"csrf": csrf, "hedef": target}, cookie=cookie)
                self.assertEqual(400, reply.status)
        self.assertEqual(2, len(self.service.calls))

    def test_defer_is_fixed_to_five_minutes_and_stop_never_confirms(self) -> None:
        cookie, csrf = self.open_session()
        self.post("/eylem/ertele", {"csrf": csrf, "minutes": "120", "dakika": "120"}, cookie=cookie)
        self.post(
            "/eylem/durdur", {"csrf": csrf, "confirmed": "true", "onay": "evet"}, cookie=cookie
        )
        self.assertEqual("defer_next", self.service.calls[0][0])
        self.assertEqual(5, self.service.calls[0][2])
        self.assertEqual(("stop_audio", {}), (self.service.calls[1][0], self.service.calls[1][2]))
        self.assertEqual(
            [],
            [call for call in self.service.calls if call[0] == "set_paused"],
        )

    def test_pause_is_not_reachable(self) -> None:
        cookie, csrf = self.open_session()
        for path in ("/eylem/duraklat", "/eylem/surdur", "/eylem/dizi"):
            with self.subTest(path=path):
                self.assertEqual(404, self.post(path, {"csrf": csrf}, cookie=cookie).status)
        self.assertEqual([], self.service.calls)

    def test_service_exception_becomes_friendly_message(self) -> None:
        cookie, csrf = self.open_session()
        self.service.action_error = RuntimeError("gizli yol C:/veri")
        reply = self.post("/eylem/durdur", {"csrf": csrf}, cookie=cookie)
        self.assertEqual(303, reply.status)
        page = self.request("GET", "/", cookie=cookie).text
        self.assertIn("İşlem tamamlanamadı.", page)
        self.assertNotIn("gizli", page + self.log_text())


class RealServiceTests(PanelMixin, ServiceTestCase):
    """Gerçek ``BellService`` + gerçek depo: uçtan uca (ses arka ucu sahtedir)."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._directory.cleanup)
        cls.panel_password = generate_password()
        cls.panel_repository = RemoteAccessRepository.for_data_dir(Path(cls._directory.name))
        cls.panel_repository.set_password(cls.panel_password)
        cls.panel_repository.set_enabled(True)

    def setUp(self) -> None:
        super().setUp()
        self.server = self.start_panel(self.service, self.panel_repository)

    def login(self) -> tuple[str, str]:
        reply = self.post("/giris", {"parola": self.panel_password})
        self.assertEqual(303, reply.status)
        cookie = (reply.header("set-cookie") or "").split(";")[0]
        page = self.request("GET", "/", cookie=cookie).text
        match = re.search(r'name="csrf" value="([^"]+)"', page)
        assert match is not None
        return cookie, match.group(1)

    def test_login_ring_and_audit_trail(self) -> None:
        self.assertEqual(
            "/giris?m=hatali", self.post("/giris", {"parola": "yanlis-parola-1"}).header("location")
        )
        cookie, csrf = self.login()
        reply = self.post("/eylem/zil", {"csrf": csrf, "ses": "ogrenci"}, cookie=cookie)
        self.assertEqual(303, reply.status)
        self.assertTrue(self.service.wait_idle(TIMEOUT))
        self.assertEqual(1, len(self.backend.played()))
        audit = self.records("eylem")
        self.assertEqual(1, len(audit))
        self.assertEqual(
            ("panel", "nobetci", HOST, "zil_cal", "ogrenci", "tamam"),
            tuple(audit[0][key] for key in ("aktor", "rol", "kaynak", "eylem", "ses", "sonuc")),
        )
        page = self.request("GET", "/", cookie=cookie).text
        self.assertIn(self.config.school_name, page)
        self.assertIn("çalınıyor.", page)

    def test_drill_sound_never_plays_from_panel(self) -> None:
        cookie, csrf = self.login()
        for sound_id in ("tatbikat_deprem", "afad_kirmizi_alarm", "istiklal_sozlu"):
            self.post(
                "/eylem/zil", {"csrf": csrf, "ses": sound_id, "confirmed": "true"}, cookie=cookie
            )
        self.assertTrue(self.service.wait_idle(TIMEOUT))
        self.assertEqual([], self.backend.played())

    def test_protected_broadcast_cannot_be_stopped_from_panel(self) -> None:
        from tests.test_services import local

        cookie, csrf = self.login()
        self.start_held(local(), "tatbikat_deprem", confirmed=True)
        self.post("/eylem/durdur", {"csrf": csrf, "onay": "evet"}, cookie=cookie)
        self.assertIsNotNone(self.playback.current())
        self.assertIn("onay", self.request("GET", "/", cookie=cookie).text)
        status = json.loads(self.request("GET", "/durum.json", cookie=cookie).body)
        self.assertTrue(status["playing"]["protected"])

    def test_mute_and_defer_reach_scheduler(self) -> None:
        cookie, csrf = self.login()
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "ac"}, cookie=cookie)
        self.assertTrue(self.scheduler.is_muted(self.clock.now()))
        self.assertIn("Bugün ziller sessizde", self.request("GET", "/", cookie=cookie).text)
        self.post("/eylem/sustur", {"csrf": csrf, "hedef": "kapat"}, cookie=cookie)
        self.assertFalse(self.scheduler.is_muted(self.clock.now()))
        self.post("/eylem/ertele", {"csrf": csrf}, cookie=cookie)
        self.assertEqual(
            ["bugun_sustur", "bugun_sustur", "ertele"],
            [item["eylem"] for item in self.records("eylem")],
        )
        self.assertFalse(self.scheduler.paused)

    def test_stop_invalidates_sessions(self) -> None:
        cookie, _ = self.login()
        self.server.stop()
        self.assertEqual(0, self.server.sessions.count())
        self.assertTrue(self.server.start(), self.server.last_error)
        self.assertEqual(303, self.request("GET", "/", cookie=cookie).status)


class LifecycleTests(PanelMixin, unittest.TestCase):
    def make(self, **options: object) -> PanelServer:
        self.log_handler = _ListHandler()
        logger = logging.Logger(f"okul-zili-panel-test-{id(self)}")
        logger.addHandler(self.log_handler)
        options.setdefault("port", 0)
        server = PanelServer(FakeService(), FakeRepository(), logger, **options)  # type: ignore[arg-type]
        self.addCleanup(server.stop)
        return server

    def test_start_and_stop_are_idempotent(self) -> None:
        self.server = self.make()
        self.assertFalse(self.server.is_running)
        self.assertIsNone(self.server.address)
        self.assertIsNone(self.server.url)
        self.server.stop()
        self.assertTrue(self.server.start())
        port = self.port
        self.assertTrue(self.server.start())
        self.assertEqual((HOST, port), self.server.address)
        self.assertEqual(f"http://127.0.0.1:{port}", self.server.url)
        self.assertTrue(self.server.is_running)
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.server.stop()
        self.server.stop()
        self.assertFalse(self.server.is_running)
        self.assertIsNone(self.server.address)
        with self.assertRaises(OSError):
            socket.create_connection((HOST, port), timeout=0.5).close()
        self.assertTrue(self.server.start(), self.server.last_error)
        self.assertEqual(200, self.request("GET", "/giris").status)
        log = self.log_text()
        self.assertEqual(2, log.count("panel_baslatildi"))
        self.assertEqual(1, log.count("panel_durduruldu"))

    def test_only_loopback_bind_is_accepted(self) -> None:
        for host in ("0.0.0.0", "", "localhost", "192.168.1.10", "::1", "::"):
            with self.subTest(host=host):
                server = self.make(host=host)
                self.assertFalse(server.start())
                self.assertFalse(server.is_running)
                self.assertEqual(
                    "Panelin yerel dinleyicisi yalnız 127.0.0.1 olabilir.", server.last_error
                )

    def test_invalid_port_does_not_raise(self) -> None:
        for port in (80, 1023, 65536, -1, "8765", True, None, 8765.0):
            with self.subTest(port=port):
                server = self.make(port=port)
                self.assertFalse(server.start())
                self.assertEqual("Panel kapı numarası geçersiz.", server.last_error)

    def test_port_in_use_returns_false_with_turkish_error(self) -> None:
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(blocker.close)
        blocker.bind((HOST, 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        server = self.make(port=port)
        self.assertFalse(server.start())
        self.assertEqual(f"Kapı {port} kullanımda.", server.last_error)
        self.assertFalse(server.is_running)
        self.assertIn("panel_baslatilamadi", self.log_text())
        server.stop()

        # İkinci panel örneği de aynı kapıyı alamaz (Windows'ta özel kullanım).
        self.server = self.make()
        self.assertTrue(self.server.start())
        second = self.make(port=self.port)
        self.assertFalse(second.start())
        self.assertEqual(f"Kapı {self.port} kullanımda.", second.last_error)
        self.assertEqual(200, self.request("GET", "/giris").status)
        # Hata, sonraki başarılı başlatmada temizlenir.
        self.server.stop()
        self.assertTrue(second.start(), second.last_error)
        self.assertIsNone(second.last_error)

    def test_stop_is_bounded_with_a_hanging_client(self) -> None:
        self.server = self.make()
        self.assertTrue(self.server.start())
        hanging = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
        self.addCleanup(hanging.close)
        hanging.settimeout(TIMEOUT)
        hanging.sendall(b"POST /giris HTTP/1.1\r\nHost: 127.0.0.1")
        # Yarım istek açıkken sunucu başkalarına yanıt vermeyi sürdürür.
        for _ in range(3):
            self.assertEqual(200, self.request("GET", "/giris").status)
        self.assertGreaterEqual(self.server.active_connections, 1)
        started = time.monotonic()
        self.server.stop()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, remote_panel.STOP_TIMEOUT_SECONDS + 1.0)
        self.assertFalse(self.server.is_running)
        try:
            self.assertEqual(b"", hanging.recv(64))
        except ConnectionError:
            pass

    def test_slow_client_is_dropped_at_request_deadline(self) -> None:
        self.server = self.make(request_timeout=0.3)
        self.assertTrue(self.server.start())
        slow = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
        self.addCleanup(slow.close)
        slow.settimeout(TIMEOUT)
        slow.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1")
        self.assertEqual(200, self.request("GET", "/giris").status)
        # Sunucu süre dolunca bağlantıyı yanıtsız kapatır (recv bunu bekler).
        try:
            self.assertEqual(b"", slow.recv(64))
        except ConnectionError:
            pass
        self.assertEqual(200, self.request("GET", "/giris").status)

    def _handler_threads(self) -> set[threading.Thread]:
        return {item for item in threading.enumerate() if "process_request_thread" in item.name}

    def test_stop_wakes_waiting_handlers_well_before_the_request_deadline(self) -> None:
        # Windows'ta başka iş parçacığından kapatma bekleyen okumayı uyandırmaz;
        # işleyiciler durdurma bayrağını kısa okuma dilimlerinde görüp çıkar.
        before = self._handler_threads()
        self.server = self.make(request_timeout=60.0, read_timeout=60.0)
        self.assertTrue(self.server.start())
        clients = []
        for index in range(4):
            client = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
            self.addCleanup(client.close)
            if index == 0:
                client.sendall(b"POST /giris HTTP/1.1\r\nHost: 127.0.0.1")
            clients.append(client)
        # Bağlantılar sırayla kabul edilir: bu istek yanıtlandıysa öncekilerin
        # işleyicileri başlamıştır.
        self.assertEqual(200, self.request("GET", "/giris").status)
        self.assertGreaterEqual(self.server.active_connections, 4)
        waiting = {item for item in self._handler_threads() - before if item.is_alive()}
        self.assertGreaterEqual(len(waiting), 4)
        started = time.monotonic()
        self.server.stop()
        for item in waiting:
            item.join(max(0.0, started + 4.0 - time.monotonic()))
        self.assertEqual([], [item.name for item in waiting if item.is_alive()])
        self.assertLess(time.monotonic() - started, 5.0)

    def _login_head(self, length: int = 100) -> bytes:
        """Başlıkları eksiksiz ve geçerli, gövdesi gönderilmemiş giriş isteği."""
        return (
            f"POST /giris HTTP/1.0\r\nHost: {HOST}:{self.port}\r\n"
            f"Origin: http://{HOST}:{self.port}\r\n"
            "Content-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {length}\r\n\r\n"
        ).encode("ascii")

    def _assert_dropped(self, client: socket.socket) -> None:
        """Sunucu bağlantıyı yanıtsız kapatana kadar bekler (uyku yok; recv bekler)."""
        try:
            self.assertEqual(b"", client.recv(64))
        except ConnectionError:
            pass

    def test_idle_connection_is_dropped_at_the_read_deadline_not_the_total(self) -> None:
        self.server = self.make(request_timeout=60.0, read_timeout=0.3)
        self.assertTrue(self.server.start())
        idle = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
        self.addCleanup(idle.close)
        idle.settimeout(TIMEOUT)
        started = time.monotonic()
        self._assert_dropped(idle)
        # 60 sn'lik toplam süre değil, okuma süresi uygulandı.
        self.assertLess(time.monotonic() - started, TIMEOUT)

    def test_headers_without_body_cannot_hold_all_slots_past_the_read_deadline(self) -> None:
        # Final denetim bulgusu: başlığı tamam, gövdesi gelmeyen 16 bağlantı
        # yuvaları toplam süre (10 sn) boyunca tutuyordu. Okuma süresi gövdeyi
        # de kapsar; toplam süre burada bilerek çok uzundur.
        self.server = self.make(request_timeout=60.0, read_timeout=0.4)
        self.assertTrue(self.server.start())
        held = []
        for _ in range(remote_panel.MAX_CONNECTIONS):
            client = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
            self.addCleanup(client.close)
            client.settimeout(TIMEOUT)
            client.sendall(self._login_head())
            held.append(client)
        started = time.monotonic()
        for client in held:
            self._assert_dropped(client)
        self.assertLess(time.monotonic() - started, TIMEOUT)
        # Sunucu soketi kapattıktan hemen sonra yuvayı bırakır.
        deadline = time.monotonic() + TIMEOUT
        while self.server.active_connections and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        self.assertEqual(0, self.server.active_connections)
        self.assertEqual(200, self.request("GET", "/giris").status)
        # Gövdesi gelmeyen giriş parolayı hiç denemedi, günlüğe giriş yazmadı.
        self.assertEqual([], self.log_records("panel_giris"))

    def test_body_arriving_within_the_read_deadline_is_served(self) -> None:
        self.server = self.make(request_timeout=60.0, read_timeout=TIMEOUT)
        self.assertTrue(self.server.start())
        body = b"parola=yanlis"
        client = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
        self.addCleanup(client.close)
        client.settimeout(TIMEOUT)
        client.sendall(self._login_head(len(body)))
        # Bağlantılar sırayla kabul edilir: bu yanıt geldiyse ilk işleyici gövdeyi bekliyor.
        self.assertEqual(200, self.request("GET", "/giris").status)
        client.sendall(body)
        answer = b""
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            answer += chunk
        self.assertTrue(answer.startswith(b"HTTP/1.0 303 "), answer[:40])
        self.assertIn(b"Location: /giris?m=hatali", answer)

    def test_cheap_checks_reject_a_post_without_waiting_for_its_body(self) -> None:
        # Süreler bilerek çok uzun: sunucu gövdeyi bekleseydi istemci (5 sn)
        # zaman aşımına düşerdi. Gövdenin tek baytı bile gönderilmez.
        self.server = self.make(request_timeout=60.0, read_timeout=60.0)
        self.assertTrue(self.server.start())
        host = f"{HOST}:{self.port}"
        form = "Content-Type: application/x-www-form-urlencoded\r\nContent-Length: 100\r\n"
        origin = f"Origin: http://{host}\r\n"
        cases = {
            "yol": (f"POST /yok HTTP/1.0\r\nHost: {host}\r\n{origin}{form}\r\n", 404),
            "get_yolu": (f"POST /durum.json HTTP/1.0\r\nHost: {host}\r\n{origin}{form}\r\n", 405),
            "icerik_turu": (
                f"POST /giris HTTP/1.0\r\nHost: {host}\r\n{origin}"
                "Content-Type: text/plain\r\nContent-Length: 100\r\n\r\n",
                415,
            ),
            "kaynak_yok": (f"POST /giris HTTP/1.0\r\nHost: {host}\r\n{form}\r\n", 403),
            "yabanci_kaynak": (
                f"POST /giris HTTP/1.0\r\nHost: {host}\r\n"
                f"Origin: http://saldirgan.example\r\n{form}\r\n",
                403,
            ),
            "oturumsuz_eylem": (
                f"POST /eylem/durdur HTTP/1.0\r\nHost: {host}\r\n{origin}{form}\r\n",
                303,
            ),
            "gecersiz_cerez": (
                f"POST /eylem/zil HTTP/1.0\r\nHost: {host}\r\n{origin}"
                f"Cookie: oz_panel=uydurma\r\n{form}\r\n",
                303,
            ),
            "oturumsuz_cikis": (f"POST /cikis HTTP/1.0\r\nHost: {host}\r\n{origin}{form}\r\n", 303),
        }
        for name, (request, status) in cases.items():
            with self.subTest(case=name):
                started = time.monotonic()
                answer = self.raw(request.encode("ascii"))
                self.assertLess(time.monotonic() - started, TIMEOUT)
                self.assertTrue(answer, "yanıt gelmedi")
                reply = parse_raw(answer)
                self.assertEqual(status, reply.status)
                self.assert_security_headers(reply)
                if status == 303:
                    self.assertEqual("/giris?m=oturum", reply.header("location"))
        # İşleyici yanıtı gönderdikten hemen sonra yuvayı bırakır (gövde beklemez).
        deadline = time.monotonic() + TIMEOUT
        while self.server.active_connections and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        self.assertEqual(0, self.server.active_connections)

    def test_default_read_deadline_is_shorter_than_the_request_deadline(self) -> None:
        self.assertLessEqual(remote_panel.READ_TIMEOUT_SECONDS, 3.0)
        self.assertLess(remote_panel.READ_TIMEOUT_SECONDS, remote_panel.REQUEST_TIMEOUT_SECONDS)
        self.assertLess(remote_panel.RECV_SLICE_SECONDS, remote_panel.READ_TIMEOUT_SECONDS)
        # Okuma süresi toplam süreyi aşamaz.
        server = self.make(request_timeout=0.2, read_timeout=5.0)
        self.assertEqual(server._request_timeout, server._read_timeout)

    def test_connection_cap_answers_extra_connections_with_503(self) -> None:
        self.server = self.make(max_connections=2)
        self.assertTrue(self.server.start())
        held = []
        for _ in range(2):
            client = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
            self.addCleanup(client.close)
            client.sendall(b"GET / HTTP/1.1\r\n")
            held.append(client)
        # Bağlantılar sırayla kabul edilir: üçüncüsü sınırın üstündedir.
        extra = parse_raw(
            self.raw(f"GET /giris HTTP/1.1\r\nHost: {HOST}:{self.port}\r\n\r\n".encode())
        )
        self.assertEqual(503, extra.status)
        self.assertEqual("3", extra.header("retry-after"))
        self.assert_security_headers(extra)
        self.assertIn("meşgul", extra.text)
        self.assertNotIn("<", extra.text)
        self.assertEqual(2, self.server.active_connections)
        for client in held:
            client.close()
        # Kapatılan bağlantıların iş parçacıkları sayacı biraz gecikmeyle
        # düşürür; o arada gelen istek haklı olarak yine 503 alabilir.
        deadline = time.monotonic() + TIMEOUT
        answer = b""
        while not answer.startswith(b"HTTP/1.0 200 ") and time.monotonic() < deadline:
            answer = self.raw(f"GET /giris HTTP/1.1\r\nHost: {HOST}:{self.port}\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.0 200 "))
        self.assertIn("panel_baglanti_reddi", self.log_text())

    def test_log_is_rate_limited(self) -> None:
        self.server = self.make()
        self.assertTrue(self.server.start())
        for _ in range(remote_panel.LOG_BURST + 15):
            self.assertEqual(404, self.request("GET", "/yok").status)
        self.assertLessEqual(self.log_text().count("panel_istek_reddi"), remote_panel.LOG_BURST)

    def test_refusal_threads_are_bounded(self) -> None:
        self.server = self.make(max_connections=1)
        self.assertTrue(self.server.start())
        held = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
        self.addCleanup(held.close)
        held.sendall(b"GET / HTTP/1.1\r\n")
        extras = []
        for _ in range(remote_panel.MAX_REFUSAL_THREADS + 6):
            client = socket.create_connection((HOST, self.port), timeout=TIMEOUT)
            self.addCleanup(client.close)
            client.settimeout(TIMEOUT)
            extras.append(client)
        answers = []
        for client in extras:
            data = b""
            try:
                while True:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            except ConnectionError:
                pass
            answers.append(data)
        # Her fazla bağlantı ya 503 alır ya da yanıtsız kapanır; hiçbiri asılı kalmaz.
        for data in answers:
            self.assertTrue(data == b"" or data.startswith(b"HTTP/1.0 503 "), data[:40])
        self.assertGreaterEqual(sum(1 for data in answers if data), 1)
        self.assertEqual(1, self.server.active_connections)

    def test_self_test_passes(self) -> None:
        ok, message = self_test()
        self.assertTrue(ok, message)
        self.assertIn("başarılı", message)


class SourceTests(unittest.TestCase):
    def test_panel_sources_reference_no_external_resource(self) -> None:
        package = Path(remote_panel.__file__).resolve().parent
        sources = [
            package / "remote_panel.py",
            package / "assets" / "panel" / "panel.css",
            package / "assets" / "panel" / "panel.js",
        ]
        # Belgelenmiş geri döngü biçimleri: kaynak denetimi ve panel adresi.
        allowed_tails = ('"', "<Host>", "{address[0]}:{address[1]}", "{address}:{bound}")
        for source in sources:
            text = source.read_text(encoding="utf-8")
            with self.subTest(source=source.name):
                self.assertNotIn("https://", text)
                self.assertNotIn("//cdn", text.lower())
                self.assertNotIn("googleapis", text)
                for match in re.finditer(r"http://", text):
                    tail = text[match.end() : match.end() + 40]
                    self.assertTrue(
                        tail.startswith(allowed_tails), f"{source.name}: http://{tail!r}"
                    )
                if source.suffix != ".py":
                    self.assertNotIn("http:", text)
                    self.assertNotIn("@import", text)
                    self.assertNotIn("url(", text)
                    self.assertNotRegex(text, r"[\"'(]//")

    def test_assets_ship_in_wheel_and_packages(self) -> None:
        root = Path(remote_panel.__file__).resolve().parents[2]
        project = (root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"assets/panel/*.css"', project)
        self.assertIn('"assets/panel/*.js"', project)
        spec = (root / "packaging" / "windows" / "okul-zili.spec").read_text(encoding="utf-8")
        self.assertIn('(str(root / "src" / "okul_zili" / "assets"), "okul_zili/assets")', spec)
        from tools.build_deb import collect_package_sources

        collected = {relative for _, relative in collect_package_sources(root / "src" / "okul_zili")}
        self.assertLessEqual({"assets/panel/panel.css", "assets/panel/panel.js"}, collected)

    def test_handler_never_imports_tk_or_app(self) -> None:
        text = Path(remote_panel.__file__).read_text(encoding="utf-8")
        for forbidden in ("tkinter", "customtkinter", "messagebox", "from .app", "from . import app"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
