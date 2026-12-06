"""Faz 11 bağlama: ayar penceresinin Tk'siz mantığı, güvenlik duvarı akışı, bayraklar, denetim izi.

Hiçbir test gerçek güvenlik duvarı komutu çalıştırmaz, yükseltme (UAC) istemez
ya da 127.0.0.1 dışında soket açmaz: güvenlik duvarı arka ucu sahtedir.
"""

from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

from okul_zili import firewall, remote_access
from okul_zili.audit_trail import AuditTrail, attach_audit_trail
from okul_zili.firewall import FirewallResult, RuleState, RuleStatus
from okul_zili.panel_control import (
    ALLOWLIST_HINT,
    FIREWALL_NOT_OPEN_MESSAGE,
    SCOPE_OPTIONS,
    PanelState,
    badge_text,
    check_allowlist,
    consent_summary,
    interface_choices,
    needs_consent,
    network_wanted,
    open_confirmation,
    panel_address,
    plan_access,
    risk_notice,
)
from okul_zili.remote_access import (
    RISK_TEXT_VERSION,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    LocalInterface,
    RemoteAccessRepository,
)
from tests.test_app_panel import PASSWORD, ControllerTestCase
from tests.test_services import ServiceTestCase, remote


LAN = "192.168.1.10"


def panel_state(**changes: object) -> PanelState:
    base = PanelState(
        "calisiyor", "iyi", True, enabled=True, has_password=True, port=8765,
        url="http://127.0.0.1:8765", detail="Yerel panel AÇIK.",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def network_state(**changes: object) -> PanelState:
    fields: dict[str, object] = dict(
        scope=SCOPE_NETWORK, effective_scope=SCOPE_NETWORK, bind_address=LAN,
        network_code="dinliyor", network_url=f"http://{LAN}:8765",
        consent_current=True, consent_at="2026-11-28T10:00:00+03:00",
    )
    fields.update(changes)
    return panel_state(**fields)


class DialogLogicTests(unittest.TestCase):
    def test_scope_options_are_the_three_scopes_with_plain_descriptions(self) -> None:
        self.assertEqual(
            [SCOPE_LOCAL, SCOPE_LIST, SCOPE_NETWORK], [code for code, _label, _text in SCOPE_OPTIONS]
        )
        for code, label, description in SCOPE_OPTIONS:
            self.assertEqual(remote_access.SCOPE_LABELS[code], label)
            self.assertGreater(len(description), 30)
        self.assertIn("192.168.1.0/24", ALLOWLIST_HINT)

    def test_risk_notice_is_the_single_source_text_with_nine_items(self) -> None:
        notice = risk_notice()
        self.assertEqual(RISK_TEXT_VERSION, notice.version)
        self.assertEqual(remote_access.RISK_ITEMS, notice.items)
        self.assertEqual(9, len(notice.items))
        self.assertEqual(remote_access.RISK_CONSENT_LABEL, notice.consent_label)
        self.assertEqual(remote_access.risk_text(), notice.text)
        self.assertTrue(any("Anonsta" in item for item in notice.items))

    def test_allowlist_errors_are_reported_per_line_in_turkish(self) -> None:
        check = check_allowlist("192.168.1.25\n8.8.8.8\n\n192.168.1.0/24, bozuk\n127.0.0.1")
        self.assertFalse(check.ok)
        self.assertEqual([2, 4, 5], [line for line, _text in check.errors])
        self.assertIn("Satır 2: ", check.message)
        self.assertIn("okul içi (özel) ağ adresi değil", check.message)
        self.assertIn("'bozuk' geçerli bir adres değil", check.message)
        self.assertIn("bu bilgisayarın kendi adresidir", check.message)
        self.assertEqual((), check.entries)

    def test_valid_allowlist_is_normalised_and_limited(self) -> None:
        check = check_allowlist("192.168.1.25\n192.168.1.0/24 ; 10.0.0.5\n192.168.1.25")
        self.assertTrue(check.ok, check.message)
        self.assertEqual(("192.168.1.25", "192.168.1.0/24", "10.0.0.5"), check.entries)
        self.assertEqual(AllowlistEmpty, check_allowlist("  \n ").entries)
        many = "\n".join(f"10.0.{index // 250}.{index % 250 + 1}" for index in range(65))
        too_many = check_allowlist(many)
        self.assertFalse(too_many.ok)
        self.assertEqual(0, too_many.errors[0][0])
        self.assertIn("en çok 64", too_many.message)
        self.assertFalse(check_allowlist(None).ok)

    def test_plan_blocks_network_scope_until_everything_is_ready(self) -> None:
        local = panel_state()
        no_password = plan_access(replace(local, has_password=False), SCOPE_NETWORK, "", LAN)
        self.assertIn("panel parolası belirleyin", "\n".join(no_password.errors))
        no_address = plan_access(local, SCOPE_NETWORK, "", "")
        self.assertIn("adresi seçin", "\n".join(no_address.errors))
        empty_list = plan_access(local, SCOPE_LIST, "", LAN)
        self.assertIn("en az bir adres", "\n".join(empty_list.errors))
        bad_list = plan_access(local, SCOPE_LIST, "192.168.1.25\n1.2.3.4", LAN)
        self.assertIn("Satır 2", "\n".join(bad_list.errors))
        self.assertFalse(plan_access(local, "her_yer", "", LAN).ok)
        ready = plan_access(local, SCOPE_LIST, "192.168.1.25", LAN)
        self.assertTrue(ready.ok)
        self.assertEqual((SCOPE_LIST, ("192.168.1.25",), LAN, True), (ready.scope, ready.allowlist, ready.bind_address, ready.needs_consent))
        # Liste "yerel ağ" kipinde isteğe bağlıdır (zorunlu değil).
        self.assertTrue(plan_access(local, SCOPE_NETWORK, "", LAN).ok)

    def test_whole_network_scope_never_pretends_to_apply_the_allowlist(self) -> None:
        from okul_zili.panel_control import ALLOWLIST_IGNORED_NOTICE, ALLOWLIST_TITLE
        from okul_zili.remote_access import decide_client

        local = panel_state()
        # Kutuda adres olsa da "yerel ağ" kapsamında liste KAYDEDİLMEZ ve uygulanmaz;
        # yönetici açıkça uyarılır (yanlış güven oluşmaz).
        plan = plan_access(local, SCOPE_NETWORK, "192.168.1.25", LAN)
        self.assertTrue(plan.ok)
        self.assertIsNone(plan.allowlist)
        self.assertEqual(ALLOWLIST_IGNORED_NOTICE, plan.notice)
        self.assertIn("izin listesi uygulanmaz", plan.notice)
        self.assertIn("“Yalnız listedeki adresler”i seçin", plan.notice)
        # Uyarının anlattığı davranış gerçek: listede olmayan cihaz da kabul edilir.
        self.assertTrue(decide_client(SCOPE_NETWORK, ("192.168.1.25",), "192.168.1.99").allowed)
        # Kutudaki bozuk metin bu kapsamda kaydı engellemez (zaten kullanılmıyor).
        self.assertTrue(plan_access(local, SCOPE_NETWORK, "bozuk satır", LAN).ok)
        # Kayıtlı liste varsa kutu boş olsa da uyarılır; hiç liste yoksa uyarı yok.
        saved = network_state(allowlist=("192.168.1.25",))
        self.assertEqual(ALLOWLIST_IGNORED_NOTICE, plan_access(saved, SCOPE_NETWORK, "", LAN).notice)
        self.assertEqual("", plan_access(local, SCOPE_NETWORK, "", LAN).notice)
        self.assertEqual("", plan_access(local, SCOPE_LIST, "192.168.1.25", LAN).notice)
        self.assertNotIn("isteğe bağlı ek sınır", ALLOWLIST_TITLE)
        self.assertIn("yalnız “Yalnız listedeki adresler” seçiliyken uygulanır", ALLOWLIST_TITLE)

    def test_allowlist_mistakes_get_the_right_reason(self) -> None:
        # Önek çok küçük: sorun adreste değil eğik çizgiden sonraki sayıda.
        wide = check_allowlist("192.168.1.0/8")
        self.assertFalse(wide.ok)
        self.assertIn("eğik çizgiden sonraki sayı çok küçük", wide.message)
        self.assertIn("en az 16", wide.message)
        self.assertNotIn("ağ adresi değil", wide.message)
        self.assertIn("en az 8", check_allowlist("10.1.2.0/7").message)
        self.assertIn("en az 12", check_allowlist("172.16.0.0/11").message)
        # Tek adres + alt ağ karışımı sessizce bütün alt ağa genişlemez.
        for text, count, subnet in (
            ("192.168.1.25/24", "256 adres", "192.168.1.0/24"),
            ("192.168.1.25/16", "65536 adres", "192.168.0.0/16"),
        ):
            with self.subTest(girdi=text):
                mixed = check_allowlist(text)
                self.assertFalse(mixed.ok)
                self.assertIn("hem tek adres hem alt ağ", mixed.message)
                self.assertIn("yalnız 192.168.1.25 yazın", mixed.message)
                self.assertIn(count, mixed.message)
                self.assertIn(subnet, mixed.message)
        # Doğru yazımlar kabul edilir; dosyadan okuma (katı olmayan kip) eskisi gibi normalleştirir.
        self.assertEqual(("192.168.1.25", "192.168.1.0/24", "10.0.0.0/8"), check_allowlist("192.168.1.25\n192.168.1.0/24\n10.0.0.0/8").entries)
        self.assertEqual(("192.168.1.0/24",), remote_access.normalize_allowlist(["192.168.1.7/24"]))
        with self.assertRaises(ValueError):
            remote_access.normalize_allowlist(["192.168.1.7/24"], strict=True)
        self.assertEqual(("192.168.1.7",), remote_access.normalize_allowlist(["192.168.1.7/32"], strict=True))

    def test_returning_to_this_computer_is_always_allowed(self) -> None:
        state = network_state(has_password=False)
        plan = plan_access(state, SCOPE_LOCAL, "bozuk satır", "")
        self.assertTrue(plan.ok)
        self.assertFalse(plan.needs_consent)
        self.assertIsNone(plan.allowlist)  # geçersiz liste kaydedilmez, eski liste kalır
        self.assertIsNone(plan.bind_address)

    def test_consent_is_asked_when_leaving_this_computer_or_when_the_text_changed(self) -> None:
        local = panel_state()
        self.assertTrue(needs_consent(local, SCOPE_NETWORK))
        self.assertTrue(needs_consent(local, SCOPE_LIST))
        self.assertFalse(needs_consent(local, SCOPE_LOCAL))
        # Daha önce onaylanmış olsa da yerelden çıkarken yeniden gösterilir.
        self.assertTrue(needs_consent(replace(local, consent_current=True), SCOPE_NETWORK))
        # Ağ kipleri arasında geçişte (onay güncelse) yeniden sorulmaz.
        self.assertFalse(needs_consent(network_state(), SCOPE_LIST))
        # Metin sürümü değişmiş: etkin kapsam yerele düşmüştür, yeniden onay gerekir.
        stale = network_state(consent_current=False, effective_scope=SCOPE_LOCAL)
        self.assertTrue(needs_consent(stale, SCOPE_NETWORK))
        # Yeniden onayın NEREDEN verileceği adıyla söylenir.
        self.assertIn("metni değişti", consent_summary(stale))
        self.assertIn("“Erişim ayarını kaydet”e basın", consent_summary(stale))
        self.assertIn("28.11.2026 10:00", consent_summary(network_state()))
        self.assertIn("henüz onaylanmadı", consent_summary(local))

    def test_interface_choices_preselect_only_when_unambiguous(self) -> None:
        one = (LocalInterface(LAN, 24),)
        two = one + (LocalInterface("10.0.0.7", None),)
        choices, selected = interface_choices(one)
        self.assertEqual(((f"{LAN}  (ağ 192.168.1.0/24)", LAN),), choices)
        self.assertEqual(LAN, selected)
        choices, selected = interface_choices(two)
        self.assertEqual("", selected)
        self.assertEqual([LAN, "10.0.0.7"], [address for _label, address in choices])
        self.assertEqual("10.0.0.7", interface_choices(two, "10.0.0.7")[1])
        # Kayıtlı adres bilgisayarda yoksa seçim sessizce başka adrese kaymaz.
        choices, selected = interface_choices(one, "192.168.5.5")
        self.assertEqual("192.168.5.5", selected)
        self.assertIn("şu anda bu bilgisayarda yok", choices[0][0])
        self.assertEqual(((), ""), interface_choices(()))

    def test_badge_and_address_follow_the_scope(self) -> None:
        self.assertIsNone(badge_text(panel_state(running=False)))
        self.assertEqual("●  Yerel panel AÇIK · kapı 8765", badge_text(panel_state()))
        self.assertEqual(f"●  Ağ paneli AÇIK · {LAN}:8765", badge_text(network_state()))
        # Ağ isteniyor ama dinleyici açılamadı: rozet "ağ açık" demez.
        failed = network_state(network_code="adres_yok", network_url=None)
        self.assertEqual("●  Yerel panel AÇIK · kapı 8765", badge_text(failed))
        self.assertEqual(f"http://{LAN}:8765", panel_address(network_state()))
        self.assertEqual("http://127.0.0.1:8765", panel_address(panel_state()))
        self.assertTrue(network_wanted(failed))
        self.assertFalse(network_wanted(replace(network_state(), enabled=False)))
        self.assertFalse(network_wanted(panel_state()))

    def test_open_confirmation_says_when_the_panel_starts_on_the_network(self) -> None:
        self.assertIn("yalnız bu bilgisayarın tarayıcısından", open_confirmation(panel_state()))
        text = open_confirmation(network_state())
        self.assertIn("OKUL AĞINA AÇIK", text)
        self.assertIn("şifresizdir", text)
        self.assertNotIn("başka cihazlar erişemez", text)


AllowlistEmpty: tuple[str, ...] = ()


class FakeFirewall:
    """``firewall`` modülünün denetleyicinin kullandığı yüzü; hiçbir komut çalıştırmaz."""

    def __init__(self, *, supported: bool = True, elevated: bool = False) -> None:
        self.supported = supported
        self.elevated = elevated
        self.status = RuleStatus(RuleState.ABSENT, firewall.MESSAGE_RULE_MISSING)
        self.calls: list[tuple] = []
        self.elevation_result = FirewallResult(True, firewall.MESSAGE_ELEVATION_STARTED)
        self.query_error: Exception | None = None

    def is_supported(self) -> bool:
        return self.supported

    def needs_elevation(self) -> bool:
        return self.supported and not self.elevated

    def query_rule(self) -> RuleStatus:
        self.calls.append(("query",))
        if self.query_error is not None:
            raise self.query_error
        return self.status

    def elevated_install_command(self, port: int) -> firewall.ElevatedCommand:
        return firewall.ElevatedCommand("OkulZili.exe", (firewall.INSTALL_FLAG, str(port)))

    def elevated_remove_command(self) -> firewall.ElevatedCommand:
        return firewall.ElevatedCommand("OkulZili.exe", (firewall.REMOVE_FLAG,))

    def run_elevated(self, command: firewall.ElevatedCommand) -> FirewallResult:
        self.calls.append(("run_elevated", command.arguments))
        return self.elevation_result

    def install_rule(self, port: int) -> FirewallResult:
        self.calls.append(("install_rule", port))
        return FirewallResult(True, "yazıldı")

    def remove_rule(self) -> FirewallResult:
        self.calls.append(("remove_rule",))
        return FirewallResult(True, firewall.MESSAGE_REMOVED)

    def linux_instructions(self, port: int, subnet: str) -> str:
        return firewall.linux_instructions(port, subnet)

    def count(self, name: str) -> int:
        return sum(1 for call in self.calls if call[0] == name)


def present(port: int = 8765) -> RuleStatus:
    return RuleStatus(RuleState.PRESENT, f"Güvenlik duvarı kuralı var (kapı {port}).", port, True, False, 1)


class ControllerFirewallTests(ControllerTestCase):
    def network_controller(self, backend: FakeFirewall, *, enabled: bool = True):
        repository = RemoteAccessRepository.for_data_dir(self.data_dir)
        repository.set_password(PASSWORD)
        repository.configure_network(SCOPE_NETWORK, bind_address=LAN, consent_version=RISK_TEXT_VERSION)
        repository.set_enabled(enabled)
        controller = self.controller(firewall_backend=backend)
        controller.start_if_enabled()
        return controller

    def test_default_install_never_queries_the_firewall(self) -> None:
        backend = FakeFirewall()
        controller = self.controller(firewall_backend=backend)
        self.assertFalse(controller.firewall_relevant())
        # Sistem kontrolü bu kurulumda görünümü hiç istemez (firewall_relevant False);
        # istenirse de satır "gerekmez"dir.
        self.assertEqual(0, backend.count("query"))
        self.assertEqual("gerekmez", controller.firewall_view().code)
        refused = controller.firewall_install()
        self.assertFalse(refused.ok)
        self.assertEqual(FIREWALL_NOT_OPEN_MESSAGE, refused.message)
        self.assertEqual(0, backend.count("run_elevated") + backend.count("install_rule"))

    def test_status_is_cached_and_refresh_forces_a_new_query(self) -> None:
        backend = FakeFirewall()
        controller = self.network_controller(backend)
        self.assertTrue(controller.firewall_relevant())
        for _ in range(5):
            self.assertEqual("kural_yok", controller.firewall_view().code)
        self.assertEqual(1, backend.count("query"))
        backend.status = present()
        self.assertEqual("kural_yok", controller.firewall_view().code)
        self.assertEqual("uygun", controller.firewall_view(refresh=True).code)
        self.assertEqual(2, backend.count("query"))

    def test_install_starts_an_elevated_child_and_logs_request_and_outcome(self) -> None:
        backend = FakeFirewall()
        controller = self.network_controller(backend)
        result = controller.firewall_install()
        self.assertTrue(result.ok)
        self.assertEqual([("run_elevated", (firewall.INSTALL_FLAG, "8765"))], [c for c in backend.calls if c[0] != "query"])
        self.assertEqual(0, backend.count("install_rule"))
        records = self.records("panel_guvenlik_duvari")
        self.assertEqual([("kur", 8765, "istendi")], [(r["eylem"], r["kapi"], r["durum"]) for r in records])
        # Kural henüz yok: sonuç kaydı düşmez; yazılınca bir kez düşer.
        controller.firewall_view(refresh=True)
        self.assertEqual(1, len(self.records("panel_guvenlik_duvari")))
        backend.status = present()
        self.assertEqual("uygun", controller.firewall_view(refresh=True).code)
        controller.firewall_view(refresh=True)
        self.assertEqual(["istendi", "var"], [r["durum"] for r in self.records("panel_guvenlik_duvari")])

    def test_declined_elevation_is_reported_and_logged_as_a_warning(self) -> None:
        backend = FakeFirewall()
        backend.elevation_result = FirewallResult(False, firewall.MESSAGE_ELEVATION_DECLINED, True)
        controller = self.network_controller(backend)
        result = controller.firewall_install()
        self.assertFalse(result.ok)
        self.assertEqual(firewall.MESSAGE_ELEVATION_DECLINED, result.message)
        record = self.records("panel_guvenlik_duvari")[-1]
        self.assertEqual(("yapilamadi", "uyarı"), (record["durum"], record["seviye"]))

    def test_already_elevated_process_writes_the_rule_directly(self) -> None:
        backend = FakeFirewall(elevated=True)
        controller = self.network_controller(backend)
        self.assertTrue(controller.firewall_install().ok)
        self.assertEqual(1, backend.count("install_rule"))
        self.assertEqual(0, backend.count("run_elevated"))

    def test_port_change_makes_the_rule_a_mismatch_and_update_uses_the_new_port(self) -> None:
        backend = FakeFirewall()
        backend.status = present(8765)
        controller = self.network_controller(backend)
        self.assertEqual("uygun", controller.firewall_view().code)
        controller.set_port(9100)
        view = controller.firewall_view(refresh=True)
        self.assertEqual(("kural_farkli", "uyarı", True), (view.code, view.level, view.can_install))
        self.assertIn("kural: 8765, panel: 9100", view.text)
        controller.firewall_install()
        self.assertIn(("run_elevated", (firewall.INSTALL_FLAG, "9100")), backend.calls)

    def test_remove_skips_elevation_when_the_rule_is_already_absent(self) -> None:
        backend = FakeFirewall()
        controller = self.network_controller(backend)
        # Kaldırma yolu arayüzden çağrılır ve alt süreç açmaz: taze önbelleğe bakar.
        controller.firewall_view(refresh=True)
        # FakeFirewall sorguyu ("query",) adıyla kaydeder; sayaç gerçekten dolu olmalı
        # ki "alt süreç açılmadı" denetimi bir şey ölçsün.
        queries = backend.count("query")
        self.assertGreater(queries, 0)
        result = controller.firewall_remove()
        self.assertTrue(result.ok)
        self.assertEqual(firewall.MESSAGE_ALREADY_ABSENT, result.message)
        self.assertEqual(0, backend.count("run_elevated"))
        self.assertEqual(queries, backend.count("query"))
        backend.status = present()
        controller.firewall_view(refresh=True)
        self.assertTrue(controller.firewall_remove().ok)
        self.assertIn(("run_elevated", (firewall.REMOVE_FLAG,)), backend.calls)
        backend.status = RuleStatus(RuleState.ABSENT, firewall.MESSAGE_RULE_MISSING)
        controller.firewall_view(refresh=True)
        self.assertEqual(
            [("kaldir", "istendi"), ("kaldir", "yok")],
            [(r["eylem"], r["durum"]) for r in self.records("panel_guvenlik_duvari")],
        )

    def outcomes(self) -> list[tuple[str, int, str]]:
        return [(r["eylem"], r["kapi"], r["durum"]) for r in self.records("panel_guvenlik_duvari")]

    def test_install_outcome_waits_for_the_rule_of_the_new_port(self) -> None:
        backend = FakeFirewall()
        backend.status = present(8765)
        controller = self.network_controller(backend)
        self.assertEqual("uygun", controller.firewall_view().code)
        controller.set_port(8766)
        self.assertEqual("kural_farkli", controller.firewall_view(refresh=True).code)
        self.assertTrue(controller.firewall_install().ok)
        # Alt süreç henüz bitmedi: eski 8765 kuralı "kural yazıldı · kapı 8766" sayılmaz.
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8766, "istendi")], self.outcomes())
        self.assertIsNotNone(controller._fw_pending)
        backend.status = present(8766)
        self.assertEqual("uygun", controller.firewall_view(refresh=True).code)
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8766, "istendi"), ("kur", 8766, "var")], self.outcomes())
        self.assertIsNone(controller._fw_pending)

    def test_install_outcome_ignores_a_defective_rule_on_the_same_port(self) -> None:
        defects = {
            "ortak_profil": RuleStatus(RuleState.PRESENT, "kural var", 8765, local_subnet_only=True, public_profile=True, rule_count=1),
            "devre_disi": RuleStatus(RuleState.PRESENT, "kural var", 8765, True, False, 1, usable=False),
            "alt_ag_yok": RuleStatus(RuleState.PRESENT, "kural var", 8765, False, False, 1),
            "cift_kural": RuleStatus(RuleState.PRESENT, "kural var", 8765, True, False, 2),
        }
        for name, defective in defects.items():
            with self.subTest(kural=name):
                self.setUp()
                try:
                    backend = FakeFirewall()
                    backend.status = defective
                    controller = self.network_controller(backend)
                    self.assertNotEqual("uygun", controller.firewall_view().code)
                    self.assertTrue(controller.firewall_install().ok)
                    controller.firewall_view(refresh=True)
                    self.assertEqual([("kur", 8765, "istendi")], self.outcomes())
                    self.assertIsNotNone(controller._fw_pending)
                    backend.status = present(8765)
                    controller.firewall_view(refresh=True)
                    self.assertEqual([("kur", 8765, "istendi"), ("kur", 8765, "var")], self.outcomes())
                finally:
                    self.tearDown()

    def test_rewriting_a_suitable_rule_logs_nothing_until_the_rule_changes(self) -> None:
        backend = FakeFirewall()
        backend.status = present(8765)
        controller = self.network_controller(backend)
        self.assertEqual("uygun", controller.firewall_view().code)
        self.assertTrue(controller.firewall_install().ok)
        # İstekten önce de uygun olan kural, alt süreç bitmeden "yazıldı" sayılmaz.
        controller.firewall_view(refresh=True)
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8765, "istendi")], self.outcomes())
        self.assertIsNotNone(controller._fw_pending)
        backend.status = replace(present(8765), detail="Güvenlik duvarı kuralı yeniden yazıldı (kapı 8765).")
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8765, "istendi"), ("kur", 8765, "var")], self.outcomes())

    def test_a_query_started_before_the_request_does_not_decide_the_outcome(self) -> None:
        backend = FakeFirewall()
        controller = self.network_controller(backend)
        self.assertEqual("kural_yok", controller.firewall_view(refresh=True).code)
        original = backend.query_rule
        state = {"done": False}

        def racing_query() -> RuleStatus:
            # Sorgu sürerken yönetici "Kuralı kur"a basar; sorgu istekten ÖNCE başladı.
            status = original()
            if not state["done"]:
                state["done"] = True
                self.assertTrue(controller.firewall_install().ok)
                return present(8765)
            return status

        backend.query_rule = racing_query  # type: ignore[method-assign]
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8765, "istendi")], self.outcomes())
        self.assertIsNotNone(controller._fw_pending)
        backend.status = present(8765)
        controller.firewall_view(refresh=True)
        self.assertEqual([("kur", 8765, "istendi"), ("kur", 8765, "var")], self.outcomes())

    def test_an_unanswered_request_expires_silently(self) -> None:
        from okul_zili import panel_control

        backend = FakeFirewall()
        controller = self.network_controller(backend)
        self.assertTrue(controller.firewall_install().ok)
        pending = controller._fw_pending
        self.assertIsNotNone(pending)
        controller._fw_pending = pending._replace(
            started=pending.started - panel_control.FIREWALL_PENDING_SECONDS - 1
        )
        backend.status = present(8765)
        controller.firewall_view(refresh=True)
        # Süresi dolan istek sessizce bırakılır: haftalar sonra elle eklenen kural
        # "kural yazıldı" diye bu isteğe yazılmaz.
        self.assertEqual([("kur", 8765, "istendi")], self.outcomes())
        self.assertIsNone(controller._fw_pending)

    def test_closing_the_panel_turns_an_existing_rule_into_a_removal_suggestion(self) -> None:
        backend = FakeFirewall()
        backend.status = present()
        controller = self.network_controller(backend)
        self.assertEqual("uygun", controller.firewall_view().code)
        controller.set_enabled(False)
        view = controller.firewall_view()
        self.assertEqual(("kural_gereksiz", "uyarı", False, True), (view.code, view.level, view.can_install, view.can_remove))
        self.assertTrue(controller.firewall_relevant())  # onay kaydı durduğu için izlenir
        self.assertFalse(controller.firewall_install().ok)

    def test_query_failure_is_unknown_never_present(self) -> None:
        backend = FakeFirewall()
        backend.query_error = OSError("netsh yok")
        controller = self.network_controller(backend)
        view = controller.firewall_view()
        self.assertEqual(("bilinmiyor", "uyarı"), (view.code, view.level))

    def test_linux_gets_instructions_and_no_command_is_ever_started(self) -> None:
        backend = FakeFirewall(supported=False)
        controller = self.network_controller(backend)
        with mock.patch.object(type(controller), "local_interfaces", staticmethod(lambda: (LocalInterface(LAN, 24),))):
            view = controller.firewall_view(refresh=True)
        self.assertEqual(("elle", "iyi", False), (view.code, view.level, view.supported))
        self.assertIn("sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp", view.instructions)
        self.assertEqual(firewall.MESSAGE_UNSUPPORTED, controller.firewall_install().message)
        self.assertEqual(firewall.MESSAGE_UNSUPPORTED, controller.firewall_remove().message)
        self.assertEqual([], backend.calls)
        self.assertEqual([], self.records("panel_guvenlik_duvari"))


