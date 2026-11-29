"""Faz 11 pencereleri: panel ayarı ve risk bilgilendirmesi (gizli pencereyle).

Pencereler hiç gösterilmez: kök pencere geri çekilir, kipli pencerenin kendini
gösteren adımı sahtelenir ve olay döngüsü çalıştırılmaz. Ekranı olmayan
ortamda (ör. başsız Linux CI) sınıf atlanır; pencereden bağımsız mantık
``tests/test_panel_wiring.py`` içinde her ortamda sınanır.
"""

from __future__ import annotations

from pathlib import Path

from dataclasses import replace
import tkinter as tk
import unittest
from unittest import mock

from okul_zili import dialogs
from okul_zili.dialogs import PanelSettingsDialog, RiskConsentDialog, SafeModalToplevel
from okul_zili.firewall import FirewallResult
from okul_zili.panel_control import FirewallView, PanelState, risk_notice
from okul_zili.remote_access import (
    RISK_TEXT_VERSION,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    LocalInterface,
)


LAN = "192.168.1.10"
NOT_NEEDED = FirewallView("gerekmez", "iyi", "Panel okul ağına açık değil; güvenlik duvarı kuralı gerekmiyor.", True)
MISSING = FirewallView("kural_yok", "uyarı", "Panel okul ağına açık ama güvenlik duvarı kuralı yok.", True, can_install=True)
READY = FirewallView("uygun", "iyi", "Güvenlik duvarı kuralı var (kapı 8765).", True, can_remove=True)
STALE = FirewallView("kural_gereksiz", "uyarı", "Güvenlik duvarı kuralı duruyor ama panel okul ağına açık değil.", True, can_remove=True)


class FakeController:
    """Panel denetleyicisinin pencerenin kullandığı yüzü; hiçbir şeyi gerçekten açmaz."""

    def __init__(self) -> None:
        self.current = PanelState(
            "kapali", "iyi", False, enabled=False, has_password=True, port=8765, url=None,
            detail="Yerel panel kapalı; uygulama hiçbir gelen bağlantıyı kabul etmiyor.",
        )
        self.interfaces: tuple[LocalInterface, ...] = (LocalInterface(LAN, 24),)
        self.view = NOT_NEEDED
        self.view_after_install = READY
        self.calls: list[tuple] = []
        self.configure_error: Exception | None = None

    def state(self) -> PanelState:
        return self.current

    def local_interfaces(self) -> tuple[LocalInterface, ...]:
        return self.interfaces

    def configure_network(self, scope, *, allowlist=None, bind_address=None, consent_version=None) -> PanelState:
        self.calls.append(("configure_network", scope, allowlist, bind_address, consent_version))
        if self.configure_error is not None:
            raise self.configure_error
        network = scope != SCOPE_LOCAL
        self.current = replace(
            self.current,
            scope=scope,
            effective_scope=scope,
            allowlist=self.current.allowlist if allowlist is None else tuple(allowlist),
            bind_address=self.current.bind_address if bind_address is None else bind_address,
            consent_current=self.current.consent_current or consent_version is not None,
            consent_at=self.current.consent_at or ("2026-11-28T10:00:00+03:00" if consent_version else ""),
        )
        if network and self.current.enabled:
            self.view = MISSING
        return self.current

    def set_enabled(self, enabled: bool) -> PanelState:
        self.calls.append(("set_enabled", enabled))
        self.current = replace(self.current, enabled=enabled, running=enabled, code="calisiyor" if enabled else "kapali")
        return self.current

    def set_port(self, port: int) -> PanelState:
        self.calls.append(("set_port", port))
        self.current = replace(self.current, port=port)
        return self.current

    def close_all_sessions(self) -> int:
        self.calls.append(("close_all_sessions",))
        return 2

    def retry_network(self) -> PanelState:
        self.calls.append(("retry_network",))
        return self.current

    def reset_login_throttle(self) -> bool:
        return False

    def suggest_password(self) -> str:
        return "onerilen-parola-73"

    def firewall_view(self, *, refresh: bool = False) -> FirewallView:
        self.calls.append(("firewall_view", refresh))
        return self.view

    def firewall_install(self) -> FirewallResult:
        self.calls.append(("firewall_install",))
        self.view = self.view_after_install
        return FirewallResult(True, "Yönetici izni istendi.")

    def firewall_remove(self) -> FirewallResult:
        self.calls.append(("firewall_remove",))
        self.view = NOT_NEEDED
        return FirewallResult(True, "Yönetici izni istendi.")

    def named(self, name: str) -> list[tuple]:
        return [call for call in self.calls if call[0] == name]


