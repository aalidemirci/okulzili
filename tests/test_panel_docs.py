"""Yerel ağ paneli belgelerinin kodla eşitliği (Faz 11.8).

Risk bilgilendirmesinin tek kaynağı ``remote_access.RISK_ITEMS``'tır; ayar
penceresi bu sabiti gösterir, KULLANIM.md aynı metni taşır. Buradaki testler
belgenin koddan sapmasını (madde değişti ama kılavuz eski kaldı) yakalar ve
Faz 10 döneminin "yalnız 127.0.0.1" ifadelerinin belgelerde kalmadığını,
yöneticinin arayacağı sabit adların (kural adı, bayraklar, kapsam adları)
belgelerde geçtiğini denetler.
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest

from okul_zili import audit_trail, firewall, remote_access, remote_panel, services

ROOT = Path(__file__).resolve().parents[1]


def read_document(name: str) -> str:
    """Belgeyi okur; satır sonu ve boşluk farkları karşılaştırmayı etkilemesin."""
    text = (ROOT / name).read_text(encoding="utf-8")
    return re.sub(r"[ \t\r\n]+", " ", text)


class RiskTextDocumentTests(unittest.TestCase):
    """KULLANIM.md'deki dokuz madde koddaki metinle AYNIDIR (K4)."""

    def setUp(self) -> None:
        self.guide = read_document("KULLANIM.md")

    def test_there_are_exactly_nine_items(self) -> None:
        self.assertEqual(9, len(remote_access.RISK_ITEMS))
        self.assertIn("Dokuz madde", remote_access.RISK_CONSENT_LABEL)

    def test_every_item_is_in_the_guide_verbatim_and_numbered(self) -> None:
        for number, item in enumerate(remote_access.RISK_ITEMS, start=1):
            with self.subTest(madde=number):
                self.assertIn(f"{number}. {item}", self.guide)

    def test_items_appear_in_the_same_order(self) -> None:
        positions = [
            self.guide.index(f"{number}. {item}")
            for number, item in enumerate(remote_access.RISK_ITEMS, start=1)
        ]
        self.assertEqual(sorted(positions), positions)

    def test_title_and_text_version_are_in_the_guide(self) -> None:
        self.assertIn(remote_access.RISK_TITLE, self.guide)
        self.assertIn(f"metin sürümü {remote_access.RISK_TEXT_VERSION}", self.guide)

    def test_guide_matches_the_text_the_dialog_shows(self) -> None:
        # Pencere ``risk_text()`` ile aynı sabitlerden beslenir; numaralı
        # satırların her biri kılavuzda da bulunmalıdır.
        numbered = [line for line in remote_access.risk_text().splitlines() if re.match(r"^\d+\. ", line)]
        self.assertEqual(len(remote_access.RISK_ITEMS), len(numbered))
        for line in numbered:
            self.assertIn(line, self.guide)


class NetworkDocumentTests(unittest.TestCase):
    """Belgeler Faz 11 gerçeğini anlatır; eski ifadeler kalmamıştır."""

    STALE_PHRASES = (
        "bu sürümde yalnız `127.0.0.1`",
        "bu sürümde yalnız 127.0.0.1",
        "Bu sürümde panel yalnız zil bilgisayarının kendisinden açılır",
        "bu sürümde başka cihazdan açılmaz",
        "Bu sürümde yalnız zil bilgisayarının kendi tarayıcısından açılır",
    )

    def test_stale_loopback_only_claims_are_gone(self) -> None:
        for name in ("CLAUDE.md", "MIMARI.md", "KULLANIM.md", "SORUN-GIDERME.md", "README.md", "SECURITY.md"):
            text = read_document(name)
            for phrase in self.STALE_PHRASES:
                with self.subTest(belge=name, ifade=phrase):
                    self.assertNotIn(phrase, text)

    def test_project_rules_state_the_network_mode_limits(self) -> None:
        rules = read_document("CLAUDE.md")
        for expected in ("varsayılan kapalı", "0.0.0.0", "TEK özel IPv4", "risk bilgilendirmesini"):
            with self.subTest(ifade=expected):
                self.assertIn(expected, rules)

    def test_scope_names_are_in_the_guide(self) -> None:
        guide = read_document("KULLANIM.md")
        for label in remote_access.SCOPE_LABELS.values():
            with self.subTest(kapsam=label):
                self.assertIn(label, guide)

    def test_guide_numbers_match_the_code(self) -> None:
        guide = read_document("KULLANIM.md")
        self.assertIn(f"En çok {remote_access.MAX_ALLOWLIST_ENTRIES} satır", guide)
        self.assertIn(f"{services.SCHOOL_HOURS_MARGIN_MINUTES} dakika", guide)
        self.assertIn(f"http://127.0.0.1:{remote_access.DEFAULT_PORT}", guide)

    def test_firewall_rule_name_is_documented_where_an_admin_looks(self) -> None:
        for name in ("KULLANIM.md", "SORUN-GIDERME.md", "SAHA-KABUL.md", "MIMARI.md"):
            with self.subTest(belge=name):
                self.assertIn(firewall.RULE_NAME, read_document(name))

    def test_command_line_flags_are_documented(self) -> None:
        for name in ("MIMARI.md", "SURUM-NOTLARI.md"):
            text = read_document(name)
            for flag in (firewall.INSTALL_FLAG, firewall.REMOVE_FLAG):
                with self.subTest(belge=name, bayrak=flag):
                    self.assertIn(flag, text)

    def test_architecture_names_the_limits_the_code_enforces(self) -> None:
        architecture = read_document("MIMARI.md")
        self.assertIn(audit_trail.FILE_NAME, architecture)
        self.assertIn(
            f"bu bilgisayar dışındaki tek adres {remote_panel.MAX_CONNECTIONS_PER_CLIENT}", architecture
        )
        self.assertIn(
            f"bu bilgisayar dışındaki adreslerin toplamı {remote_panel.MAX_NETWORK_CONNECTIONS}",
            architecture,
        )
        self.assertIn(f"Toplam {remote_panel.MAX_CONNECTIONS} eşzamanlı bağlantı", architecture)
        for code in (
            services.CODE_GATE_MUTED,
            services.CODE_GATE_EXAM,
            services.CODE_GATE_PROTECTED,
            services.CODE_GATE_HOURS,
        ):
            with self.subTest(kod=code):
                self.assertIn(code, architecture)
        # Dürüstlük: şifresiz bağlantı ve denenmemiş gerçek ağ açıkça yazılıdır.
        self.assertIn("Bağlantı şifresizdir (TLS yok)", architecture)
        self.assertIn("hiç çalıştırılmamıştır", architecture)

    def test_public_documents_declare_the_panel_and_its_default(self) -> None:
        for name in ("README.md", "SECURITY.md"):
            text = read_document(name)
            with self.subTest(belge=name):
                self.assertIn("yerel panel", text.casefold())
                self.assertIn("kapalı", text)
                self.assertIn("şifresiz", text)
                # Kamuya açık metinlerde unvan ve kurum adı geçmez.
                self.assertNotIn("müdür yardımcısı", text.casefold())
                self.assertNotIn("lisesi", text.casefold())