class FirewallCliTests(unittest.TestCase):
    """--guvenlik-duvari-kur <kapı> / --guvenlik-duvari-kaldir: pencere açmadan, anlamlı çıkış kodu."""

    def run_cli(self, *arguments: str):
        from okul_zili import app

        with mock.patch.object(app.firewall, "cli_install", return_value=0) as install, mock.patch.object(
            app.firewall, "cli_remove", return_value=0
        ) as remove:
            code = app.firewall_cli(["OkulZili.exe", *arguments])
        return code, install, remove

    def test_no_flag_means_normal_startup(self) -> None:
        code, install, remove = self.run_cli("--arayuz-kontrol")
        self.assertIsNone(code)
        install.assert_not_called()
        remove.assert_not_called()

    def test_install_flag_passes_exactly_the_next_argument(self) -> None:
        code, install, remove = self.run_cli(firewall.INSTALL_FLAG, "8765", "fazladan")
        self.assertEqual(0, code)
        install.assert_called_once_with(["8765"])
        remove.assert_not_called()
        _code, install, _remove = self.run_cli(firewall.INSTALL_FLAG)
        install.assert_called_once_with([])

    def test_remove_flag_and_first_flag_wins(self) -> None:
        code, install, remove = self.run_cli(firewall.REMOVE_FLAG)
        self.assertEqual(0, code)
        remove.assert_called_once_with()
        install.assert_not_called()
        _code, install, remove = self.run_cli(firewall.REMOVE_FLAG, firewall.INSTALL_FLAG, "8765")
        remove.assert_called_once_with()
        install.assert_not_called()

    def test_exit_codes_come_from_the_firewall_module_without_running_anything(self) -> None:
        from okul_zili import app

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("Testte gerçek güvenlik duvarı komutu çalıştırılamaz.")

        with mock.patch.object(firewall, "is_supported", return_value=True), mock.patch.object(
            firewall, "is_elevated", return_value=False
        ), mock.patch.object(firewall.subprocess, "run", side_effect=refuse), mock.patch.object(
            firewall, "_shell_execute_runas", side_effect=refuse
        ):
            # Geçersiz kapı: hiçbir komut çalışmadan 16.
            for bad in ("80", "abc", "8765; calc", "99999", ""):
                with self.subTest(kapi=bad):
                    self.assertEqual(firewall.EXIT_INVALID_PORT, app.firewall_cli(["x", firewall.INSTALL_FLAG, bad]))
            self.assertEqual(firewall.EXIT_INVALID_PORT, app.firewall_cli(["x", firewall.INSTALL_FLAG]))
            # Yükseltilmemiş süreç kuralı yazamaz: 15 (netsh çalıştırılmaz).
            self.assertEqual(firewall.EXIT_FAILED, app.firewall_cli(["x", firewall.INSTALL_FLAG, "8765"]))
        with mock.patch.object(firewall, "is_supported", return_value=False):
            self.assertEqual(firewall.EXIT_UNSUPPORTED, app.firewall_cli(["x", firewall.INSTALL_FLAG, "8765"]))
            self.assertEqual(firewall.EXIT_UNSUPPORTED, app.firewall_cli(["x", firewall.REMOVE_FLAG]))

    def test_main_returns_before_building_any_window(self) -> None:
        from okul_zili import app

        with mock.patch.object(sys, "argv", ["OkulZili.exe", firewall.INSTALL_FLAG, "8765"]), mock.patch.object(
            app.firewall, "cli_install", return_value=firewall.EXIT_FAILED
        ) as install, mock.patch.object(app.tk, "Tk", side_effect=AssertionError("pencere açılmamalı")), mock.patch.object(
            app, "apply_process_identity", side_effect=AssertionError("arayüz hazırlığı yapılmamalı")
        ):
            self.assertEqual(firewall.EXIT_FAILED, app.main())
        install.assert_called_once_with(["8765"])