class HiddenWindowTestCase(unittest.TestCase):
    root: tk.Tk

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # ekran yok (başsız ortam)
            raise unittest.SkipTest(f"Tk penceresi açılamıyor: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.root.destroy()
        except tk.TclError:
            pass

    def setUp(self) -> None:
        # Kipli pencere kendini göstermesin, odağı/girdiyi almasın.
        for name in ("_activate_modal", "_take_modal_grab", "_verify_modal_visible"):
            patcher = mock.patch.object(SafeModalToplevel, name, lambda self: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        box = mock.patch.object(dialogs, "messagebox")
        self.messagebox = box.start()
        self.addCleanup(box.stop)
        self.messagebox.askyesno.return_value = False
        self.messagebox.askokcancel.return_value = False

    def window(self, factory):
        created = factory()
        created.withdraw()
        self.addCleanup(self._destroy, created)
        return created

    @staticmethod
    def _destroy(window: tk.Misc) -> None:
        try:
            window.destroy()
        except tk.TclError:
            pass


class RiskConsentDialogTests(HiddenWindowTestCase):
    def test_nine_items_are_shown_and_opening_needs_the_checkbox(self) -> None:
        dialog = self.window(lambda: RiskConsentDialog(self.root, risk_notice()))
        text = dialog.text_box.get("1.0", "end")
        for index, item in enumerate(risk_notice().items, start=1):
            self.assertIn(f"{index}. {item}", text)
        self.assertIn("9. ", text)
        self.assertEqual(RISK_TEXT_VERSION, dialog.version)
        assert dialog.accept_button is not None and dialog.consent_box is not None
        self.assertEqual("Ağa aç", dialog.accept_button.cget("text"))
        self.assertEqual("disabled", dialog.accept_button.cget("state"))
        self.assertEqual(risk_notice().consent_label, dialog.consent_box.cget("text"))
        # Onay kutusu işaretlenmeden kabul edilemez (düğme elle tetiklense de).
        dialog._accept()
        self.assertFalse(dialog.accepted)
        self.assertTrue(dialog.winfo_exists())
        dialog.consent_var.set(True)
        dialog._sync_accept()
        self.assertEqual("normal", dialog.accept_button.cget("state"))
        dialog._accept()
        self.assertTrue(dialog.accepted)

    def test_closing_without_accepting_leaves_it_declined(self) -> None:
        dialog = self.window(lambda: RiskConsentDialog(self.root, risk_notice()))
        dialog.consent_var.set(True)
        dialog.destroy()
        self.assertFalse(dialog.accepted)

    def test_read_only_view_has_no_consent_controls(self) -> None:
        dialog = self.window(lambda: RiskConsentDialog(self.root, risk_notice(), read_only=True, footer="Onay: 28.11.2026"))
        self.assertIsNone(dialog.consent_box)
        self.assertIsNone(dialog.accept_button)
        dialog._accept()
        self.assertFalse(dialog.accepted)
        self.assertIn("1. ", dialog.text_box.get("1.0", "end"))


class PanelSettingsDialogTests(HiddenWindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.controller = FakeController()
        self.changes = 0
        self.consent_answers: list[int | None] = []
        self.consent_requests = 0

    def open(self) -> PanelSettingsDialog:
        dialog = self.window(
            lambda: PanelSettingsDialog(
                self.root, self.controller, lambda pin: False, self._changed, firewall_async=False
            )
        )

        def ask() -> int | None:
            self.consent_requests += 1
            return self.consent_answers.pop(0) if self.consent_answers else None

        dialog._ask_consent = ask  # type: ignore[method-assign]
        return dialog

    def _changed(self) -> None:
        self.changes += 1

    def select_address(self, dialog: PanelSettingsDialog, address: str) -> None:
        label = next(label for label, value in dialog._interface_addresses.items() if value == address)
        dialog.interface_var.set(label)

    def write_list(self, dialog: PanelSettingsDialog, text: str) -> None:
        dialog.allowlist_box.configure(state="normal")
        dialog.allowlist_box.delete("1.0", "end")
        dialog.allowlist_box.insert("end", text)

    def test_opens_on_this_computer_with_the_single_address_preselected(self) -> None:
        dialog = self.open()
        self.assertEqual(SCOPE_LOCAL, dialog.scope_var.get())
        self.assertEqual([SCOPE_LOCAL, SCOPE_LIST, SCOPE_NETWORK], list(dialog.scope_buttons))
        self.assertEqual(LAN, dialog._selected_address())
        self.assertEqual("○  Yerel panel kapalı", dialog.status_label.cget("text"))
        self.assertEqual("http://127.0.0.1:8765", dialog.address_var.get())
        self.assertIn("henüz onaylanmadı", dialog.consent_label.cget("text"))
        self.assertEqual("disabled", dialog.sessions_button.cget("state"))
        self.assertEqual("disabled", dialog.firewall_install_button.cget("state"))
        self.assertEqual([("firewall_view", False)], self.controller.named("firewall_view"))
        self.assertEqual([], self.controller.named("configure_network"))

    def test_window_fits_a_1366_by_768_screen(self) -> None:
        dialog = self.open()
        dialog.update_idletasks()
        with mock.patch.object(dialog, "winfo_screenwidth", return_value=1366), mock.patch.object(
            dialog, "winfo_screenheight", return_value=768
        ):
            card = dialogs._dialog_card(dialog, 760, 700)
        geometry = dialog.geometry().split("+")[0]
        width, height = (int(part) for part in geometry.split("x"))
        self.assertLessEqual(width, 1366 - 64)
        self.assertLessEqual(height, 768 - 96)
        card.destroy()
        # İçerik kaydırılabilir; alt düğmeler kaydırılan bölümün dışındadır.
        self.assertIsInstance(dialog.body, dialogs.ctk.CTkScrollableFrame)
        self.assertNotEqual(str(dialog.toggle_button.master), str(dialog.body))

    def test_missing_requirements_are_explained_without_asking_for_consent(self) -> None:
        self.controller.current = replace(self.controller.current, has_password=False)
        self.controller.interfaces = ()
        dialog = self.open()
        dialog.scope_var.set(SCOPE_LIST)
        dialog._render_scope_fields()
        self.write_list(dialog, "192.168.1.25\n8.8.8.8")
        dialog._save_access()
        message = dialog.access_error.cget("text")
        self.assertIn("panel parolası belirleyin", message)
        self.assertIn("adresi seçin", message)
        self.assertIn("Satır 2", message)
        self.assertEqual(0, self.consent_requests)
        self.assertEqual([], self.controller.named("configure_network"))
        self.assertIn("ağına bağlı bir adres bulunamadı", dialog.interface_note.cget("text"))

    def test_whole_network_scope_disables_the_allowlist_and_says_so(self) -> None:
        from okul_zili.panel_control import ALLOWLIST_HINT, ALLOWLIST_IGNORED_NOTICE, ALLOWLIST_TITLE

        self.controller.current = replace(self.controller.current, allowlist=("192.168.1.25",))
        dialog = self.open()
        self.assertEqual(ALLOWLIST_TITLE, dialog.allowlist_title.cget("text"))
        for scope, state, hint in (
            (SCOPE_LOCAL, "disabled", ALLOWLIST_HINT),
            (SCOPE_LIST, "normal", ALLOWLIST_HINT),
            (SCOPE_NETWORK, "disabled", ALLOWLIST_IGNORED_NOTICE),
        ):
            with self.subTest(kapsam=scope):
                dialog.scope_var.set(scope)
                dialog._render_scope_fields()
                # CTkTextbox durumu iç Tk metin kutusundan okunur.
                self.assertEqual(state, str(dialog.allowlist_box._textbox.cget("state")))
                self.assertEqual(hint, dialog.allowlist_hint.cget("text"))
        # "Yerel ağ" kapsamı kaydedilirken liste gönderilmez (olduğu gibi kalır).
        dialog.scope_var.set(SCOPE_NETWORK)
        dialog._render_scope_fields()
        self.consent_answers = [RISK_TEXT_VERSION]
        dialog._save_access()
        self.assertEqual(
            [("configure_network", SCOPE_NETWORK, None, LAN, RISK_TEXT_VERSION)],
            self.controller.named("configure_network"),
        )
        self.assertEqual(ALLOWLIST_IGNORED_NOTICE, dialog.allowlist_hint.cget("text"))

    def test_missing_password_is_explained_on_the_first_screen(self) -> None:
        from okul_zili.panel_control import PASSWORD_REQUIRED_HINT

        self.controller.current = replace(self.controller.current, has_password=False)
        dialog = self.open()
        self.assertEqual("disabled", dialog.toggle_button.cget("state"))
        # Gerekçe durum kartındadır (kaydırmadan görünür), parola satırının yanında değil.
        self.assertTrue(dialog.password_hint.winfo_manager())
        self.assertEqual(str(dialog.status_label.master), str(dialog.password_hint.master))
        self.assertEqual(PASSWORD_REQUIRED_HINT, dialog.password_hint.cget("text"))
        self.assertIn("önce panel parolası belirleyin", PASSWORD_REQUIRED_HINT)
        self.controller.current = replace(self.controller.current, has_password=True)
        dialog._render()
        self.assertFalse(dialog.password_hint.winfo_manager())
        self.assertEqual("normal", dialog.toggle_button.cget("state"))

    def test_stale_consent_tells_which_button_asks_again(self) -> None:
        self.controller.current = replace(
            self.controller.current,
            scope=SCOPE_NETWORK,
            effective_scope=SCOPE_LOCAL,
            bind_address=LAN,
            consent_current=False,
            consent_at="2026-11-01T09:00:00+03:00",
        )
        dialog = self.open()
        self.assertIn("“Erişim ayarını kaydet”e basın", dialog.consent_label.cget("text"))
        self.consent_answers = [RISK_TEXT_VERSION]
        dialog._save_access()
        self.assertEqual(1, self.consent_requests)  # hiçbir şey değişmeden kaydet → onay istenir
        self.assertEqual(RISK_TEXT_VERSION, self.controller.named("configure_network")[0][4])

    def test_labels_wrap_inside_the_card(self) -> None:
        # Kart içi etiketlere 620 px, kaydırılan gövdeye 648 px kalır; daha geniş
        # kaydırma genişliği satır sonundaki harfleri (ör. adresin son hanesini) keser.
        dialog = self.open()
        for name in ("status_label", "detail_label", "interface_note", "allowlist_hint", "access_error", "consent_label", "firewall_label", "firewall_note", "password_hint", "allowlist_title"):
            with self.subTest(etiket=name):
                self.assertLessEqual(int(getattr(dialog, name).cget("wraplength")), 600)
        self.assertLessEqual(int(dialog.address_note.cget("wraplength")), 620)
        source = Path(dialogs.__file__).read_text(encoding="utf-8")
        panel = source.split("class PanelSettingsDialog(SafeModalToplevel):", 1)[1]
        self.assertNotIn("wraplength=640", panel)
        self.assertNotIn("wraplength=660", panel)

    def test_waiting_for_the_firewall_rule_is_shown_as_such(self) -> None:
        self.controller.current = replace(
            self.controller.current,
            enabled=True,
            running=True,
            code="calisiyor",
            level="uyarı",
            scope=SCOPE_NETWORK,
            effective_scope=SCOPE_NETWORK,
            network_code="duvar_kurali",
            url="http://127.0.0.1:8765",
        )
        dialog = self.open()
        self.assertIn("güvenlik duvarı kuralını bekliyor", dialog.status_label.cget("text"))
        self.assertEqual("http://127.0.0.1:8765", dialog.address_var.get())

    def test_declining_the_notice_changes_nothing(self) -> None:
        dialog = self.open()
        dialog.scope_var.set(SCOPE_NETWORK)
        dialog._render_scope_fields()
        self.consent_answers = [None]
        dialog._save_access()
        self.assertEqual(1, self.consent_requests)
        self.assertEqual([], self.controller.named("configure_network"))
        self.assertEqual(SCOPE_LOCAL, dialog.scope_var.get())
        self.assertEqual(0, self.changes)

    def test_accepting_the_notice_saves_scope_list_address_and_consent_together(self) -> None:
        dialog = self.open()
        dialog.scope_var.set(SCOPE_LIST)
        dialog._render_scope_fields()
        # Tek adres + alt ağ karışımı sessizce genişletilmez: önce düzeltme istenir.
        self.write_list(dialog, "192.168.1.25\n192.168.1.7/24")
        self.consent_answers = [RISK_TEXT_VERSION]
        dialog._save_access()
        self.assertIn("hem tek adres hem alt ağ", dialog.access_error.cget("text"))
        self.assertIn("256 adres", dialog.access_error.cget("text"))
        self.assertEqual([], self.controller.named("configure_network"))
        self.assertEqual(0, self.consent_requests)
        self.write_list(dialog, "192.168.1.25\n192.168.1.0/24")
        dialog._save_access()
        self.assertEqual(
            [("configure_network", SCOPE_LIST, ("192.168.1.25", "192.168.1.0/24"), LAN, RISK_TEXT_VERSION)],
            self.controller.named("configure_network"),
        )
        self.assertEqual(1, self.changes)
        self.assertEqual("", dialog.access_error.cget("text"))
        self.assertEqual("192.168.1.25\n192.168.1.0/24", dialog._allowlist_text())
        self.assertIn("28.11.2026 10:00", dialog.consent_label.cget("text"))
        # Kayıttan sonra güvenlik duvarı durumu yeniden okunur.
        self.assertIn(("firewall_view", True), self.controller.calls)

    def test_switching_between_network_scopes_does_not_ask_again(self) -> None:
        self.controller.current = replace(
            self.controller.current, scope=SCOPE_NETWORK, effective_scope=SCOPE_NETWORK, bind_address=LAN,
            consent_current=True, consent_at="2026-11-28T10:00:00+03:00",
        )
        dialog = self.open()
        self.assertEqual(SCOPE_NETWORK, dialog.scope_var.get())
        dialog.scope_var.set(SCOPE_LIST)
        dialog._render_scope_fields()
        self.write_list(dialog, "192.168.1.25")
        dialog._save_access()
        self.assertEqual(0, self.consent_requests)
        self.assertEqual(
            [("configure_network", SCOPE_LIST, ("192.168.1.25",), LAN, None)],
            self.controller.named("configure_network"),
        )

    def test_controller_refusal_is_shown_in_the_window(self) -> None:
        self.controller.configure_error = ValueError("İzin listesine en çok 64 satır yazılabilir.")
        dialog = self.open()
        dialog.scope_var.set(SCOPE_NETWORK)
        self.consent_answers = [RISK_TEXT_VERSION]
        dialog._save_access()
        self.assertIn("en çok 64 satır", dialog.access_error.cget("text"))
        self.assertEqual(0, self.changes)

    def test_opening_the_panel_on_the_network_offers_the_firewall_rule(self) -> None:
        self.controller.current = replace(
            self.controller.current, scope=SCOPE_NETWORK, effective_scope=SCOPE_NETWORK, bind_address=LAN,
            consent_current=True, consent_at="2026-11-28T10:00:00+03:00",
        )
        dialog = self.open()
        self.controller.view = MISSING
        self.messagebox.askyesno.side_effect = [True, True]  # "Paneli aç" + "Kural şimdi kurulsun mu?"
        dialog._toggle()
        self.assertEqual([("set_enabled", True)], self.controller.named("set_enabled"))
        confirmation = self.messagebox.askyesno.call_args_list[0].args[1]
        self.assertIn("OKUL AĞINA AÇIK", confirmation)
        offer = self.messagebox.askyesno.call_args_list[1].args[1]
        self.assertIn("Kural şimdi kurulsun mu?", offer)
        self.assertIn("“Evet”i seçin", offer)  # UAC izni isteneceği söylenir
        self.assertEqual(1, len(self.controller.named("firewall_install")))
        # Sonuç yeniden sorgulanır ve satır "uygun"a döner.
        self.assertEqual("Güvenlik duvarı kuralı var (kapı 8765).", dialog.firewall_label.cget("text"))
        self.assertEqual("normal", dialog.firewall_remove_button.cget("state"))

    def test_unfinished_elevation_is_reported_instead_of_claiming_success(self) -> None:
        self.controller.current = replace(
            self.controller.current, enabled=True, running=True, scope=SCOPE_NETWORK,
            effective_scope=SCOPE_NETWORK, bind_address=LAN, consent_current=True,
        )
        self.controller.view = MISSING
        self.controller.view_after_install = MISSING  # izin verilmedi: kural hâlâ yok
        dialog = self.open()
        self.messagebox.askokcancel.return_value = True
        dialog._install_firewall()
        self.assertIn("“Evet”i seçin", self.messagebox.askokcancel.call_args.args[1])
        self.assertIn("İşlem tamamlanmadı", dialog.firewall_label.cget("text"))

    def test_closing_the_panel_offers_to_remove_the_rule(self) -> None:
        self.controller.current = replace(
            self.controller.current, enabled=True, running=True, scope=SCOPE_NETWORK,
            effective_scope=SCOPE_NETWORK, bind_address=LAN, consent_current=True,
        )
        self.controller.view = READY
        dialog = self.open()
        self.assertEqual("Paneli kapat", dialog.toggle_button.cget("text"))
        self.controller.view = STALE
        self.messagebox.askyesno.side_effect = [True]
        dialog._toggle()
        self.assertEqual([("set_enabled", False)], self.controller.named("set_enabled"))
        self.assertIn("Kural şimdi kaldırılsın mı?", self.messagebox.askyesno.call_args.args[1])
        self.assertEqual(1, len(self.controller.named("firewall_remove")))

    def test_linux_shows_the_instruction_button_instead_of_rule_buttons(self) -> None:
        self.controller.view = FirewallView(
            "elle", "iyi", "Bu bilgisayarda güvenlik duvarını Okul Zili değiştirmez.", False,
            instructions="sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp",
        )
        dialog = self.open()
        self.assertEqual("pack", dialog.firewall_guide_button.winfo_manager())
        self.assertEqual("", dialog.firewall_install_button.winfo_manager())
        self.assertEqual("", dialog.firewall_remove_button.winfo_manager())
        self.assertIn("Okul Zili değiştirmez", dialog.firewall_note.cget("text"))

    def test_sessions_copy_and_notice_buttons(self) -> None:
        self.controller.current = replace(
            self.controller.current, enabled=True, running=True, url="http://127.0.0.1:8765",
            scope=SCOPE_NETWORK, effective_scope=SCOPE_NETWORK, bind_address=LAN,
            network_code="dinliyor", network_url=f"http://{LAN}:8765", session_count=3,
            consent_current=True, consent_at="2026-11-28T10:00:00+03:00",
        )
        dialog = self.open()
        self.assertEqual("●  Ağ paneli AÇIK", dialog.status_label.cget("text"))
        self.assertEqual(f"http://{LAN}:8765", dialog.address_var.get())
        self.assertIn("http://127.0.0.1:8765", dialog.address_note.cget("text"))
        self.assertEqual("Açık oturum: 3", dialog.session_label.cget("text"))
        dialog._copy_address()
        self.assertEqual(f"http://{LAN}:8765", dialog.clipboard_get())
        dialog._close_sessions()
        self.assertEqual(1, len(self.controller.named("close_all_sessions")))
        self.assertIn("2 panel oturumu kapatıldı", self.messagebox.showinfo.call_args.args[1])
        with mock.patch.object(dialog, "wait_window"), mock.patch.object(dialogs, "RiskConsentDialog") as notice:
            dialog._show_notice()
        self.assertTrue(notice.call_args.kwargs["read_only"])
        self.assertIn("28.11.2026 10:00", notice.call_args.kwargs["footer"])


if __name__ == "__main__":
    unittest.main()
