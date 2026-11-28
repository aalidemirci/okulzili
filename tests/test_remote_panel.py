"""Yerel panel sunucusu testleri (Faz 10.3 / 10.5).

Gerçek sunucu yalnız 127.0.0.1 üzerinde, işletim sisteminin verdiği boş kapıda
(0) açılır; her istemci çağrısı zaman aşımlıdır ve her sunucu ``addCleanup`` ile
durdurulur. Gerçek ses çalınmaz, eşgüdüm için uyku kullanılmaz.
"""

from __future__ import annotations

from dataclasses import replace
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
from urllib.parse import urlencode

from okul_zili import remote_access, remote_panel
from okul_zili.remote_access import (
    PanelThrottle,
    RemoteAccessRepository,
    SessionStore,
    generate_password,
)
from okul_zili.remote_panel import PanelServer, self_test
from okul_zili.services import DRILL_SOUNDS, CONFIRM_SOUNDS, ServiceResult, StatusSnapshot
from tests.test_services import ServiceTestCase


TIMEOUT = 5.0
HOST = "127.0.0.1"
PASSWORD = "dogru-parola-2026"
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

    def test_global_lockout_refuses_logins_and_raises_alarm(self) -> None:
        for index in range(11):
            self.throttle.attempt(f"10.0.0.{index}", lambda: False)
        reply = self.post("/giris", {"parola": PASSWORD})
        self.assertEqual("/giris?m=kilitli", reply.header("location"))
        self.assertIsNone(reply.header("set-cookie"))
        self.assertEqual([], self.repository.verified)
        self.assertTrue(self.server.throttle.take_global_alarm())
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
        self.assertEqual((303, "/giris"), (reply.status, reply.header("location")))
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
        self.assertEqual((303, "/giris"), (expired.status, expired.header("location")))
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
        self.assertIn("3. ders giriş — 10:12 (12 dk 5 sn sonra)", text)
        self.assertIn("Çalan ses yok.", text)
        self.assertIn("Ziller etkin", text)
        self.assertIn("Kalan erteleme hakkı: 3 kez, 25 dk.", text)
        self.assertIn("Sonraki zili 5 dk ertele", text)
        self.assertIn("Bugün zil çalma: AÇ", text)
        self.assertIn("Bugün zil çalma: KALDIR", text)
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
        self.assertIn("Bugün zil çalma: AÇIK", text)
        self.assertIn("Ziller duraklatılmış", text)
        self.assertIn("Öğrenci zili · panelden · başlangıç 09:59:58", text)
        self.assertIn("Yaklaşan zil yok.", text)
        self.assertIn("Ertelenecek yaklaşan zil yok.", text)
        self.assertIn("09:40:00 · uyarı · Zil kaçırıldı", text)

    def test_next_day_event_shows_date(self) -> None:
        view = remote_panel._view(snapshot(next_event_time="2026-12-01T08:30:00"))
        self.assertEqual("3. ders giriş — 01.12.2026 08:30 (22 sa 30 dk sonra)", view["sonraki"])
        self.assertEqual("şimdi", remote_panel._countdown(-5))
        self.assertEqual("59 sn sonra", remote_panel._countdown(59.9))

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
        self.assertIn(XSS, payload["gorunum"]["sonraki"])

    def test_status_json_shape(self) -> None:
        cookie, _ = self.open_session()
        reply = self.request("GET", "/durum.json", cookie=cookie)
        self.assertEqual(200, reply.status)
        payload = json.loads(reply.body)
        self.assertEqual("Deneme Anadolu Lisesi", payload["school_name"])
        self.assertEqual({"label": "3. ders giriş", "time": "2026-11-30T10:12:05"}, payload["next_event"])
        self.assertEqual(
            {"saat", "sonraki", "calan", "rozetler", "erteleme", "bildirimler"},
            set(payload["gorunum"]),
        )
        self.assertEqual([{"tur": "tamam", "metin": "Ziller etkin"}], payload["gorunum"]["rozetler"])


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
        self.assertIn("Bugün zil çalma: AÇIK", self.request("GET", "/", cookie=cookie).text)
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
                    "Panel bu sürümde yalnız bu bilgisayarda çalışır.", server.last_error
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
                    self.assertEqual("/giris", reply.header("location"))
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
        deadline = time.monotonic() + TIMEOUT
        answer = b""
        while not answer and time.monotonic() < deadline:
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
        allowed_tails = ('"', "<Host>", "{address[0]}:{address[1]}")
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