class SelfTestNetworkTests(unittest.TestCase):
    """--panel-kontrol ağ kipindeki kabul kararını da sınar (geri döngüde, enjekte karşı adresle)."""

    def test_self_test_passes_and_reports_the_network_part(self) -> None:
        from okul_zili import remote_panel

        ok, detail = remote_panel.self_test()
        self.assertTrue(ok, detail)
        self.assertIn("127.0.0.1:", detail)
        self.assertIn("ağ kipi kabul kararı", detail)

    def test_self_test_fails_when_an_outside_address_would_be_accepted(self) -> None:
        from okul_zili import remote_panel

        def permissive(scope, allowlist, peer, *, own_address=""):
            decision = remote_access.decide_client(scope, allowlist, peer, own_address=own_address)
            if decision.reason == "ag_disi":
                return remote_access.ClientDecision(True, "yerel_ag")
            return decision

        with mock.patch.object(remote_panel, "decide_client", permissive):
            ok, detail = remote_panel.self_test()
        self.assertFalse(ok)
        self.assertIn("okul ağı dışındaki adres reddedilmedi", detail)

    def test_self_test_fails_when_the_allowlist_is_not_enforced(self) -> None:
        from okul_zili import remote_panel

        def permissive(scope, allowlist, peer, *, own_address=""):
            decision = remote_access.decide_client(scope, allowlist, peer, own_address=own_address)
            if decision.reason == "liste_disi":
                return remote_access.ClientDecision(True, "liste")
            return decision

        with mock.patch.object(remote_panel, "decide_client", permissive):
            ok, detail = remote_panel.self_test()
        self.assertFalse(ok)
        self.assertIn("liste dışındaki adres reddedilmedi", detail)

    def test_self_test_never_binds_outside_loopback(self) -> None:
        from okul_zili import remote_panel

        bound: list[str] = []
        original = remote_panel._PanelHTTPServer.server_bind

        def recording(server) -> None:
            bound.append(str(server.server_address[0]))
            original(server)

        with mock.patch.object(remote_panel._PanelHTTPServer, "server_bind", recording):
            ok, detail = remote_panel.self_test()
        self.assertTrue(ok, detail)
        self.assertGreaterEqual(len(bound), 2)  # yerel + ağ dinleyicisi
        self.assertEqual({"127.0.0.1"}, set(bound))