class WindowsAlertDocumentTests(unittest.TestCase):
    """Windows'un kendi uyarı penceresi için uygulama ve belgeler AYNI gerçeği söyler.

    "İptal" dar seçenektir ama o da bir engelleme kuralı yazar; uygulama içi not
    "dar kuralı Okul Zili kurar, her şey yolunda" güvencesi VERMEZ ve kullanıcıyı
    silme adımlarının yazılı olduğu SORUN-GIDERME maddesine yönlendirir.
    """

    def test_in_app_note_matches_the_guides(self) -> None:
        from okul_zili import panel_control

        note = panel_control.FIREWALL_WINDOWS_ALERT_NOTE
        guide = read_document("KULLANIM.md")
        troubleshooting = read_document("SORUN-GIDERME.md")
        self.assertIn("“İptal”e basın", note)
        self.assertIn("engelleme kuralı", note)
        self.assertIn("ağ paneli başka bilgisayarlardan açılmaz", note)
        self.assertIn("“Windows'un kendi kuralları”", note)
        self.assertNotIn("kendisi kurar", note)
        # Kılavuzun iki yeri (adım 8 ve Güvenlik duvarı bölümü) ve sorun giderme
        # maddesi de İptal'in engelleme kuralı yazdığını söyler.
        for text, phrase in ((guide, "**engelleme kuralı**"), (troubleshooting, "**engelleme** kuralı")):
            self.assertIn(phrase, text)
            self.assertNotIn("kendisi kurar", text)
        self.assertEqual(2, guide.count("İptal de program için bir **engelleme kuralı** yazar") + guide.count("İptal bir **engelleme kuralı** yazar"))
        self.assertIn("Windows'un kendi kuralları engelliyor", troubleshooting)
        self.assertIn("iki seçenekten dar olanı", guide)
        self.assertIn("iki seçenekten dar olanı", troubleshooting)
        # Kural uygun görünürken sayfa açılmıyorsa kart da aynı maddeye yönlendirir.
        self.assertIn("“Windows'un kendi kuralları”", panel_control.FIREWALL_OWN_RULES_HINT)

    def test_public_profile_behaviour_is_documented(self) -> None:
        from okul_zili import panel_control

        guide = read_document("KULLANIM.md")
        troubleshooting = read_document("SORUN-GIDERME.md")
        self.assertIn("ağ profili Ortak iken ağda hiç dinlemez", guide)
        self.assertIn("Okul Zili ağ panelini hiç açmaz", troubleshooting)
        self.assertIn("4. madde", panel_control.FIREWALL_PROFILE_PUBLIC)
        self.assertIn("Panel başka bilgisayardan açılmıyor", panel_control.FIREWALL_PROFILE_PUBLIC)
        self.assertIn("## Panel başka bilgisayardan açılmıyor", (ROOT / "SORUN-GIDERME.md").read_text(encoding="utf-8"))
        self.assertIn("4. **Ağ profili \"Ortak\" (Windows).**", troubleshooting)


if __name__ == "__main__":
    unittest.main()