class AlarmMessageTests(unittest.TestCase):
    """K6: uyarı metinleri kimin kilitlendiğini doğru söyler."""

    def test_messages_match_what_the_throttle_really_locks(self) -> None:
        from okul_zili import panel_control
        from okul_zili.remote_access import NETWORK_SHARE_PER_CLIENT, PanelThrottle

        messages = panel_control.ALARM_MESSAGES
        self.assertEqual(
            {
                panel_control.ALARM_GLOBAL,
                panel_control.ALARM_CLIENT,
                panel_control.ALARM_SUSTAINED,
                panel_control.ALARM_SUSTAINED_CLIENT,
            },
            set(messages),
        )
        for text in messages.values():
            self.assertNotIn("Yerel panele", text)
            self.assertNotIn("panel girişleri 5 dakika kilitlendi", text)
            self.assertNotIn("panel girişlerini 5 dakika kilitler", text)
            self.assertIn("Zil motoru etkilenmedi", text)
            self.assertIn("Giriş kilidini sıfırla", text)
        for kind in (panel_control.ALARM_GLOBAL, panel_control.ALARM_SUSTAINED):
            self.assertIn("daha önce doğru parolayla girmemiş", messages[kind])
            self.assertIn("bu bilgisayar ve daha önce giriş yapmış cihazlar etkilenmez", messages[kind])
        for kind in (panel_control.ALARM_CLIENT, panel_control.ALARM_SUSTAINED_CLIENT):
            self.assertIn("tek bir cihazdan", messages[kind])
            self.assertIn("etkilenmez", messages[kind])
        # Metnin anlattığı davranış gerçekten böyle: ağ kilidi kuruluyken bu
        # bilgisayar ve tanınan adres girebilir, tanınmayan adres giremez.
        now = [0.0]
        throttle = PanelThrottle(clock=lambda: now[0], verify_wait_seconds=0.1)
        self.assertTrue(throttle.attempt("192.168.1.20", lambda: True).ok)  # tanınan
        for index in range(4):
            for _ in range(NETWORK_SHARE_PER_CLIENT):
                throttle.attempt(f"10.40.0.{index + 1}", lambda: False)
                now[0] += 30.0
        self.assertEqual("kilitli", throttle.attempt("10.40.0.200", lambda: True).code)
        self.assertTrue(throttle.attempt("127.0.0.1", lambda: True).ok)
        self.assertTrue(throttle.attempt("192.168.1.20", lambda: True).ok)

    def test_controller_reports_which_sustained_alarm_fired(self) -> None:
        from okul_zili import panel_control

        class Throttle:
            def __init__(self, kind: object) -> None:
                self.kind = kind

            def take_sustained_alarm_kind(self) -> object:
                taken, self.kind = self.kind, None
                return taken

            def take_global_alarm(self) -> bool:
                return False

            def take_client_alarm(self) -> bool:
                return False

        class Server:
            def __init__(self, kind: object) -> None:
                self.throttle = Throttle(kind)

        from okul_zili.panel_control import PanelController

        controller = PanelController.__new__(PanelController)
        controller._lock = threading.RLock()
        for kind, expected in (
            ("ag", panel_control.ALARM_SUSTAINED),
            ("adres", panel_control.ALARM_SUSTAINED_CLIENT),
            (None, None),
        ):
            controller._server = Server(kind)
            self.assertEqual(expected, controller.take_alarm_kind())


class FirewallGateLogicTests(unittest.TestCase):
    """K7: ağ dinleyicisi hangi kural durumlarında açılmaz (saf işlev)."""

    def test_block_reason_table(self) -> None:
        from okul_zili import panel_control
        from okul_zili.panel_control import firewall_block_reason

        exact = dict(port=8765, local_subnet_only=True, public_profile=False, rule_count=1)

        def rule(**fields: object) -> RuleStatus:
            return RuleStatus(RuleState.PRESENT, "var", **{**exact, **fields})  # type: ignore[arg-type]

        missing, mismatch = panel_control.FIREWALL_GATE_MISSING, panel_control.FIREWALL_GATE_MISMATCH
        cases = (
            (None, False, panel_control.FIREWALL_GATE_CHECKING),  # henüz sorgulanmadı
            (None, True, None),  # sorgu hata verdi: kanıt yok, engel yok
            (RuleStatus(RuleState.ABSENT, "yok"), True, missing),
            (RuleStatus(RuleState.UNKNOWN, "bilinmiyor"), True, None),
            (rule(), True, None),
            (rule(port=9000), True, mismatch),
            (rule(usable=False), True, mismatch),
            (rule(usable=None), True, None),  # sözcükler tanınamadı: engellenmez, uyarılır
            (rule(public_profile=True), True, mismatch),
            (rule(local_subnet_only=False), True, mismatch),
            (rule(rule_count=2), True, mismatch),
            (rule(port=None), True, None),
        )
        for status, checked, expected in cases:
            with self.subTest(durum=str(status), sorgulandi=checked):
                self.assertEqual(expected, firewall_block_reason(status, 8765, checked=checked))
        for text in (missing, mismatch):
            self.assertIn("Yönetim merkezi › Yerel panel", text)
            self.assertIn("kendiliğinden açılır", text)
        self.assertIn("İptal", panel_control.FIREWALL_WINDOWS_ALERT_NOTE)


class AuditExportRowTests(unittest.TestCase):
    """Dışa aktarım: iç kodlar Türkçe karşılıklarıyla yazılır."""

    def row(self, **fields: str) -> dict[str, str]:
        from okul_zili.app import audit_export_row

        return audit_export_row(fields)

    def test_codes_become_readable_turkish(self) -> None:
        from okul_zili.sound_catalog import SOUND_BY_ID

        action = self.row(
            zaman="28.11.2026 10:15:07", olay="eylem", aktor="panel", rol="nobetci",
            kaynak="192.168.1.x", eylem="zil_cal", ses="ogretmen", sonuc="kapi_saat_disi",
        )
        self.assertEqual(
            ("Eylem kaydı", "nöbetçi", "192.168.1.x", "Zil çal", SOUND_BY_ID["ogretmen"].label, "reddedildi: okul saati dışı"),
            (action["olay"], action["rol"], action["kaynak"], action["eylem"], action["ses"], action["sonuc"]),
        )
        self.assertEqual("28.11.2026 10:15:07", action["zaman"])
        refusal = self.row(olay="panel_baglanti_reddi", kaynak="192.168.1.x", ayrinti="liste_disi")
        self.assertEqual(("Panel bağlantısı reddedildi", "izin listesinde yok"), (refusal["olay"], refusal["ayrinti"]))
        login = self.row(olay="panel_giris", sonuc="hatali")
        self.assertEqual(("Panel girişi", "parola hatalı"), (login["olay"], login["sonuc"]))
        setting = self.row(
            olay="panel_ayari",
            ayrinti="etkin=evet,kapi=8765,kapsam=liste,etkin_kapsam=bu_bilgisayar,liste_sayisi=2,adres=192.168.1.x",
        )
        self.assertEqual(
            "panel: açık; kapı: 8765; kapsam: yalnız listedeki adresler; uygulanan kapsam: yalnız bu bilgisayar; "
            "izin listesi satırı: 2; ağ adresi: 192.168.1.x",
            setting["ayrinti"],
        )
        consent = self.row(olay="panel_risk_onayi", ayrinti="kapsam=yerel_ag,surum=1")
        self.assertEqual("Ağ erişimi risk bilgilendirmesi onaylandı", consent["olay"])
        self.assertEqual("kapsam: yerel ağdaki tüm cihazlar; metin sürümü: 1", consent["ayrinti"])
        repeat = self.row(olay="eylem", eylem="bugun_sustur", sonuc="reddedildi", ayrinti="tekrar=47")
        self.assertIn("47", repeat["ayrinti"])
        self.assertIn("yinelendi", repeat["ayrinti"])
        local = self.row(olay="eylem", kaynak="yerel", eylem="ertele", sonuc="tamam")
        self.assertEqual("zil bilgisayarının penceresi", local["kaynak"])
        from okul_zili.app import audit_export_row

        self.assertEqual({}, audit_export_row(None))

    def test_every_detail_key_has_a_turkish_label(self) -> None:
        from okul_zili import audit_trail
        from okul_zili.app import AUDIT_DETAIL_KEY_LABELS

        self.assertEqual(
            set(audit_trail.DETAIL_KEYS) | {audit_trail.REPEAT_DETAIL_KEY}, set(AUDIT_DETAIL_KEY_LABELS)
        )

    def test_exported_file_has_no_raw_codes(self) -> None:
        from okul_zili.app import audit_export_row

        with tempfile.TemporaryDirectory() as directory:
            trail = AuditTrail(directory)
            trail.record("panel_giris", kaynak="192.168.1.37", sonuc="tamam")
            trail.record("eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.37", eylem="zil_cal", ses="ogrenci", sonuc="kapi_saat_disi")
            trail.record("panel_baglanti_reddi", kaynak="192.168.1.99", ayrinti="liste_disi")
            trail.record("panel_ayari", ayrinti="etkin=evet,kapi=8765")
            target = Path(directory) / "denetim.csv"
            self.assertEqual(4, trail.export(target, translate=audit_export_row))
            text = target.read_text(encoding="utf-8-sig")
        for code in ("zil_cal", "kapi_saat_disi", "liste_disi", "panel_giris", "nobetci", "etkin=evet", "192.168.1.37", "192.168.1.99"):
            self.assertNotIn(code, text)
        for shown in ("Zil çal", "reddedildi: okul saati dışı", "izin listesinde yok", "192.168.1.x", "panel: açık; kapı: 8765"):
            self.assertIn(shown, text)


class RemoteActionLineTests(unittest.TestCase):
    def line(self, entry: object) -> str:
        from okul_zili.app import format_remote_action

        return format_remote_action(entry)

    def test_line_tells_when_who_from_where_what_and_result(self) -> None:
        from okul_zili.sound_catalog import SOUND_BY_ID

        entry = {
            "zaman": "2026-11-28T10:15:07+03:00", "olay": "eylem", "aktor": "panel", "rol": "nobetci",
            "kaynak": "192.168.1.25", "eylem": "zil_cal", "ses": "ogretmen", "sonuc": "tamam",
        }
        self.assertEqual(
            # Sonuç ve eylem başta: dar pencerede satırın sonu sığmasa da görünür.
            f"Son uzak eylem: Zil çal — {SOUND_BY_ID['ogretmen'].label} — tamam · "
            "panel (nöbetçi, 192.168.1.25) · 28.11.2026 10:15",
            self.line(entry),
        )
        gated = self.line({**entry, "kaynak": "127.0.0.1", "sonuc": "kapi_saat_disi", "ses": ""})
        self.assertIn("bu bilgisayarın tarayıcısı", gated)
        self.assertTrue(gated.startswith("Son uzak eylem: Zil çal — reddedildi: okul saati dışı · "), gated)

    def test_missing_or_odd_entries_never_raise(self) -> None:
        self.assertEqual("Son uzak eylem: panelden henüz işlem yapılmadı.", self.line(None))
        self.assertEqual("Son uzak eylem: panelden henüz işlem yapılmadı.", self.line({}))
        odd = self.line({"zaman": "bozuk", "eylem": "yeni_eylem"})
        self.assertIn("bozuk", odd)
        self.assertIn("yeni eylem", odd)


class Phase11LogLineTests(unittest.TestCase):
    STAMP = "2026-11-28T10:00:00+03:00"

    def line(self, **fields: object) -> str:
        from okul_zili.app import format_log_line

        return format_log_line({"zaman": self.STAMP, "seviye": "bilgi", **fields})

    def test_network_setting_consent_and_session_records_are_readable(self) -> None:
        line = self.line(
            olay="panel_ayari", etkin=True, kapi=8765, kapsam="liste", etkin_kapsam="liste",
            liste_sayisi=2, adres="192.168.1.10",
        )
        self.assertTrue(
            line.endswith("açık — kapı 8765 — kapsam: yalnız listedeki adresler — ağ adresi 192.168.1.10 — izin listesi 2 satır"),
            line,
        )
        fallback = self.line(olay="panel_ayari", etkin=True, kapi=8765, kapsam="yerel_ag", etkin_kapsam="bu_bilgisayar")
        self.assertIn("kapsam: yerel ağdaki tüm cihazlar — uygulanan: yalnız bu bilgisayar", fallback)
        consent = self.line(olay="panel_risk_onayi", surum=1, kapsam="liste", onay_zamani=self.STAMP)
        self.assertIn("Ağ erişimi risk bilgilendirmesi onaylandı: metin sürümü 1", consent)
        self.assertIn("kapsam: yalnız listedeki adresler", consent)
        closed = self.line(olay="panel_ayari", etkin=True, kapi=8765, kapatilan_oturum=0)
        self.assertTrue(closed.endswith("0 oturum kapatıldı"), closed)

    def test_refusal_detail_firewall_and_gate_codes_have_turkish_text(self) -> None:
        from okul_zili import services
        from okul_zili.app import LOG_DETAIL_LABELS, LOG_RESULT_LABELS, LOG_SCOPE_LABELS

        refusal = self.line(olay="panel_baglanti_reddi", seviye="uyarı", neden="adres", ayrinti="ag_disi")
        self.assertTrue(refusal.endswith("Panel bağlantısı reddedildi: izinsiz adres — okul ağı dışından"), refusal)
        limit = self.line(olay="panel_baglanti_reddi", seviye="uyarı", neden="sinir", ayrinti="adres_basi")
        self.assertTrue(limit.endswith("bağlantı sınırı — adres başına bağlantı sınırı"), limit)
        started = self.line(olay="panel_baslatildi", kapi=8765, dinleyici="ag")
        self.assertTrue(started.endswith("Yerel panel başlatıldı: kapı 8765 — ağ dinleyicisi"), started)
        asked = self.line(olay="panel_guvenlik_duvari", eylem="kur", kapi=8765, durum="istendi")
        self.assertTrue(asked.endswith("Panel güvenlik duvarı kuralı: kuralı kur — kapı 8765 — yönetici izni istendi"), asked)
        removed = self.line(olay="panel_guvenlik_duvari", eylem="kaldir", kapi=8765, durum="yok")
        self.assertTrue(removed.endswith("kuralı kaldır — kapı 8765 — kural kaldırıldı"), removed)
        exported = self.line(olay="panel_denetim_izi_aktarildi", adet=12)
        self.assertIn("Denetim izi dışa aktarıldı", exported)
        self.assertEqual(set(remote_access.SCOPES), set(LOG_SCOPE_LABELS))
        for code in ("ag_disi", "liste_disi", "kapsam", "dinleyici", "adres_gecersiz", "adres_basi", "ag_toplami", "toplam"):
            self.assertIn(code, LOG_DETAIL_LABELS)
        for name, value in vars(services).items():
            if name.startswith("CODE_GATE_"):
                self.assertTrue(LOG_RESULT_LABELS[value].startswith("reddedildi: "), value)

    def test_firewall_command_log_lines_are_json_records(self) -> None:
        # Olay günlüğü JSON satırlarıdır; düz metin satırı pilot çözümlemesinde bozuk sayılır.
        handler = _Collector()
        logger = logging.getLogger("okul_zili")
        logger.addHandler(handler)
        previous = logger.level
        logger.setLevel(logging.INFO)
        self.addCleanup(logger.setLevel, previous)
        self.addCleanup(logger.removeHandler, handler)
        firewall._log("uyarı", "Yönetici izni verilmedi.", kod=5)
        payload = json.loads(handler.lines[-1])
        self.assertEqual((firewall.LOG_EVENT, "uyarı", 5), (payload["olay"], payload["seviye"], payload["kod"]))
        from okul_zili.app import LOG_EVENT_LABELS

        self.assertIn(firewall.LOG_EVENT, LOG_EVENT_LABELS)
        # Denetim izine düşmez (panel_ önekli değildir).
        self.assertFalse(firewall.LOG_EVENT.startswith("panel_"))


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class AuditWiringTests(ServiceTestCase):
    """K9: hizmet ve panel kayıtları aynı günlükçü üzerinden denetim izine düşer."""

    def setUp(self) -> None:
        super().setUp()
        self.trail = AuditTrail(self.root)
        attach_audit_trail(self.logger, self.trail)

    def entries(self, event: str | None = None) -> list[dict[str, str]]:
        return [item for item in self.trail.read_recent() if event is None or item["olay"] == event]

    def test_service_actions_and_gate_refusals_reach_the_trail(self) -> None:
        self.ring_and_wait(remote(), "ogretmen")
        self.service.set_muted_today(remote(), True)
        self.service.ring(remote(), "ogretmen")
        results = [(item["eylem"], item["sonuc"], item["kaynak"]) for item in self.entries("eylem")]
        self.assertEqual(
            [("zil_cal", "tamam", "127.0.0.1"), ("bugun_sustur", "tamam", "127.0.0.1"), ("zil_cal", "kapi_sessiz", "127.0.0.1")],
            results,
        )
        last = self.trail.last_remote_action()
        assert last is not None
        self.assertEqual(("zil_cal", "kapi_sessiz"), (last["eylem"], last["sonuc"]))
        # Zil sonucu gibi olağan kayıtlar denetim izine girmez.
        self.assertEqual({"eylem"}, {item["olay"] for item in self.entries()})

    def test_settings_consent_firewall_and_session_changes_reach_the_trail(self) -> None:
        from okul_zili.panel_control import PanelController
        from tests.test_app_panel import FakeServer

        backend = FakeFirewall()
        controller = PanelController(
            self.service, self.root, self.logger,
            server_factory=lambda service, repository, logger, port: FakeServer(port),
            firewall_backend=backend,
        )
        self.addCleanup(controller.stop)
        controller.set_password(PASSWORD)
        controller.configure_network(SCOPE_LIST, allowlist="192.168.1.25", bind_address=LAN, consent_version=RISK_TEXT_VERSION)
        controller.set_enabled(True)
        controller.firewall_install()
        controller.close_all_sessions()
        controller.configure_network(SCOPE_LOCAL)
        events = [item["olay"] for item in self.entries()]
        self.assertIn("panel_parolasi_degisti", events)
        self.assertIn("panel_guvenlik_duvari", events)
        self.assertGreaterEqual(events.count("panel_ayari"), 4)
        details = " | ".join(item.get("ayrinti", "") for item in self.entries())
        self.assertIn("kapsam=liste", details)
        self.assertIn("kapsam=bu_bilgisayar", details)
        self.assertIn("kapi=8765", details)
        raw = "".join(path.read_text(encoding="utf-8") for path in self.trail.files())
        self.assertNotIn(PASSWORD, raw)
        firewall_entry = self.entries("panel_guvenlik_duvari")[0]
        self.assertEqual("kur", firewall_entry["eylem"])
        self.assertIn("durum=istendi", firewall_entry["ayrinti"])

    def test_export_masks_addresses(self) -> None:
        actor = type(remote())(role="nobetci", label="panel", origin="192.168.1.25")
        self.ring_and_wait(actor, "ogretmen")
        target = Path(tempfile.mkdtemp(dir=self.root)) / "denetim.csv"
        self.assertEqual(1, self.trail.export(target))
        text = target.read_text(encoding="utf-8-sig")
        self.assertIn("192.168.1.x", text)
        self.assertNotIn("192.168.1.25", text)


class PanelCodeLabelTests(unittest.TestCase):
    """Bulgu 4c: panel kodlarının ekranda ve dışa aktarımda Türkçe, tekrarsız karşılığı."""

    STAMP = "2026-11-28T10:00:00+03:00"

    def line(self, **fields: object) -> str:
        from okul_zili.app import format_log_line

        return format_log_line({"zaman": self.STAMP, "seviye": "kritik", **fields})

    def row(self, **fields: str) -> dict[str, str]:
        from okul_zili.app import audit_export_row

        return audit_export_row(fields)

    def test_network_listener_failures_are_turkish_and_not_repeated(self) -> None:
        from okul_zili.app import LOG_DETAIL_LABELS

        cases = (
            ("adres_yok", "adres_yok"),
            ("kapi_kullanimda", "kapi_kullanimda"),
            ("soket", "hata"),
        )
        for reason, detail in cases:
            with self.subTest(ayrinti=detail):
                text = self.line(olay="panel_baslatilamadi", neden=reason, dinleyici="ag", ayrinti=detail)
                shown = text.split(": ", 1)[1]
                label = LOG_DETAIL_LABELS[detail]
                self.assertEqual(1, shown.count(label), text)
                self.assertEqual(1, shown.count("ağ dinleyicisi"), text)
                self.assertNotIn("_", shown)
                self.assertNotIn(detail.replace("_", " "), shown.replace(label, "").replace("hatası", ""))
                pieces = shown.split(" — ")
                self.assertEqual(len(pieces), len(set(pieces)), text)
        missing = self.line(olay="panel_baslatilamadi", neden="adres_yok", dinleyici="ag", ayrinti="adres_yok")
        self.assertIn("seçili ağ adresi bu bilgisayarda yok", missing)
        self.assertNotIn("soket", missing)
        self.assertTrue(
            missing.endswith("Yerel panel başlatılamadı: ağ dinleyicisi — seçili ağ adresi bu bilgisayarda yok"),
            missing,
        )
        busy = self.line(olay="panel_baslatilamadi", neden="kapi_kullanimda", dinleyici="ag", ayrinti="kapi_kullanimda")
        self.assertTrue(busy.endswith("Yerel panel başlatılamadı: ağ dinleyicisi — kapı kullanımda"), busy)

    def test_login_lock_kind_is_shown_in_turkish(self) -> None:
        from okul_zili.app import _AUDIT_DETAIL_VALUE_LABELS
        from okul_zili.panel_control import ALARM_SUSTAINED, ALARM_SUSTAINED_CLIENT

        for kind in (ALARM_SUSTAINED, ALARM_SUSTAINED_CLIENT):
            with self.subTest(tur=kind):
                label = _AUDIT_DETAIL_VALUE_LABELS["tur"][kind]
                self.assertIn("24 saat", label)
                exported = self.row(olay="panel_giris_kilidi", ayrinti=f"tur={kind}")
                self.assertEqual(f"tür: {label}", exported["ayrinti"])
                self.assertIn(label, self.line(olay="panel_giris_kilidi", tur=kind))
        self.assertNotEqual(
            _AUDIT_DETAIL_VALUE_LABELS["tur"][ALARM_SUSTAINED],
            _AUDIT_DETAIL_VALUE_LABELS["tur"][ALARM_SUSTAINED_CLIENT],
        )

    def test_firewall_export_row_is_turkish(self) -> None:
        asked = self.row(olay="panel_guvenlik_duvari", eylem="kur", ayrinti="durum=istendi,kapi=8765")
        self.assertEqual(("kuralı kur", "durum: yönetici izni istendi; kapı: 8765"), (asked["eylem"], asked["ayrinti"]))
        removed = self.row(olay="panel_guvenlik_duvari", eylem="kaldir", ayrinti="durum=yok,kapi=8765")
        self.assertEqual(("kuralı kaldır", "durum: kural kaldırıldı; kapı: 8765"), (removed["eylem"], removed["ayrinti"]))
        # HTTP durum kodu olduğu gibi geçer; eylem kaydının eylem çevirisi değişmez.
        request = self.row(olay="panel_istek_reddi", ayrinti="neden=host,durum=421")
        self.assertEqual("neden: geçersiz Host başlığı; durum: 421", request["ayrinti"])
        self.assertEqual("Zil çal", self.row(olay="eylem", eylem="zil_cal")["eylem"])

    def test_combined_listener_detail_exports_without_raw_codes(self) -> None:
        missing = self.row(olay="panel_baslatilamadi", ayrinti="adres_yok,dinleyici=ag")
        self.assertEqual("seçili ağ adresi bu bilgisayarda yok; dinleyici: ağ", missing["ayrinti"])
        busy = self.row(olay="panel_baslatilamadi", ayrinti="kapi_kullanimda,dinleyici=ag")
        self.assertEqual("kapı kullanımda; dinleyici: ağ", busy["ayrinti"])
        repeat = self.row(olay="panel_istek_reddi", ayrinti="neden=host,durum=421,tekrar=3")
        self.assertTrue(repeat["ayrinti"].startswith("neden: geçersiz Host başlığı; durum: 421; "), repeat["ayrinti"])
        self.assertIn("3", repeat["ayrinti"])

    def test_every_panel_code_has_a_turkish_label(self) -> None:
        """remote_panel / remote_access / panel_control'ün ürettiği her kodu kaynaktan tarar."""
        import ast

        from okul_zili import panel_control, remote_panel
        from okul_zili.app import (
            _AUDIT_DETAIL_VALUE_LABELS,
            LOG_DETAIL_LABELS,
            LOG_FIREWALL_ACTION_LABELS,
            LOG_FIREWALL_STATE_LABELS,
            LOG_REASON_LABELS,
        )

        def strings(node: ast.AST) -> set[str]:
            return {item.value for item in ast.walk(node) if isinstance(item, ast.Constant) and isinstance(item.value, str)}

        def resolve(node: ast.AST, module: object) -> set[str]:
            if isinstance(node, ast.Name) and isinstance(getattr(module, node.id, None), str):
                return {getattr(module, node.id)}
            return strings(node)

        reasons: set[str] = set()
        details: set[str] = set()
        states: set[str] = set()
        actions: set[str] = set()
        for module in (remote_panel, remote_access, panel_control):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "_admit":
                    for item in ast.walk(node):
                        if isinstance(item, ast.Return) and item.value is not None:
                            details |= strings(item.value)
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                args = node.args
                for keyword in node.keywords:
                    if keyword.arg == "neden":
                        reasons |= resolve(keyword.value, module)
                    elif keyword.arg == "ayrinti":
                        details |= resolve(keyword.value, module)
                    elif keyword.arg == "durum" and module is panel_control:
                        states |= strings(keyword.value)
                if name == "_HttpError" and len(args) >= 2:
                    reasons |= resolve(args[1], module)
                elif name == "_reject" and len(args) >= 3:
                    reasons |= resolve(args[2], module)
                elif name == "_fail" and len(args) >= 2:
                    reasons |= resolve(args[1], module)
                elif name == "_network_failed" and len(args) >= 4:
                    details |= resolve(args[0], module)
                    reasons |= resolve(args[3], module)
                elif name == "ClientDecision" and len(args) >= 2:
                    allowed = args[0]
                    if isinstance(allowed, ast.Constant) and allowed.value is False:
                        details |= resolve(args[1], module)
                elif name == "_firewall_change" and args:
                    actions |= resolve(args[0], module)
        # Tarama gerçekten bir şey bulmalı (kaynak biçimi değişirse test boşa geçmesin).
        self.assertTrue({"adres_yok", "kapi_kullanimda", "hata", "liste_disi", "adres_basi"} <= details, details)
        self.assertTrue({"host", "soket", "kapi_kullanimda", "guvenlik_duvari"} <= reasons, reasons)
        self.assertTrue({"istendi", "yapilamadi"} <= states, states)
        self.assertEqual({"kur", "kaldir"}, actions)
        details.discard("")
        self.assertEqual(set(), details - set(LOG_DETAIL_LABELS), "etiketsiz ayrıntı kodu")
        self.assertEqual(set(), reasons - set(LOG_REASON_LABELS), "etiketsiz neden kodu")
        self.assertEqual(set(), (states | {"var", "yok"}) - set(LOG_FIREWALL_STATE_LABELS), "etiketsiz durum kodu")
        self.assertEqual(set(), actions - set(LOG_FIREWALL_ACTION_LABELS), "etiketsiz güvenlik duvarı işlemi")
        lock_kinds = {panel_control.ALARM_SUSTAINED, panel_control.ALARM_SUSTAINED_CLIENT}
        self.assertEqual(set(), lock_kinds - set(_AUDIT_DETAIL_VALUE_LABELS.get("tur", {})), "etiketsiz kilit türü")
        # Ağ dinleyicisi hata kodları (açılamama durumları) da etiketli olmalı.
        for name in ("NETWORK_ADDRESS_MISSING", "NETWORK_PORT_BUSY", "NETWORK_ERROR"):
            self.assertIn(getattr(remote_panel, name), LOG_DETAIL_LABELS, name)


if __name__ == "__main__":
    unittest.main()
