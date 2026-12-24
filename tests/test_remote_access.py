from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

from okul_zili import remote_access
from okul_zili.remote_access import (
    DEFAULT_PORT,
    FILE_NAME,
    MAX_ALLOWLIST_ENTRIES,
    RISK_TEXT_VERSION,
    SCOPE_LIST,
    SCOPE_LOCAL,
    SCOPE_NETWORK,
    SCOPES,
    PanelThrottle,
    PasswordRecord,
    RemoteAccessError,
    RemoteAccessRepository,
    RemoteAccessSettings,
    SessionStore,
    decide_client,
    effective_scope,
    format_allowlist,
    generate_password,
    is_guessable_password,
    is_lan_client,
    is_loopback_client,
    is_private_client,
    local_ipv4_addresses,
    local_ipv4_interfaces,
    normalize_allowlist,
    parse_allowlist,
    throttle_key,
    validate_bind_address,
    validate_password,
    validate_port,
)


GOOD_PASSWORD = "zil-odasi-2026"
WAIT = 10.0  # iş parçacığı beklemelerinde üst sınır; eşzamanlama için değil


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class RepositoryCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name)
        self.path = self.data_dir / FILE_NAME
        # Sınamalar PBKDF2'yi hızlı koşsun; üretim değeri ayrıca denetlenir.
        patcher = mock.patch.object(remote_access, "PASSWORD_ITERATIONS", 1000)
        patcher.start()
        self.addCleanup(patcher.stop)

    def repository(self) -> RemoteAccessRepository:
        return RemoteAccessRepository(self.path)

    def valid_raw(self, **changes: object) -> dict:
        repo = RemoteAccessRepository(self.data_dir / "ornek" / FILE_NAME)
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        raw = json.loads(repo.path.read_text(encoding="utf-8"))
        raw.update(changes)
        return raw

    def write_raw(self, raw: object) -> None:
        self.path.write_text(json.dumps(raw), encoding="utf-8")

    def quarantined(self) -> list[Path]:
        return sorted(self.data_dir.glob(FILE_NAME + ".bozuk-*"))


class RepositoryDefaultsTests(RepositoryCase):
    def test_production_iterations_are_strong(self) -> None:
        self.assertEqual(
            310_000,
            ast.literal_eval(
                next(
                    line.split("=", 1)[1].strip()
                    for line in Path(remote_access.__file__).read_text(encoding="utf-8").splitlines()
                    if line.startswith("PASSWORD_ITERATIONS =")
                )
            ),
        )

    def test_missing_file_means_disabled_without_note_and_creates_nothing(self) -> None:
        repo = self.repository()
        self.assertFalse(repo.panel_enabled)
        self.assertFalse(repo.settings.enabled)
        self.assertEqual(DEFAULT_PORT, repo.settings.port)
        self.assertEqual("127.0.0.1", repo.settings.bind_host)
        self.assertFalse(repo.has_password())
        self.assertIsNone(repo.recovery_note)
        self.assertFalse(self.path.exists())

    def test_for_data_dir_uses_fixed_file_name(self) -> None:
        repo = RemoteAccessRepository.for_data_dir(self.data_dir)
        self.assertEqual(self.data_dir / "uzak-erisim.json", repo.path)

    def test_round_trip_keeps_settings_and_password(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_port(9100)
        repo.set_enabled(True)
        again = self.repository()
        self.assertIsNone(again.recovery_note)
        self.assertTrue(again.panel_enabled)
        self.assertEqual(9100, again.settings.port)
        self.assertEqual("http://127.0.0.1:9100", again.panel_url)
        self.assertTrue(again.verify_password(GOOD_PASSWORD))
        self.assertFalse(again.verify_password(GOOD_PASSWORD + "x"))
        self.assertTrue(again.settings.password_changed_at)

    def test_file_schema_and_no_plaintext_password(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn(GOOD_PASSWORD, text)
        raw = json.loads(text)
        self.assertEqual(
            {
                "schema_version",
                "enabled",
                "port",
                "bind_host",
                "password",
                "password_changed_at",
                # Faz 11 (şema 2):
                "scope",
                "allowlist",
                "bind_address",
                "risk_consent",
            },
            set(raw),
        )
        self.assertEqual(2, raw["schema_version"])
        self.assertEqual({"version", "accepted_at"}, set(raw["risk_consent"]))
        self.assertIs(False, raw["enabled"])
        self.assertEqual({"salt", "password_hash", "iterations"}, set(raw["password"]))
        self.assertEqual(32, len(raw["password"]["salt"]))
        self.assertEqual(64, len(raw["password"]["password_hash"]))

    def test_same_password_gets_fresh_salt(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        first = repo.settings.password
        repo.set_password(GOOD_PASSWORD)
        self.assertNotEqual(first.salt, repo.settings.password.salt)
        self.assertNotEqual(first.password_hash, repo.settings.password.password_hash)

    def test_enable_requires_password(self) -> None:
        repo = self.repository()
        with self.assertRaises(ValueError):
            repo.set_enabled(True)
        self.assertFalse(repo.panel_enabled)
        self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError):
            repo.set_enabled("evet")  # type: ignore[arg-type]

    def test_set_enabled_is_explicit_target_state(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        repo.set_enabled(True)
        self.assertTrue(repo.panel_enabled)
        repo.set_enabled(False)
        repo.set_enabled(False)
        self.assertFalse(self.repository().panel_enabled)

    def test_clear_password_disables_panel(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        repo.clear_password()
        again = self.repository()
        self.assertFalse(again.panel_enabled)
        self.assertFalse(again.has_password())
        self.assertFalse(again.verify_password(GOOD_PASSWORD))
        self.assertIsNone(again.recovery_note)

    def test_port_validation(self) -> None:
        repo = self.repository()
        for bad in (0, 80, 1023, 65536, -1, True, 8765.0, "8765", None, float("inf")):
            with self.subTest(port=bad):
                with self.assertRaises(ValueError):
                    repo.set_port(bad)  # type: ignore[arg-type]
        self.assertEqual(1024, validate_port(1024))
        self.assertEqual(65535, validate_port(65535))
        self.assertFalse(self.path.exists())

    def test_failed_write_keeps_memory_state_and_raises(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        before = repo.settings
        with mock.patch.object(remote_access, "_atomic_write_text", side_effect=OSError("disk dolu")):
            with self.assertRaises(RemoteAccessError):
                repo.set_enabled(True)
            with self.assertRaises(RemoteAccessError):
                repo.set_password("baska-parola-99")
        self.assertEqual(before, repo.settings)
        self.assertFalse(repo.panel_enabled)
        self.assertTrue(repo.verify_password(GOOD_PASSWORD))

    def test_no_temporary_files_left_behind(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        self.assertEqual([FILE_NAME], sorted(item.name for item in self.data_dir.iterdir()))

    @unittest.skipIf(os.name == "nt", "POSIX dosya izinleri")
    def test_file_mode_is_owner_only(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        self.assertEqual(0o600, self.path.stat().st_mode & 0o777)

    def test_concurrent_writers_keep_file_valid(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        errors: list[BaseException] = []
        start = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                start.wait(WAIT)
                for step in range(10):
                    repo.set_port(2000 + index * 100 + step)
                    repo.set_enabled(step % 2 == 0)
            except BaseException as exc:  # noqa: BLE001 - sınama toplar
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual([], errors)
        again = self.repository()
        self.assertIsNone(again.recovery_note)
        self.assertEqual(repo.settings, again.settings)
        self.assertTrue(again.verify_password(GOOD_PASSWORD))
        self.assertEqual([FILE_NAME], sorted(item.name for item in self.data_dir.iterdir()))


class RepositoryFailClosedTests(RepositoryCase):
    def assert_quarantined_and_disabled(self, repo: RemoteAccessRepository) -> None:
        self.assertFalse(repo.panel_enabled)
        self.assertFalse(repo.settings.enabled)
        self.assertFalse(repo.has_password())
        self.assertFalse(repo.verify_password(GOOD_PASSWORD))
        self.assertIsNotNone(repo.recovery_note)
        self.assertIn("panel kapalı", repo.recovery_note or "")
        self.assertEqual(1, len(self.quarantined()))
        # Dosya kenara TAŞINIR: sonraki açılışlarda yeni kopya birikmez.
        self.assertFalse(self.path.exists())

    def test_corrupt_json_is_quarantined(self) -> None:
        self.path.write_text("{ bozuk", encoding="utf-8")
        repo = self.repository()
        self.assert_quarantined_and_disabled(repo)
        self.assertEqual("{ bozuk", self.quarantined()[0].read_text(encoding="utf-8"))
        again = self.repository()
        self.assertIsNone(again.recovery_note)
        self.assertFalse(again.panel_enabled)
        self.assertEqual(1, len(self.quarantined()))

    def test_binary_garbage_and_empty_file(self) -> None:
        for payload in (b"", b"\xff\xfe\x00\x01", b"null", b"[]", b'"metin"', b"42"):
            with self.subTest(payload=payload):
                for old in self.quarantined():
                    old.unlink()
                self.path.write_bytes(payload)
                self.assert_quarantined_and_disabled(self.repository())

    def test_oversized_file_is_rejected_unread(self) -> None:
        self.path.write_bytes(b" " * (remote_access.MAX_FILE_BYTES + 1))
        self.assert_quarantined_and_disabled(self.repository())

    def test_deeply_nested_json_does_not_crash(self) -> None:
        self.path.write_text("[" * 100_000, encoding="utf-8")
        self.assert_quarantined_and_disabled(self.repository())

    def test_unknown_schema_versions(self) -> None:
        # 1 ve 2 desteklenir (bkz. SchemaMigrationTests); geri kalan her değer karantinadır.
        for version in (0, 3, 99, "1", "2", 1.0, 2.0, True, None, -1):
            with self.subTest(version=version):
                for old in self.quarantined():
                    old.unlink()
                self.write_raw(self.valid_raw(schema_version=version))
                self.assert_quarantined_and_disabled(self.repository())

    def test_missing_fields(self) -> None:
        for field in ("schema_version", "enabled", "port", "bind_host", "password", "password_changed_at"):
            with self.subTest(field=field):
                for old in self.quarantined():
                    old.unlink()
                raw = self.valid_raw()
                del raw[field]
                self.write_raw(raw)
                self.assert_quarantined_and_disabled(self.repository())
        for field in ("salt", "password_hash", "iterations"):
            with self.subTest(password_field=field):
                for old in self.quarantined():
                    old.unlink()
                raw = self.valid_raw()
                del raw["password"][field]
                self.write_raw(raw)
                self.assert_quarantined_and_disabled(self.repository())

    def test_wrong_types_and_ranges(self) -> None:
        cases: list[dict] = [
            {"enabled": 1},
            {"enabled": "true"},
            {"enabled": None},
            {"port": 80},
            {"port": 1023},
            {"port": 65536},
            {"port": -8765},
            {"port": "8765"},
            {"port": 8765.0},
            {"port": True},
            {"port": None},
            {"bind_host": 127},
            {"bind_host": None},
            {"password": []},
            {"password": "x"},
            {"password_changed_at": 5},
            {"password_changed_at": "dün"},
            {"password_changed_at": "2" * 41},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                for old in self.quarantined():
                    old.unlink()
                self.write_raw(self.valid_raw(**changes))
                self.assert_quarantined_and_disabled(self.repository())

    def test_invalid_password_records(self) -> None:
        good = self.valid_raw()["password"]
        cases = [
            {**good, "salt": "zz" * 16},
            {**good, "salt": ""},
            {**good, "password_hash": ""},
            {**good, "password_hash": "ab"},
            {**good, "password_hash": "ş" * 64},
            {**good, "salt": 5},
            {**good, "iterations": 0},
            {**good, "iterations": -1},
            {**good, "iterations": remote_access.MAX_PASSWORD_ITERATIONS + 1},
            {**good, "iterations": "1000"},
            {**good, "iterations": 1000.5},
            {**good, "iterations": True},
        ]
        for record in cases:
            with self.subTest(record=record):
                for old in self.quarantined():
                    old.unlink()
                self.write_raw(self.valid_raw(password=record))
                self.assert_quarantined_and_disabled(self.repository())

    def test_infinity_and_nan_numbers(self) -> None:
        template = json.dumps(self.valid_raw())
        port_text = f'"port": {DEFAULT_PORT}'
        self.assertIn(port_text, template)
        for literal in ("Infinity", "-Infinity", "NaN", "1e999", "1e5"):
            with self.subTest(literal=literal):
                for old in self.quarantined():
                    old.unlink()
                self.path.write_text(
                    template.replace(port_text, f'"port": {literal}'), encoding="utf-8"
                )
                self.assert_quarantined_and_disabled(self.repository())
        for literal in ("Infinity", "1e999"):
            with self.subTest(iterations=literal):
                for old in self.quarantined():
                    old.unlink()
                self.path.write_text(
                    template.replace('"iterations": 1000', f'"iterations": {literal}'),
                    encoding="utf-8",
                )
                self.assert_quarantined_and_disabled(self.repository())
        # İlgisiz bir alanda bile sayı olmayan sabit dosyayı geçersiz kılar.
        for old in self.quarantined():
            old.unlink()
        self.path.write_text(template[:-1] + ', "ek": NaN}', encoding="utf-8")
        self.assert_quarantined_and_disabled(self.repository())

    def test_non_loopback_bind_host_loads_disabled_but_keeps_password(self) -> None:
        for host in ("0.0.0.0", "192.168.1.20", "localhost", "", "::1", "127.0.0.2", " 127.0.0.1"):
            with self.subTest(host=host):
                self.write_raw(self.valid_raw(bind_host=host))
                repo = self.repository()
                self.assertFalse(repo.panel_enabled)
                self.assertFalse(repo.settings.enabled)
                self.assertEqual("127.0.0.1", repo.settings.bind_host)
                self.assertIsNotNone(repo.recovery_note)
                self.assertTrue(repo.verify_password(GOOD_PASSWORD))
                self.assertEqual([], self.quarantined())
                self.assertTrue(self.path.exists())
        # Yönetici yeniden etkinleştirince dosya temiz yazılır, not kalkar.
        repo.set_enabled(True)
        again = self.repository()
        self.assertTrue(again.panel_enabled)
        self.assertIsNone(again.recovery_note)

    def test_enabled_without_password_loads_disabled(self) -> None:
        raw = self.valid_raw(password={"salt": "", "password_hash": "", "iterations": 1000})
        self.write_raw(raw)
        repo = self.repository()
        self.assertFalse(repo.panel_enabled)
        self.assertFalse(repo.settings.enabled)
        self.assertIsNotNone(repo.recovery_note)

    def test_valid_file_with_bom_and_unknown_keys_loads(self) -> None:
        raw = self.valid_raw(gelecek_alan={"x": 1})
        self.path.write_bytes(b"\xef\xbb\xbf" + json.dumps(raw).encode("utf-8"))
        repo = self.repository()
        self.assertIsNone(repo.recovery_note)
        self.assertTrue(repo.panel_enabled)

    def test_unreadable_path_never_raises(self) -> None:
        self.path.mkdir()  # dosya yerine dizin: okuma OSError verir
        repo = self.repository()
        self.assertFalse(repo.panel_enabled)
        self.assertIsNotNone(repo.recovery_note)

    def test_recovery_note_never_contains_file_content(self) -> None:
        self.path.write_text('{"schema_version": "gizli-parola-12345"}', encoding="utf-8")
        repo = self.repository()
        self.assertIsNotNone(repo.recovery_note)
        self.assertNotIn("gizli", repo.recovery_note or "")
        self.path.write_text('{"gizli-parola-12345": tamamen bozuk', encoding="utf-8")
        repo = self.repository()
        self.assertNotIn("gizli-parola-12345", repo.recovery_note or "")

    def test_reload_after_external_corruption_closes_panel(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        self.path.write_text("bozuldu", encoding="utf-8")
        repo.load()
        self.assertFalse(repo.panel_enabled)
        self.assertFalse(repo.verify_password(GOOD_PASSWORD))


class PasswordPolicyTests(RepositoryCase):
    def test_length_limits(self) -> None:
        for bad in ("", "kisa", "dokuz-kar", "a1" * 65):
            with self.subTest(length=len(bad)):
                with self.assertRaises(ValueError):
                    validate_password(bad)
        self.assertEqual("on-karakte", validate_password("on-karakte"))
        # tam 128 karakter (yinelenen birim olmayan, tahmin edilmesi zor)
        longest = "".join(f"k{index}-x" for index in range(40))[:128]
        self.assertEqual(128, len(longest))
        validate_password(longest)

    def test_guessable_passwords_are_rejected(self) -> None:
        # Uzunluk ve "yalnız rakam olmasın" kuralından geçen ama çevrim içi
        # tahminde ilk denenecek parolalar.
        for bad in (
            "1234567890a",
            "qwertyuiop",
            "QWERTYUIOP",
            "parolaparola",
            "password123",
            "Password2026!",
            "okulzili2026",
            "OkulZili-2026",
            "aaaaaaabcd",
            "1234 567890",
            "asdfghjkl1",
            "şifreşifre1",
            "ŞİFRE-12345",
            "0987654321x",
            "abcdefghij1",
            "admin123456",
            "kedi7kedi7",
            "fgğıodrnhp",
            # Sütun/çapraz klavye yürüyüşleri ve üçlü parçalar.
            "1q2w3e4r5t",
            "1qaz2wsx3edc",
            "zaq12wsx!!",
            "Zaq1Xsw2Cde3",
            "asd123qwe456",
            "qwe123asd!",
            # Harf yerine rakam/simge.
            "P@ssw0rd123",
            "p@rola12345",
            "$ifre2026!!",
            "0kulZ1l1-2026",
            # Parola içinde yinelenen parça.
            "abcabcabcd",
            "mor4mor4mor4z",
        ):
            with self.subTest(parola=bad):
                self.assertTrue(is_guessable_password(bad))
                with self.assertRaises(ValueError) as caught:
                    validate_password(bad)
                self.assertIn("kolay tahmin", str(caught.exception))
                self.assertNotIn(bad, str(caught.exception))

    def test_ordinary_passphrases_are_accepted(self) -> None:
        for good in (
            GOOD_PASSWORD,
            "mavi-kalem-defter-42",
            "dogru-parola-2026",
            "Çığlık-şöför-2026",
            "on-karakte",
            "ortada bosluk olur",
            "benim zilim cok guzel",
        ):
            with self.subTest(parola=good):
                self.assertFalse(is_guessable_password(good))
                validate_password(good)
        for _ in range(50):
            self.assertFalse(is_guessable_password(generate_password()))

    def test_context_words_from_school_name_are_rejected(self) -> None:
        school = ("Yıldıztepe Anadolu Lisesi",)
        for bad in ("yildiztepe2026", "YILDIZTEPE-1923", "anadolulisesi1", "yıldıztepeanadolu1"):
            with self.subTest(parola=bad):
                # Okul adı bilinmeden kabul edilen parola, bağlamla reddedilir.
                validate_password(bad)
                with self.assertRaises(ValueError):
                    validate_password(bad, context_words=school)
        validate_password("yildiztepe-kedi-7", context_words=school)
        # Kısa sözcükler (dört karakterden az) ve metin olmayan girdi yok sayılır.
        validate_password("mavi-kalem-defter-42", context_words=("Ata İlk", None, 5))  # type: ignore[arg-type]

    def test_repository_passes_context_words(self) -> None:
        repo = self.repository()
        with self.assertRaises(ValueError):
            repo.set_password("yildiztepe2026", context_words=("Yıldıztepe Anadolu Lisesi",))
        self.assertFalse(repo.has_password())

    def test_all_digits_rejected(self) -> None:
        for bad in ("1234567890", "000000000000", "١٢٣٤٥٦٧٨٩٠١٢"):
            with self.subTest(password=bad):
                with self.assertRaises(ValueError):
                    validate_password(bad)

    def test_control_characters_and_edges_rejected(self) -> None:
        for bad in (
            "satir\nsonu-123",
            "sekme\tli-parola",
            "bos\x00bayt-12345",
            " bastan-bosluk1",
            "sondan-bosluk1 ",
            "gorunmez​bosluk1",
            "aaaaaaaaaaaa",
            "ababababababab",
            "\ud800yalniz-vekil-1",
        ):
            with self.subTest(password=repr(bad)):
                with self.assertRaises(ValueError):
                    validate_password(bad)
        validate_password("ortada bosluk olur")
        validate_password("Çığlık-şöför-2026")

    def test_non_string_rejected(self) -> None:
        for bad in (None, 1234567890123, b"bayt-parola-12", ["a"] * 12):
            with self.subTest(value=type(bad).__name__):
                with self.assertRaises(ValueError):
                    validate_password(bad)

    def test_local_pin_predicate(self) -> None:
        seen: list[str] = []

        def is_pin(value: str) -> bool:
            seen.append(value)
            return value == "ayni-pin-gibi-1"

        with self.assertRaises(ValueError):
            validate_password("ayni-pin-gibi-1", is_pin)
        validate_password("farkli-parola-1", is_pin)
        self.assertIn("farkli-parola-1", seen)

        def broken(_value: str) -> bool:
            raise RuntimeError("profil okunamadı")

        with self.assertRaises(ValueError):
            validate_password("farkli-parola-1", broken)

    def test_error_messages_never_echo_password(self) -> None:
        secret = "aaaaaaaaaaaa"
        with self.assertRaises(ValueError) as caught:
            validate_password(secret)
        self.assertNotIn(secret, str(caught.exception))

    def test_rejected_password_is_not_saved(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        with self.assertRaises(ValueError):
            repo.set_password("1234567890")
        with self.assertRaises(ValueError):
            repo.set_password("yeni-parola-77", lambda _value: True)
        self.assertTrue(repo.verify_password(GOOD_PASSWORD))
        self.assertFalse(repo.verify_password("yeni-parola-77"))

    def test_unicode_normalisation_is_applied_on_both_sides(self) -> None:
        composed = "şöför-parolasi"  # şöför…
        decomposed = "şöför-parolasi"
        repo = self.repository()
        repo.set_password(decomposed)
        self.assertTrue(repo.verify_password(composed))
        self.assertTrue(repo.verify_password(decomposed))

    def test_generate_password_shape_and_policy(self) -> None:
        seen = set()
        for _ in range(200):
            password = generate_password()
            seen.add(password)
            groups = password.split("-")
            self.assertEqual(4, len(groups))
            self.assertTrue(all(len(group) == 4 for group in groups))
            self.assertFalse(set(password) & set("0o1liIO"))
            self.assertTrue(set(password) <= set("abcdefghjkmnpqrstuvwxyz23456789-"))
            validate_password(password)
        self.assertEqual(200, len(seen))

    def test_generated_password_can_be_saved_and_verified(self) -> None:
        repo = self.repository()
        password = generate_password()
        repo.set_password(password, lambda _value: False)
        self.assertTrue(repo.verify_password(password))


class VerifyPasswordTests(RepositoryCase):
    def test_never_raises_on_hostile_input(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        for value in (None, 5, b"x", "", "x" * 10_000, "\ud800", ["a"], object()):
            with self.subTest(value=type(value).__name__):
                self.assertFalse(repo.verify_password(value))

    def test_overlong_input_is_not_hashed(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        with mock.patch.object(remote_access.hashlib, "pbkdf2_hmac") as hashed:
            self.assertFalse(repo.verify_password("x" * 129))
        hashed.assert_not_called()

    def test_dummy_hash_runs_when_no_password_set(self) -> None:
        repo = self.repository()
        real = remote_access.hashlib.pbkdf2_hmac
        with mock.patch.object(remote_access.hashlib, "pbkdf2_hmac", side_effect=real) as hashed:
            self.assertFalse(repo.verify_password(GOOD_PASSWORD))
        self.assertEqual(1, hashed.call_count)
        self.assertEqual(remote_access.PASSWORD_ITERATIONS, hashed.call_args.args[3])

    def test_comparison_is_constant_time(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        real = remote_access.hmac.compare_digest
        with mock.patch.object(remote_access.hmac, "compare_digest", side_effect=real) as compare:
            self.assertTrue(repo.verify_password(GOOD_PASSWORD))
        self.assertEqual(1, compare.call_count)

    def test_tampered_in_memory_record_is_refused(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        for record in (
            PasswordRecord("zz", "yy", 1000),
            PasswordRecord("ab" * 16, "ş" * 64, 1000),
            PasswordRecord("ab" * 16, "cd" * 32, 0),
            PasswordRecord("ab" * 16, "cd" * 32, 10**12),
        ):
            with self.subTest(record=record):
                repo._settings = remote_access.replace(repo.settings, password=record)
                self.assertFalse(repo.verify_password(GOOD_PASSWORD))

    def test_verify_does_not_touch_disk_or_local_throttle_file(self) -> None:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        before = sorted(item.name for item in self.data_dir.iterdir())
        stamp = self.path.stat().st_mtime_ns
        repo.verify_password("yanlis-parola-1")
        throttle = PanelThrottle(clock=FakeClock())
        for _ in range(8):
            throttle.attempt("127.0.0.1", lambda: repo.verify_password("yanlis-parola-1"))
        self.assertEqual(before, sorted(item.name for item in self.data_dir.iterdir()))
        self.assertEqual(stamp, self.path.stat().st_mtime_ns)
        self.assertFalse((self.data_dir / "giris-denemeleri.json").exists())


class PanelThrottleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.throttle = PanelThrottle(clock=self.clock, verify_wait_seconds=WAIT)
        self.calls = 0

    def wrong(self) -> bool:
        self.calls += 1
        return False

    def right(self) -> bool:
        self.calls += 1
        return True

    def test_five_free_failures_then_exponential_backoff(self) -> None:
        for index in range(4):
            result = self.throttle.attempt("10.0.0.5", self.wrong)
            self.assertEqual(("hatali", 0), (result.code, result.wait_seconds), index)
            self.clock.advance(20)
        result = self.throttle.attempt("10.0.0.5", self.wrong)
        self.assertEqual(("hatali", 2), (result.code, result.wait_seconds))
        self.assertFalse(result.ok)
        self.assertEqual(5, self.calls)
        blocked = self.throttle.attempt("10.0.0.5", self.right)
        self.assertEqual(("bekle", 2), (blocked.code, blocked.wait_seconds))
        self.assertEqual(5, self.calls)  # bekleme sürerken parola hiç denenmez
        expected = [4, 8, 16, 32, 64, 128, 256, 300, 300]
        for delay in expected:
            self.clock.advance(self.throttle.wait_seconds("10.0.0.5"))
            self.assertEqual(0, self.throttle.wait_seconds("10.0.0.5"))
            self.clock.advance(61)  # genel pencereyi doldurmamak için
            result = self.throttle.attempt("10.0.0.5", self.wrong)
            self.assertEqual(("hatali", delay), (result.code, result.wait_seconds))

    def test_wait_counts_down_with_monotonic_clock(self) -> None:
        for _ in range(5):
            self.throttle.attempt("10.0.0.5", self.wrong)
            self.clock.advance(20)
        self.clock.advance(100)
        for _ in range(3):
            self.throttle.attempt("10.0.0.5", self.wrong)
            self.clock.advance(100)
        self.throttle.attempt("10.0.0.5", self.wrong)  # 9. hata: 32 sn
        self.assertEqual(32, self.throttle.wait_seconds("10.0.0.5"))
        self.clock.advance(10.5)
        self.assertEqual(22, self.throttle.wait_seconds("10.0.0.5"))
        self.clock.advance(21.5)
        self.assertEqual(0, self.throttle.wait_seconds("10.0.0.5"))

    def test_success_resets_only_that_client(self) -> None:
        for _ in range(4):
            self.throttle.attempt("10.0.0.5", self.wrong)
            self.throttle.attempt("10.0.0.6", self.wrong)
            self.clock.advance(30)
        self.assertTrue(self.throttle.attempt("10.0.0.5", self.right).ok)
        self.clock.advance(61)
        for _ in range(4):
            self.assertEqual(0, self.throttle.attempt("10.0.0.5", self.wrong).wait_seconds)
            self.clock.advance(30)
        self.assertEqual(2, self.throttle.attempt("10.0.0.6", self.wrong).wait_seconds)

    def test_clients_are_independent(self) -> None:
        for _ in range(5):
            self.throttle.attempt("10.0.0.5", self.wrong)
            self.clock.advance(15)
        self.clock.advance(-14)
        self.assertEqual("bekle", self.throttle.attempt("10.0.0.5", self.right).code)
        self.assertTrue(self.throttle.attempt("10.0.0.6", self.right).ok)
        self.assertEqual(0, self.throttle.wait_seconds("192.168.1.1"))

    def test_single_address_never_reaches_global_limit_but_raises_client_alarm(self) -> None:
        # Faz 10'da her istemci tek anahtardır: üstel bekleme 60 sn içinde
        # 10'dan çok hataya izin vermez, kısa pencereli genel kilit hiç
        # tetiklenmez. Süren deneme önce adres başı uyarıyla, 20. hatadan
        # sonra 24 saatlik sınırla görünür olur.
        first = remote_access.CLIENT_ALARM_FAILURES
        step = remote_access.CLIENT_ALARM_REPEAT
        failures = 0
        alarm_points: list[int] = []
        for _ in range(40_000):  # 0,5 sn adımla ~5,5 saat
            result = self.throttle.attempt("127.0.0.1", self.wrong)
            if result.code == "hatali":
                failures += 1
                if self.throttle.take_client_alarm():
                    alarm_points.append(failures)
            self.clock.advance(0.5)
        self.assertGreater(failures, first + step)
        self.assertEqual(0, self.throttle.global_trip_count)
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertEqual(
            failures - remote_access.SUSTAINED_FAILURE_LIMIT + 1,
            self.throttle.sustained_trip_count,
        )
        # 5,5 saatte en çok: 20 hata + saatte 12 (her hata 300 sn kilitler).
        self.assertLessEqual(failures, remote_access.SUSTAINED_FAILURE_LIMIT + 6 * 12)
        self.assertGreaterEqual(len(alarm_points), 2)
        self.assertEqual(
            [first + index * step for index in range(len(alarm_points))], alarm_points
        )

    def test_client_alarm_is_raised_once_at_the_threshold(self) -> None:
        for index in range(remote_access.CLIENT_ALARM_FAILURES - 1):
            self.assertEqual("hatali", self.throttle.attempt("127.0.0.1", self.wrong).code, index)
            self.clock.advance(remote_access.PANEL_DELAY_CAP_SECONDS)
            self.assertFalse(self.throttle.take_client_alarm())
        self.assertEqual("hatali", self.throttle.attempt("127.0.0.1", self.wrong).code)
        self.assertTrue(self.throttle.take_client_alarm())
        self.assertFalse(self.throttle.take_client_alarm())
        self.assertFalse(self.throttle.take_global_alarm())
        # Reddedilen (parolası denenmeyen) istekler uyarıyı yinelemez.
        for _ in range(30):
            self.assertEqual("bekle", self.throttle.attempt("127.0.0.1", self.wrong).code)
        self.assertFalse(self.throttle.take_client_alarm())

    def test_success_before_threshold_prevents_client_alarm(self) -> None:
        for _ in range(remote_access.CLIENT_ALARM_FAILURES - 1):
            self.throttle.attempt("127.0.0.1", self.wrong)
            self.clock.advance(remote_access.PANEL_DELAY_CAP_SECONDS)
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)
        for _ in range(remote_access.CLIENT_ALARM_FAILURES - 1):
            self.throttle.attempt("127.0.0.1", self.wrong)
            self.clock.advance(remote_access.PANEL_DELAY_CAP_SECONDS)
        self.assertFalse(self.throttle.take_client_alarm())

    def test_reset_clears_client_alarm_and_backoff(self) -> None:
        for _ in range(remote_access.CLIENT_ALARM_FAILURES):
            self.throttle.attempt("127.0.0.1", self.wrong)
            self.clock.advance(remote_access.PANEL_DELAY_CAP_SECONDS)
        self.throttle.attempt("127.0.0.1", self.wrong)
        self.assertGreater(self.throttle.wait_seconds("127.0.0.1"), 0)
        self.throttle.reset()
        self.assertFalse(self.throttle.take_client_alarm())
        self.assertEqual(0, self.throttle.wait_seconds("127.0.0.1"))
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)

    def test_client_counter_is_forgotten_after_an_hour(self) -> None:
        for _ in range(4):
            self.throttle.attempt("10.0.0.5", self.wrong)
            self.clock.advance(30)
        self.clock.advance(remote_access.CLIENT_FORGET_SECONDS)
        result = self.throttle.attempt("10.0.0.5", self.wrong)
        self.assertEqual(0, result.wait_seconds)

    def test_global_limit_locks_everyone_and_raises_alarm_once(self) -> None:
        self.assertFalse(self.throttle.take_global_alarm())
        for index in range(10):
            self.assertEqual("hatali", self.throttle.attempt(f"10.0.1.{index}", self.wrong).code)
            self.clock.advance(1)
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertEqual("hatali", self.throttle.attempt("10.0.1.200", self.wrong).code)  # 11.
        self.assertEqual(300, self.throttle.global_lockout_remaining)
        self.assertEqual(11, self.calls)
        # Doğru parola bile, hiç hata yapmamış adresten bile reddedilir.
        locked = self.throttle.attempt("192.168.5.5", self.right)
        self.assertEqual(("kilitli", 300), (locked.code, locked.wait_seconds))
        self.assertFalse(locked.ok)
        self.assertEqual(11, self.calls)
        self.assertEqual(300, self.throttle.wait_seconds("192.168.5.5"))
        self.assertTrue(self.throttle.take_global_alarm())
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertEqual(1, self.throttle.global_trip_count)
        self.clock.advance(299)
        self.assertEqual("kilitli", self.throttle.attempt("192.168.5.5", self.right).code)
        self.clock.advance(1)
        self.assertTrue(self.throttle.attempt("192.168.5.5", self.right).ok)
        self.assertEqual(0, self.throttle.global_lockout_remaining)

    def test_global_window_slides(self) -> None:
        # Dakikada 10 hata kısa pencere sınırının içindedir; 61 sn aralıkla
        # kilitlenmez (24 saatlik sınır bu sınamada devre dışı).
        patcher = mock.patch.object(remote_access, "SUSTAINED_FAILURE_LIMIT", 10**9)
        patcher.start()
        self.addCleanup(patcher.stop)
        for round_index in range(3):
            for index in range(10):
                self.throttle.attempt(f"10.{round_index}.2.{index}", self.wrong)
            self.clock.advance(61)
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertFalse(self.throttle.take_global_alarm())

    def test_refused_attempts_do_not_feed_global_counter(self) -> None:
        for _ in range(5):
            self.throttle.attempt("10.0.0.5", self.wrong)
        for _ in range(50):
            self.assertEqual("bekle", self.throttle.attempt("10.0.0.5", self.wrong).code)
        self.assertEqual(5, self.calls)
        self.assertEqual(0, self.throttle.global_lockout_remaining)

    def test_second_trip_raises_alarm_again(self) -> None:
        patcher = mock.patch.object(remote_access, "SUSTAINED_FAILURE_LIMIT", 10**9)
        patcher.start()
        self.addCleanup(patcher.stop)
        for index in range(11):
            self.throttle.attempt(f"10.0.1.{index}", self.wrong)
        self.assertTrue(self.throttle.take_global_alarm())
        self.clock.advance(300)
        for index in range(11):
            self.throttle.attempt(f"10.0.2.{index}", self.wrong)
        self.assertTrue(self.throttle.take_global_alarm())
        self.assertEqual(2, self.throttle.global_trip_count)

    def test_tracked_clients_are_bounded(self) -> None:
        with mock.patch.object(remote_access, "GLOBAL_FAILURE_LIMIT", 10**9), mock.patch.object(
            remote_access, "SUSTAINED_FAILURE_LIMIT", 10**9
        ):
            for index in range(remote_access.MAX_TRACKED_CLIENTS + 50):
                self.throttle.attempt(f"istemci-{index}", self.wrong)
                self.clock.advance(0.01)
        self.assertEqual(remote_access.MAX_TRACKED_CLIENTS, len(self.throttle._clients))

    def test_loopback_addresses_share_one_throttle_key(self) -> None:
        for address in ("127.0.0.1", "127.0.0.2", "127.9.8.7", "127.255.255.254", "::ffff:127.0.0.1"):
            self.assertEqual(remote_access.LOCAL_CLIENT_KEY, throttle_key(address), address)
        for address in ("10.0.0.5", "192.168.1.20", "::1", "128.0.0.1", "", "yerel-degil"):
            self.assertEqual(address, throttle_key(address), address)
        # Sayaç ortak: beş ayrı geri döngü adresinden beş hata, altıncı adresi bekletir.
        for index in range(5):
            self.assertEqual("hatali", self.throttle.attempt(f"127.0.7.{index + 1}", self.wrong).code)
        self.assertEqual("bekle", self.throttle.attempt("127.44.0.9", self.right).code)
        self.assertEqual(2, self.throttle.wait_seconds("127.0.0.1"))
        self.assertEqual(1, len(self.throttle._clients))
        # Başarılı giriş de ortak anahtarı sıfırlar.
        self.clock.advance(2)
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)
        self.assertEqual(0, self.throttle.wait_seconds("127.200.1.1"))

    def _rotate(self, prefix: str, attempts: int = 150, pace: float = 6.1) -> list[str]:
        """Saldırı benzetimi: her adresten 5 deneme, ``pace`` saniyede bir istek."""
        codes: list[str] = []
        for index in range(attempts):
            address = f"{prefix}.{index // 5 // 250}.{index // 5 % 250 + 1}"
            codes.append(self.throttle.attempt(address, self.wrong).code)
            self.clock.advance(pace)
        return codes

    def test_rotating_loopback_addresses_at_slow_pace_gain_nothing(self) -> None:
        # Final denetim bulgusu: 127.0.0.0/8 içinde adres döndürüp 6,1 sn
        # tempoyla 150 denemenin 150'si de parolayı sınayabiliyordu (uyarısız).
        codes = self._rotate("127.3")
        single = PanelThrottle(clock=FakeClock(), verify_wait_seconds=WAIT)
        clock = single._clock
        expected = 0
        for _ in range(150):
            expected += single.attempt("127.0.0.1", lambda: False).code == "hatali"
            clock.advance(6.1)  # type: ignore[attr-defined]
        # Döndürme tek adresten denemeyle AYNI sonucu verir.
        self.assertEqual(expected, codes.count("hatali"))
        self.assertEqual(self.calls, codes.count("hatali"))
        self.assertLess(self.calls, remote_access.SUSTAINED_FAILURE_LIMIT)
        self.assertGreater(codes.count("bekle"), 100)
        self.assertTrue(self.throttle.take_client_alarm())

    def test_rotating_other_addresses_at_slow_pace_trips_the_sustained_limit(self) -> None:
        # Adresler ayrı anahtar olsa da (Faz 11) 60 sn / 10 hata penceresinin
        # altında kalan tempo 24 saatlik sınıra takılır: 915 sn'de 150 değil,
        # 20 + (kilit başına bir) deneme.
        codes = self._rotate("10.9")
        self.assertFalse(self.throttle.take_global_alarm())  # kısa pencere hiç dolmadı
        self.assertFalse(self.throttle.take_client_alarm())
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertFalse(self.throttle.take_sustained_alarm())
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        self.assertEqual(["hatali"] * limit, codes[:limit])
        self.assertEqual("kilitli", codes[limit])
        elapsed_after_limit = (150 - limit) * 6.1
        allowed = limit + int(elapsed_after_limit // remote_access.GLOBAL_LOCKOUT_SECONDS)
        self.assertLessEqual(self.calls, allowed)
        self.assertEqual(self.calls, codes.count("hatali"))
        self.assertEqual(150 - self.calls, codes.count("kilitli"))
        # Doğru parola da kilit süresince reddedilir; kilit bitince kabul edilir.
        self.assertGreater(self.throttle.global_lockout_remaining, 0)
        self.assertEqual("kilitli", self.throttle.attempt("192.168.1.9", self.right).code)
        self.clock.advance(remote_access.GLOBAL_LOCKOUT_SECONDS)
        self.assertTrue(self.throttle.attempt("192.168.1.9", self.right).ok)

    def test_sustained_counter_survives_successful_logins(self) -> None:
        # Meşru kullanıcının her başarılı girişi adres sayacını sıfırlar; araya
        # sıkışan denemeler uzun pencerede birikmeye devam eder.
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        failures = 0
        while failures < limit - 1:
            for _ in range(4):
                if failures < limit - 1:
                    self.assertEqual("hatali", self.throttle.attempt("127.0.0.1", self.wrong).code)
                    failures += 1
                    self.clock.advance(61)
            self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)
            self.clock.advance(61)
        self.assertFalse(self.throttle.take_client_alarm())  # art arda 8'e hiç ulaşılmadı
        self.assertFalse(self.throttle.take_sustained_alarm())
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertEqual("hatali", self.throttle.attempt("127.0.0.1", self.wrong).code)  # 20.
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertEqual(1, self.throttle.sustained_trip_count)
        # Faz 11: bu bilgisayarın 24 saatlik sınırı YALNIZ bu bilgisayarı kilitler;
        # ağ kilidi kurulmaz.
        self.assertEqual(remote_access.GLOBAL_LOCKOUT_SECONDS, self.throttle.wait_seconds("127.0.0.1"))
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertEqual("kilitli", self.throttle.attempt("127.0.0.1", self.right).code)
        self.assertEqual(0, self.throttle.global_trip_count)

    def test_sustained_alarm_repeats_while_failures_continue(self) -> None:
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        repeat = remote_access.SUSTAINED_ALARM_REPEAT
        alarms: list[int] = []
        for number in range(1, limit + 2 * repeat + 1):
            self.assertEqual("hatali", self.throttle.attempt(f"10.4.0.{number}", self.wrong).code)
            if self.throttle.take_sustained_alarm():
                alarms.append(number)
            self.clock.advance(remote_access.GLOBAL_LOCKOUT_SECONDS)
        self.assertEqual([limit, limit + repeat, limit + 2 * repeat], alarms)

    def test_sustained_window_forgets_failures_after_a_day(self) -> None:
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        for index in range(limit - 1):
            self.throttle.attempt(f"10.5.0.{index}", self.wrong)
            self.clock.advance(61)
        self.clock.advance(remote_access.SUSTAINED_WINDOW_SECONDS)
        for index in range(limit - 1):
            self.assertEqual("hatali", self.throttle.attempt(f"10.6.0.{index}", self.wrong).code)
            self.clock.advance(61)
        self.assertFalse(self.throttle.take_sustained_alarm())
        self.assertEqual(0, self.throttle.sustained_trip_count)
        self.assertEqual(0, self.throttle.global_lockout_remaining)

    def test_reset_clears_the_sustained_counter(self) -> None:
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        for index in range(limit):
            self.throttle.attempt(f"10.7.0.{index}", self.wrong)
            self.clock.advance(61)
        self.assertGreater(self.throttle.global_lockout_remaining, 0)
        self.throttle.reset()
        self.assertFalse(self.throttle.take_sustained_alarm())
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)
        # Sayaç sıfırdan başlar: bir sonraki hata kilitlemez.
        self.assertEqual("hatali", self.throttle.attempt("127.0.0.1", self.wrong).code)
        self.assertEqual(0, self.throttle.global_lockout_remaining)

    def test_evicting_tracked_clients_does_not_reset_the_sustained_counter(self) -> None:
        with mock.patch.object(remote_access, "MAX_TRACKED_CLIENTS", 4):
            for index in range(remote_access.SUSTAINED_FAILURE_LIMIT):
                self.throttle.attempt(f"10.8.0.{index}", self.wrong)
                self.clock.advance(61)
        self.assertEqual(4, len(self.throttle._clients))
        self.assertTrue(self.throttle.take_sustained_alarm())

    def test_check_exception_counts_as_failure_and_releases_gate(self) -> None:
        def boom() -> bool:
            raise RuntimeError("beklenmeyen")

        for _ in range(5):
            with self.assertRaises(RuntimeError):
                self.throttle.attempt("10.0.0.5", boom)
        self.assertEqual("bekle", self.throttle.attempt("10.0.0.5", self.right).code)
        self.assertTrue(self.throttle.attempt("10.0.0.6", self.right).ok)

    def test_reset_clears_everything(self) -> None:
        for index in range(11):
            self.throttle.attempt(f"10.0.1.{index}", self.wrong)
        self.throttle.reset()
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertTrue(self.throttle.attempt("10.0.1.1", self.right).ok)

    def test_only_one_verification_runs_at_a_time(self) -> None:
        throttle = PanelThrottle(clock=self.clock, verify_wait_seconds=0.05)
        started = threading.Event()
        release = threading.Event()
        results: list[object] = []

        def slow_check() -> bool:
            started.set()
            release.wait(WAIT)
            return True

        worker = threading.Thread(
            target=lambda: results.append(throttle.attempt("127.0.0.1", slow_check))
        )
        worker.start()
        self.addCleanup(worker.join, WAIT)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(WAIT))
        refused = throttle.attempt("127.0.0.2", self.right)
        self.assertEqual("mesgul", refused.code)
        self.assertFalse(refused.ok)
        self.assertEqual(0, self.calls)  # sıra alınamadı: parola hiç denenmedi
        release.set()
        worker.join(WAIT)
        self.assertFalse(worker.is_alive())
        self.assertTrue(results[0].ok)  # type: ignore[attr-defined]
        # "mesgul" hata sayılmaz ve kapı serbest kalır.
        self.assertEqual(0, throttle.wait_seconds("127.0.0.2"))
        self.assertTrue(throttle.attempt("127.0.0.2", self.right).ok)

    def test_verifications_never_overlap_under_load(self) -> None:
        active = 0
        peak = 0
        guard = threading.Lock()

        def check() -> bool:
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            # Başka iş parçacıklarına sıra ver; kapı çalışmasa çakışma görülür.
            for _ in range(50):
                threading.Event().wait(0)
            with guard:
                active -= 1
            return True

        start = threading.Barrier(16)
        codes: list[str] = []

        def worker(index: int) -> None:
            start.wait(WAIT)
            codes.append(self.throttle.attempt(f"10.0.3.{index}", check).code)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 2)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(1, peak)
        self.assertEqual(["tamam"] * 16, codes)

    def test_concurrent_failures_from_one_client_share_the_free_attempts(self) -> None:
        # U1'in panel karşılığı: 40 eşzamanlı istek 5 serbest hakkı çoğaltamaz.
        lock = threading.Lock()
        counted = 0

        def check() -> bool:
            nonlocal counted
            with lock:
                counted += 1
            return False

        start = threading.Barrier(40)
        codes: list[str] = []

        def worker() -> None:
            start.wait(WAIT)
            codes.append(self.throttle.attempt("10.0.0.9", check).code)

        threads = [threading.Thread(target=worker) for _ in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 2)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(5, counted)
        self.assertEqual(5, codes.count("hatali"))
        self.assertEqual(35, codes.count("bekle"))

    def test_concurrent_failures_from_many_clients_trip_global_limit_exactly(self) -> None:
        lock = threading.Lock()
        counted = 0

        def check() -> bool:
            nonlocal counted
            with lock:
                counted += 1
            return False

        start = threading.Barrier(40)
        codes: list[str] = []

        def worker(index: int) -> None:
            start.wait(WAIT)
            codes.append(self.throttle.attempt(f"10.0.4.{index}", check).code)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 2)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(11, counted)
        self.assertEqual(11, codes.count("hatali"))
        self.assertEqual(29, codes.count("kilitli"))
        self.assertTrue(self.throttle.take_global_alarm())


class SessionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.store = SessionStore(clock=self.clock)

    def test_create_and_lookup(self) -> None:
        session = self.store.create("127.0.0.1")
        self.assertEqual("nobetci", session.role)
        self.assertEqual("panel", session.label)
        self.assertEqual("127.0.0.1", session.client)
        self.assertGreaterEqual(len(session.session_id), 43)
        self.assertGreaterEqual(len(session.csrf_token), 43)
        self.assertNotEqual(session.session_id, session.csrf_token)
        found = self.store.get(session.session_id, "127.0.0.1")
        self.assertIsNotNone(found)
        self.assertEqual(session.csrf_token, found.csrf_token)  # type: ignore[union-attr]
        self.assertEqual(1, self.store.count())

    def test_tokens_are_unique(self) -> None:
        store = SessionStore(clock=self.clock, max_sessions=100)
        sessions = [store.create("127.0.0.1") for _ in range(100)]
        self.assertEqual(100, len({item.session_id for item in sessions}))
        self.assertEqual(100, len({item.csrf_token for item in sessions}))

    def test_raw_token_is_not_the_table_key(self) -> None:
        session = self.store.create("127.0.0.1")
        self.assertNotIn(session.session_id, self.store._sessions)

    def test_ip_binding(self) -> None:
        session = self.store.create("192.168.1.10")
        self.assertIsNone(self.store.get(session.session_id, "192.168.1.11"))
        self.assertIsNone(self.store.get(session.session_id, ""))
        self.assertIsNone(self.store.get(session.session_id, None))
        self.assertFalse(self.store.check_csrf(session.session_id, "192.168.1.11", session.csrf_token))
        # Yanlış adresten gelen deneme asıl sahibin oturumunu düşürmez.
        self.assertIsNotNone(self.store.get(session.session_id, "192.168.1.10"))

    def test_unknown_and_hostile_ids(self) -> None:
        self.store.create("127.0.0.1")
        for value in ("", "yok", "x" * 5000, None, 5, b"abc", "\ud800", ["a"]):
            with self.subTest(value=type(value).__name__):
                self.assertIsNone(self.store.get(value, "127.0.0.1"))
                self.assertFalse(self.store.check_csrf(value, "127.0.0.1", "x"))
                self.assertFalse(self.store.remove(value))

    def test_idle_timeout(self) -> None:
        session = self.store.create("127.0.0.1")
        self.clock.advance(899)
        self.assertIsNotNone(self.store.get(session.session_id, "127.0.0.1"))
        self.clock.advance(899)
        self.assertIsNotNone(self.store.get(session.session_id, "127.0.0.1"))
        self.clock.advance(900)
        self.assertIsNone(self.store.get(session.session_id, "127.0.0.1"))
        self.assertEqual(0, self.store.count())
        # Süresi dolan oturum saat ilerlemese de geri gelmez.
        self.assertIsNone(self.store.get(session.session_id, "127.0.0.1"))

    def test_untouched_lookup_does_not_extend_idle_time(self) -> None:
        session = self.store.create("127.0.0.1")
        for _ in range(3):
            self.clock.advance(299)
            self.assertIsNotNone(self.store.get(session.session_id, "127.0.0.1", touch=False))
            self.assertTrue(
                self.store.check_csrf(session.session_id, "127.0.0.1", session.csrf_token)
            )
        self.clock.advance(3)
        self.assertIsNone(self.store.get(session.session_id, "127.0.0.1", touch=False))

    def test_absolute_timeout_despite_activity(self) -> None:
        session = self.store.create("127.0.0.1")
        elapsed = 0
        while elapsed + 600 < 8 * 3600:
            self.clock.advance(600)
            elapsed += 600
            self.assertIsNotNone(self.store.get(session.session_id, "127.0.0.1"), elapsed)
        self.clock.advance(8 * 3600 - elapsed)
        self.assertIsNone(self.store.get(session.session_id, "127.0.0.1"))

    def test_clock_going_backwards_fails_closed(self) -> None:
        session = self.store.create("127.0.0.1")
        self.clock.advance(-5)
        self.assertIsNone(self.store.get(session.session_id, "127.0.0.1"))

    def test_max_sessions_evicts_oldest(self) -> None:
        sessions = []
        for _ in range(5):
            sessions.append(self.store.create("127.0.0.1"))
            self.clock.advance(1)
        self.assertEqual(5, self.store.count())
        newest = self.store.create("127.0.0.1")
        self.assertEqual(5, self.store.count())
        self.assertIsNone(self.store.get(sessions[0].session_id, "127.0.0.1"))
        for item in sessions[1:] + [newest]:
            self.assertIsNotNone(self.store.get(item.session_id, "127.0.0.1"))

    def test_expired_sessions_are_pruned_before_eviction(self) -> None:
        old = [self.store.create("127.0.0.1") for _ in range(4)]
        self.clock.advance(1000)
        fresh = self.store.create("127.0.0.1")
        self.clock.advance(1)
        more = [self.store.create("127.0.0.1") for _ in range(4)]
        self.assertEqual(5, self.store.count())
        self.assertIsNotNone(self.store.get(fresh.session_id, "127.0.0.1"))
        for item in old:
            self.assertIsNone(self.store.get(item.session_id, "127.0.0.1"))
        for item in more:
            self.assertIsNotNone(self.store.get(item.session_id, "127.0.0.1"))

    def test_csrf_check(self) -> None:
        first = self.store.create("127.0.0.1")
        second = self.store.create("127.0.0.1")
        self.assertTrue(self.store.check_csrf(first.session_id, "127.0.0.1", first.csrf_token))
        self.assertFalse(self.store.check_csrf(first.session_id, "127.0.0.1", second.csrf_token))
        for bad in ("", None, 5, first.csrf_token + "x", first.session_id, "x" * 5000, "\ud800"):
            with self.subTest(token=type(bad).__name__):
                self.assertFalse(self.store.check_csrf(first.session_id, "127.0.0.1", bad))
        self.clock.advance(900)
        self.assertFalse(self.store.check_csrf(first.session_id, "127.0.0.1", first.csrf_token))

    def test_generation_advances_on_invalidate_and_blocks_stale_logins(self) -> None:
        generation = self.store.generation
        first = self.store.create_if_current("127.0.0.1", generation)
        self.assertIsNotNone(first)
        self.assertEqual(generation, self.store.generation)
        self.assertEqual(1, self.store.invalidate_all())
        self.assertEqual(generation + 1, self.store.generation)
        # Doğrulaması eski kuşakta başlamış giriş oturum alamaz.
        self.assertIsNone(self.store.create_if_current("127.0.0.1", generation))
        self.assertEqual(0, self.store.count())
        fresh = self.store.create_if_current("127.0.0.1", self.store.generation, role="nobetci")
        self.assertIsNotNone(fresh)
        self.assertEqual(1, self.store.count())
        # Boş tabloda da kuşak ilerler (panel durdurma).
        self.store.invalidate_all()
        self.store.invalidate_all()
        self.assertEqual(generation + 3, self.store.generation)

    def test_remove_and_invalidate_all(self) -> None:
        first = self.store.create("127.0.0.1")
        second = self.store.create("127.0.0.1")
        self.assertTrue(self.store.remove(first.session_id))
        self.assertFalse(self.store.remove(first.session_id))
        self.assertIsNone(self.store.get(first.session_id, "127.0.0.1"))
        self.assertIsNotNone(self.store.get(second.session_id, "127.0.0.1"))
        self.store.create("127.0.0.1")
        self.assertEqual(2, self.store.invalidate_all())
        self.assertEqual(0, self.store.count())
        self.assertIsNone(self.store.get(second.session_id, "127.0.0.1"))
        self.assertEqual(0, self.store.invalidate_all())

    def test_concurrent_creates_respect_the_cap(self) -> None:
        start = threading.Barrier(12)
        created: list[object] = []

        def worker() -> None:
            start.wait(WAIT)
            for _ in range(20):
                created.append(self.store.create("127.0.0.1"))
                self.store.count()

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT * 2)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(240, len(created))
        self.assertEqual(5, self.store.count())
        self.assertEqual(5, len(self.store._sessions))


class ClientAddressTests(unittest.TestCase):
    PRIVATE = (
        "127.0.0.1",
        "127.255.255.254",
        "127.1.2.3",
        "10.0.0.5",
        "10.255.255.255",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.0.1",
        "192.168.255.254",
        "169.254.10.20",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.5",
        "::ffff:192.168.1.20",
        "::ffff:172.20.1.1",
        "::FFFF:169.254.1.1",
        "::ffff:a00:5",
        "0:0:0:0:0:ffff:10.0.0.5",
    )
    REJECTED = (
        "",
        " ",
        "8.8.8.8",
        "1.1.1.1",
        "100.64.0.1",
        "100.127.255.254",
        "100.63.255.255",
        "172.15.255.255",
        "172.32.0.1",
        "192.167.1.1",
        "192.169.1.1",
        "169.253.1.1",
        "11.0.0.1",
        "9.255.255.255",
        "126.255.255.255",
        "128.0.0.1",
        "0.0.0.0",
        "255.255.255.255",
        "224.0.0.1",
        "010.0.0.5",
        "10.0.0.05",
        "0127.0.0.1",
        "127.000.000.001",
        "192.168.01.1",
        " 10.0.0.5",
        "10.0.0.5 ",
        "10.0.0.5\n",
        "\t192.168.1.1",
        "10.0.0",
        "10.0.0.5.6",
        "10.0.0.256",
        "10.0.0.-1",
        "10.0.0.5/8",
        "10.0.0.5:80",
        "0x7f.0.0.1",
        "0x7f000001",
        "2130706433",
        "127.1",
        "１０.0.0.5",
        "10。0。0。5",
        "localhost",
        "ornek.meb.gov.tr",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12:3456::1",
        "2001:db8::1",
        "::ffff:8.8.8.8",
        "::ffff:100.64.0.1",
        "::ffff:010.0.0.5",
        "::ffff:10.0.0.5%eth0",
        "fe80::1%eth0",
        "[::ffff:10.0.0.5]",
        "::10.0.0.5",
        "64:ff9b::10.0.0.5",
        "2002:0a00:0005::1",
        "x" * 500,
    )

    def test_private_addresses_are_accepted(self) -> None:
        for address in self.PRIVATE:
            with self.subTest(address=address):
                self.assertTrue(is_private_client(address))

    def test_everything_else_is_rejected(self) -> None:
        for address in self.REJECTED:
            with self.subTest(address=address):
                self.assertFalse(is_private_client(address))
                self.assertFalse(is_loopback_client(address))

    def test_non_string_input_never_raises(self) -> None:
        for value in (None, 5, 2130706433, b"127.0.0.1", ("127.0.0.1", 80), ["10.0.0.5"], 1.5):
            with self.subTest(value=type(value).__name__):
                self.assertFalse(is_private_client(value))
                self.assertFalse(is_loopback_client(value))

    def test_loopback_is_narrower_than_private(self) -> None:
        for address in ("127.0.0.1", "127.9.9.9", "::ffff:127.0.0.1"):
            with self.subTest(address=address):
                self.assertTrue(is_loopback_client(address))
        for address in ("10.0.0.5", "192.168.1.1", "169.254.1.1", "::ffff:10.0.0.5", "172.16.0.1"):
            with self.subTest(address=address):
                self.assertFalse(is_loopback_client(address))
                self.assertTrue(is_private_client(address))


class NetworkCase(RepositoryCase):
    """Ağ ayarı sınamalarının ortak kurulumu: parolalı, açık, onaylı depo."""

    LAN = "192.168.1.10"

    def ready(self) -> RemoteAccessRepository:
        repo = self.repository()
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        return repo

    def networked(self, scope: str = SCOPE_NETWORK, allowlist: object = None) -> RemoteAccessRepository:
        repo = self.ready()
        repo.configure_network(
            scope,
            allowlist=allowlist,
            bind_address=self.LAN,
            consent_version=RISK_TEXT_VERSION,
        )
        return repo

    def schema_one_raw(self, **changes: object) -> dict:
        raw = self.valid_raw()
        for key in ("scope", "allowlist", "bind_address", "risk_consent"):
            del raw[key]
        raw["schema_version"] = 1
        raw.update(changes)
        return raw


class SchemaMigrationTests(NetworkCase):
    def test_new_file_is_schema_two_with_local_scope(self) -> None:
        repo = self.ready()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(2, raw["schema_version"])
        self.assertEqual(SCOPE_LOCAL, raw["scope"])
        self.assertEqual([], raw["allowlist"])
        self.assertEqual("", raw["bind_address"])
        self.assertEqual({"version": 0, "accepted_at": ""}, raw["risk_consent"])
        self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
        self.assertFalse(repo.network_enabled)

    def test_schema_one_file_loads_losslessly_in_local_scope(self) -> None:
        # K11: Faz 10 dosyası kayıpsız okunur, "yalnız bu bilgisayar"da kalır.
        raw = self.schema_one_raw(port=9321)
        self.write_raw(raw)
        before = self.path.read_bytes()
        repo = self.repository()
        self.assertIsNone(repo.recovery_note)
        self.assertIsNone(repo.network_note)
        self.assertTrue(repo.panel_enabled)
        self.assertEqual(9321, repo.settings.port)
        self.assertTrue(repo.verify_password(GOOD_PASSWORD))
        self.assertEqual(raw["password_changed_at"], repo.settings.password_changed_at)
        self.assertEqual(SCOPE_LOCAL, repo.settings.scope)
        self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
        self.assertEqual((), repo.settings.allowlist)
        self.assertEqual("", repo.settings.bind_address)
        self.assertFalse(repo.consent_current)
        self.assertFalse(repo.network_enabled)
        # Okumak dosyayı değiştirmez; karantina yoktur.
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual([], self.quarantined())

    def test_schema_one_file_is_rewritten_as_schema_two_on_first_change(self) -> None:
        self.write_raw(self.schema_one_raw())
        repo = self.repository()
        repo.set_port(9400)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(2, raw["schema_version"])
        self.assertEqual(SCOPE_LOCAL, raw["scope"])
        again = self.repository()
        self.assertTrue(again.verify_password(GOOD_PASSWORD))
        self.assertTrue(again.panel_enabled)

    def test_schema_one_file_with_stray_network_keys_stays_local(self) -> None:
        # Şema 1'de ağ alanları tanımlı değildir: yazılmış olsalar da yok sayılır.
        self.write_raw(
            self.schema_one_raw(
                scope=SCOPE_NETWORK,
                allowlist=["192.168.1.0/24"],
                bind_address=self.LAN,
                risk_consent={"version": RISK_TEXT_VERSION, "accepted_at": "2026-11-28T10:00:00+03:00"},
            )
        )
        repo = self.repository()
        self.assertTrue(repo.panel_enabled)
        self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
        self.assertFalse(repo.network_enabled)

    def test_network_settings_round_trip(self) -> None:
        self.networked(SCOPE_LIST, "192.168.1.25, 192.168.2.0/24")
        again = self.repository()
        self.assertIsNone(again.recovery_note)
        self.assertIsNone(again.network_note)
        self.assertEqual(SCOPE_LIST, again.settings.scope)
        self.assertEqual(SCOPE_LIST, again.effective_scope)
        self.assertEqual(("192.168.1.25", "192.168.2.0/24"), again.settings.allowlist)
        self.assertEqual(self.LAN, again.settings.bind_address)
        self.assertEqual("127.0.0.1", again.settings.bind_host)
        self.assertTrue(again.consent_current)
        self.assertTrue(again.network_enabled)
        self.assertEqual("http://127.0.0.1:8765", again.panel_url)


class NetworkFailClosedTests(NetworkCase):
    """K11: geçersiz kapsam/liste/adres/onay = ağ kapalı; asla daha geniş erişim."""

    def network_raw(self, **changes: object) -> dict:
        self.networked(SCOPE_LIST, ["192.168.1.25"])
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw.update(changes)
        return raw

    def assert_local_only(self, repo: RemoteAccessRepository) -> None:
        self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
        self.assertFalse(repo.network_enabled)
        # Yerel panel ve parola etkilenmez.
        self.assertTrue(repo.panel_enabled)
        self.assertTrue(repo.verify_password(GOOD_PASSWORD))
        self.assertEqual([], self.quarantined())

    def test_valid_network_file_is_effective(self) -> None:
        self.write_raw(self.network_raw())
        repo = self.repository()
        self.assertEqual(SCOPE_LIST, repo.effective_scope)
        self.assertIsNone(repo.scope_fallback_reason)

    def test_semantically_invalid_values_close_the_network_only(self) -> None:
        cases: list[dict] = [
            {"scope": "herkes"},
            {"scope": ""},
            {"scope": "YEREL_AG"},
            {"allowlist": ["8.8.8.8"]},
            {"allowlist": ["192.168.1.25", "0.0.0.0/0"]},
            {"allowlist": ["192.168.1.25", "bozuk"]},
            {"allowlist": ["127.0.0.1"]},
            {"allowlist": ["169.254.3.4"]},
            {"allowlist": [f"10.0.{index}.1" for index in range(65)]},
            {"bind_address": "0.0.0.0"},
            {"bind_address": "8.8.8.8"},
            {"bind_address": "127.0.0.1"},
            {"bind_address": "169.254.1.5"},
            {"bind_address": "::"},
            {"bind_address": "192.168.1.10/24"},
            {"bind_address": "ornek.meb.gov.tr"},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.write_raw(self.network_raw(**changes))
                repo = self.repository()
                self.assert_local_only(repo)
                self.assertIsNotNone(repo.network_note)
                self.assertIn("yalnız bu bilgisayardan", repo.network_note or "")
                self.assertEqual(SCOPE_LOCAL, repo.settings.scope)
                # Not dosya içeriğini yansıtmaz.
                self.assertNotIn("8.8.8.8", repo.network_note or "")
                self.assertNotIn("herkes", repo.network_note or "")

    def test_missing_prerequisites_close_the_network_with_a_reason(self) -> None:
        stale = {"version": RISK_TEXT_VERSION + 1, "accepted_at": "2026-11-28T10:00:00+03:00"}
        cases: list[tuple[dict, str]] = [
            ({"risk_consent": {"version": 0, "accepted_at": ""}}, "onay_yok"),
            ({"risk_consent": {"version": RISK_TEXT_VERSION, "accepted_at": ""}}, "onay_yok"),
            ({"risk_consent": stale}, "onay_eski"),
            ({"bind_address": ""}, "adres_secilmedi"),
            ({"allowlist": []}, "liste_bos"),
        ]
        for changes, reason in cases:
            with self.subTest(reason=reason, changes=changes):
                self.write_raw(self.network_raw(**changes))
                repo = self.repository()
                self.assert_local_only(repo)
                self.assertEqual(reason, repo.scope_fallback_reason)
                self.assertIn(reason, remote_access.SCOPE_FALLBACK_MESSAGES)
                # İstenen kapsam korunur: yönetici eksik olanı tamamlayınca açılır.
                self.assertEqual(SCOPE_LIST, repo.settings.scope)

    def test_empty_list_is_fine_in_whole_network_scope(self) -> None:
        self.write_raw(self.network_raw(scope=SCOPE_NETWORK, allowlist=[]))
        self.assertEqual(SCOPE_NETWORK, self.repository().effective_scope)

    def test_wrong_types_in_network_fields_quarantine_the_file(self) -> None:
        cases: list[dict] = [
            {"scope": 3},
            {"scope": None},
            {"allowlist": "192.168.1.25"},
            {"allowlist": [1, 2]},
            {"allowlist": None},
            {"allowlist": ["10.0.0.1"] * 300},
            {"bind_address": 5},
            {"bind_address": None},
            {"risk_consent": []},
            {"risk_consent": {"version": "1", "accepted_at": ""}},
            {"risk_consent": {"version": True, "accepted_at": ""}},
            {"risk_consent": {"version": -1, "accepted_at": ""}},
            {"risk_consent": {"version": 1, "accepted_at": "dün"}},
            {"risk_consent": {"version": 1, "accepted_at": 5}},
            {"risk_consent": {"version": 1}},
            {"risk_consent": {"accepted_at": ""}},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                for old in self.quarantined():
                    old.unlink()
                self.write_raw(self.network_raw(**changes))
                repo = self.repository()
                self.assertFalse(repo.panel_enabled)
                self.assertFalse(repo.network_enabled)
                self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
                self.assertEqual(1, len(self.quarantined()))

    def test_missing_network_fields_in_schema_two_quarantine_the_file(self) -> None:
        for field in ("scope", "allowlist", "bind_address", "risk_consent"):
            with self.subTest(field=field):
                for old in self.quarantined():
                    old.unlink()
                raw = self.network_raw()
                del raw[field]
                self.write_raw(raw)
                repo = self.repository()
                self.assertFalse(repo.panel_enabled)
                self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
                self.assertEqual(1, len(self.quarantined()))

    def test_tampered_local_bind_host_also_drops_the_network_scope(self) -> None:
        self.write_raw(self.network_raw(bind_host="0.0.0.0"))
        repo = self.repository()
        self.assertFalse(repo.panel_enabled)
        self.assertEqual(SCOPE_LOCAL, repo.settings.scope)
        self.assertEqual("127.0.0.1", repo.settings.bind_host)

    def test_risk_text_version_bump_drops_to_local_until_reconsent(self) -> None:
        # K4: metin sürümü değişince eski onay geçersizdir.
        repo = self.networked()
        self.assertEqual(SCOPE_NETWORK, repo.effective_scope)
        with mock.patch.object(remote_access, "RISK_TEXT_VERSION", RISK_TEXT_VERSION + 1):
            self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
            self.assertEqual("onay_eski", repo.scope_fallback_reason)
            self.assertFalse(repo.consent_current)
            self.assertFalse(repo.network_enabled)
            self.assertTrue(repo.panel_enabled)
            reloaded = self.repository()
            self.assertEqual(SCOPE_LOCAL, reloaded.effective_scope)
            # Eski pencerenin gösterdiği sürümle onay verilemez.
            with self.assertRaises(ValueError):
                reloaded.record_consent(RISK_TEXT_VERSION)
            reloaded.record_consent(RISK_TEXT_VERSION + 1)
            self.assertEqual(SCOPE_NETWORK, reloaded.effective_scope)

    def test_effective_scope_never_raises_on_hostile_settings(self) -> None:
        base = RemoteAccessSettings()
        for changes in (
            {"scope": None},
            {"scope": 5},
            {"scope": SCOPE_NETWORK, "allowlist": None, "bind_address": None},
            {"scope": SCOPE_LIST, "allowlist": ("8.8.8.8",), "bind_address": "192.168.1.10",
             "consent_version": RISK_TEXT_VERSION, "consent_at": "2026-11-28T10:00:00"},
            {"scope": SCOPE_NETWORK, "bind_address": "0.0.0.0",
             "consent_version": RISK_TEXT_VERSION, "consent_at": "2026-11-28T10:00:00"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(SCOPE_LOCAL, effective_scope(replace(base, **changes)))  # type: ignore[arg-type]


class NetworkSettingTests(NetworkCase):
    def test_scope_requires_password_consent_address_and_list_in_order(self) -> None:
        repo = self.repository()
        with self.assertRaisesRegex(ValueError, "parola"):
            repo.set_scope(SCOPE_NETWORK)
        repo.set_password(GOOD_PASSWORD)
        with self.assertRaisesRegex(ValueError, "risk bilgilendirmesini"):
            repo.set_scope(SCOPE_NETWORK)
        repo.record_consent()
        with self.assertRaisesRegex(ValueError, "ağ adresini"):
            repo.set_scope(SCOPE_NETWORK)
        repo.set_bind_address(self.LAN)
        with self.assertRaisesRegex(ValueError, "İzin listesi boşken"):
            repo.set_scope(SCOPE_LIST)
        self.assertEqual(SCOPE_LOCAL, repo.settings.scope)
        repo.set_allowlist("192.168.1.25")
        repo.set_scope(SCOPE_LIST)
        self.assertEqual(SCOPE_LIST, repo.effective_scope)
        repo.set_scope(SCOPE_NETWORK)
        self.assertEqual(SCOPE_NETWORK, repo.effective_scope)
        # Panel kapalıysa kapsam ağ olsa da ağ erişimi yoktur.
        self.assertFalse(repo.network_enabled)
        repo.set_enabled(True)
        self.assertTrue(repo.network_enabled)
        repo.set_scope(SCOPE_LOCAL)
        self.assertFalse(repo.network_enabled)
        for bad in ("herkes", "", None, 3, "0.0.0.0"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                repo.set_scope(bad)  # type: ignore[arg-type]

    def test_list_scope_cannot_be_saved_with_an_empty_list(self) -> None:
        repo = self.networked(SCOPE_LIST, ["192.168.1.25"])
        before = self.path.read_bytes()
        for empty in ("", "  \n , ;", [], ()):
            with self.subTest(empty=empty), self.assertRaisesRegex(ValueError, "boş bırakılamaz"):
                repo.set_allowlist(empty)
        with self.assertRaises(ValueError):
            repo.configure_network(SCOPE_LIST, allowlist="")
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(("192.168.1.25",), repo.settings.allowlist)
        # Başka kapsamda liste boşaltılabilir.
        repo.set_scope(SCOPE_NETWORK)
        repo.set_allowlist("")
        self.assertEqual((), repo.settings.allowlist)

    def test_bind_address_cannot_be_cleared_while_networked(self) -> None:
        repo = self.networked()
        with self.assertRaisesRegex(ValueError, "silinemez"):
            repo.set_bind_address("")
        repo.set_scope(SCOPE_LOCAL)
        repo.set_bind_address("")
        self.assertEqual("", repo.settings.bind_address)

    def test_bind_address_validation(self) -> None:
        for good in ("192.168.1.10", "10.0.0.5", "172.16.0.1", "172.31.255.254", " 192.168.1.10 "):
            with self.subTest(good=good):
                self.assertEqual(good.strip(), validate_bind_address(good))
        for bad in (
            "0.0.0.0", "", "127.0.0.1", "127.5.5.5", "169.254.1.1", "8.8.8.8", "100.64.0.1",
            "172.32.0.1", "192.168.1.10/24", "192.168.01.10", "192.168.1", "192.168.1.256",
            "::", "::1", "::ffff:192.168.1.10", "fe80::1", "localhost", "255.255.255.255",
            None, 5, b"192.168.1.10", ["192.168.1.10"],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_bind_address(bad)
        with self.assertRaisesRegex(ValueError, "bütün ağ arayüzlerine"):
            validate_bind_address("0.0.0.0")
        repo = self.ready()
        with self.assertRaises(ValueError):
            repo.set_bind_address("0.0.0.0")
        self.assertEqual("", repo.settings.bind_address)

    def test_consent_is_recorded_with_version_and_time(self) -> None:
        repo = self.ready()
        self.assertFalse(repo.consent_current)
        accepted_at = repo.record_consent(RISK_TEXT_VERSION)
        self.assertTrue(repo.consent_current)
        self.assertEqual(RISK_TEXT_VERSION, repo.settings.consent_version)
        self.assertEqual(accepted_at, repo.settings.consent_at)
        parsed = datetime.fromisoformat(accepted_at)
        self.assertIsNotNone(parsed.tzinfo)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual({"version": RISK_TEXT_VERSION, "accepted_at": accepted_at}, raw["risk_consent"])
        for bad in (0, RISK_TEXT_VERSION + 1, "1", True, 1.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                repo.record_consent(bad)

    def test_configure_network_is_one_atomic_write_or_nothing(self) -> None:
        repo = self.ready()
        before = self.path.read_bytes()
        attempts = [
            dict(scope=SCOPE_NETWORK, bind_address=self.LAN),  # onay yok
            dict(scope=SCOPE_NETWORK, consent_version=RISK_TEXT_VERSION),  # adres yok
            dict(scope=SCOPE_LIST, bind_address=self.LAN, consent_version=RISK_TEXT_VERSION),  # liste yok
            dict(scope=SCOPE_LIST, bind_address=self.LAN, consent_version=RISK_TEXT_VERSION, allowlist="8.8.8.8"),
            dict(scope=SCOPE_NETWORK, bind_address="0.0.0.0", consent_version=RISK_TEXT_VERSION),
            dict(scope=SCOPE_NETWORK, bind_address=self.LAN, consent_version=RISK_TEXT_VERSION + 1),
            dict(scope="herkes", bind_address=self.LAN, consent_version=RISK_TEXT_VERSION),
        ]
        for arguments in attempts:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                repo.configure_network(**arguments)  # type: ignore[arg-type]
            self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(SCOPE_LOCAL, repo.effective_scope)
        repo.configure_network(
            SCOPE_LIST, allowlist="192.168.1.25", bind_address=self.LAN, consent_version=RISK_TEXT_VERSION
        )
        self.assertEqual(SCOPE_LIST, repo.effective_scope)
        self.assertEqual([], list(self.data_dir.glob("*.tmp*")))

    def test_failed_write_keeps_the_previous_scope(self) -> None:
        repo = self.networked()
        with mock.patch.object(remote_access, "_atomic_write_text", side_effect=OSError("disk dolu")):
            with self.assertRaises(RemoteAccessError):
                repo.set_scope(SCOPE_LOCAL)
        self.assertEqual(SCOPE_NETWORK, repo.settings.scope)

    def test_clearing_the_password_returns_scope_to_local(self) -> None:
        repo = self.networked()
        repo.clear_password()
        self.assertEqual(SCOPE_LOCAL, repo.settings.scope)
        repo.set_password(GOOD_PASSWORD)
        repo.set_enabled(True)
        self.assertFalse(repo.network_enabled)

    def test_risk_text_is_the_single_nine_item_source(self) -> None:
        self.assertEqual(9, len(remote_access.RISK_ITEMS))
        self.assertEqual(9, len(set(remote_access.RISK_ITEMS)))
        self.assertIsInstance(RISK_TEXT_VERSION, int)
        self.assertGreaterEqual(RISK_TEXT_VERSION, 1)
        text = remote_access.risk_text()
        for index, item in enumerate(remote_access.RISK_ITEMS, start=1):
            self.assertIn(f"{index}. {item}", text)
            self.assertTrue(item.endswith("."), item)
        # Plan 11.3'ün dokuz maddesinin ayırt edici sözcükleri (anons maddesi dâhil).
        for index, word in enumerate(
            ("okul ağındaki", "şifresizdir", "Wi-Fi", "taklit", "sabit adres",
             "port yönlendirme", "Anonsta", "tarayıcıya kaydetmeyin", "güncellemelerini"),
        ):
            self.assertIn(word, remote_access.RISK_ITEMS[index], index + 1)
        self.assertEqual(set(remote_access.SCOPES), set(remote_access.SCOPE_LABELS))


class AllowlistTests(unittest.TestCase):
    def test_single_addresses_and_subnets_are_normalised(self) -> None:
        self.assertEqual(("192.168.1.25",), parse_allowlist("192.168.1.25"))
        self.assertEqual(("192.168.1.0/24",), parse_allowlist("192.168.1.0/24"))
        # Ağ biti dışındaki rakamlar atılır; /32 tek adres olarak yazılır.
        self.assertEqual(("192.168.1.0/24",), parse_allowlist("192.168.1.77/24"))
        self.assertEqual(("10.3.4.5",), parse_allowlist("10.3.4.5/32"))
        self.assertEqual(("10.0.0.0/8",), parse_allowlist("10.9.9.9/8"))
        self.assertEqual(("172.16.0.0/12",), parse_allowlist("172.20.1.1/12"))

    def test_separators_spaces_commas_semicolons_and_lines(self) -> None:
        expected = ("192.168.1.25", "192.168.1.26", "10.0.0.0/24", "172.16.5.9")
        for text in (
            "192.168.1.25 192.168.1.26 10.0.0.0/24 172.16.5.9",
            "192.168.1.25,192.168.1.26,10.0.0.0/24,172.16.5.9",
            "192.168.1.25\n192.168.1.26\r\n10.0.0.0/24\n\n172.16.5.9\n",
            "  192.168.1.25 ;\t192.168.1.26,\n , 10.0.0.7/24;;172.16.5.9  ",
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, parse_allowlist(text))
        self.assertEqual(expected, parse_allowlist(list(expected)))
        self.assertEqual(expected, parse_allowlist([" 192.168.1.25 ", "192.168.1.26", "", "10.0.0.0/24", "172.16.5.9"]))
        self.assertEqual((), parse_allowlist(""))
        self.assertEqual((), parse_allowlist(" \n ,; "))
        self.assertEqual((), parse_allowlist(None))
        self.assertEqual("192.168.1.25\n10.0.0.0/24", format_allowlist(("192.168.1.25", "10.0.0.0/24")))

    def test_duplicates_are_dropped_and_order_is_kept(self) -> None:
        self.assertEqual(
            ("192.168.1.9", "192.168.1.0/24", "10.0.0.1"),
            parse_allowlist("192.168.1.9 192.168.1.0/24 192.168.1.9 192.168.1.5/24 10.0.0.1"),
        )

    def test_public_and_special_addresses_are_refused_in_turkish(self) -> None:
        cases = {
            "8.8.8.8": "özel",
            "1.1.1.1/32": "özel",
            "100.64.0.1": "özel",
            "172.32.0.1": "özel",
            "192.169.0.0/16": "özel",
            "0.0.0.0/0": "özel",
            "0.0.0.0": "özel",
            "10.0.0.0/7": "özel",
            "192.168.0.0/15": "özel",
            "172.16.0.0/11": "özel",
            "255.255.255.255": "özel",
            "224.0.0.1": "özel",
            "127.0.0.1": "her zaman izinlidir",
            "127.0.0.0/8": "her zaman izinlidir",
            "169.254.10.20": "otomatik adrestir",
            "169.254.0.0/16": "otomatik adrestir",
        }
        for entry, expected in cases.items():
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError) as caught:
                    parse_allowlist(f"192.168.1.5, {entry}")
                message = str(caught.exception)
                self.assertIn(expected, message)
                self.assertIn(entry, message)

    def test_malformed_entries_are_refused_with_an_example(self) -> None:
        for entry in (
            "192.168.1", "192.168.1.256", "192.168.01.5", "192.168.1.5/33", "192.168.1.5/",
            "192.168.1.5/-1", "192.168.1.0/255.255.255.0", "192.168.1.0/2 4", "ogretmenler-odasi",
            "::1", "fe80::1/64", "::ffff:192.168.1.5", "192.168.1.5:8765", "１９２.168.1.5",
            "192.168.1.5/٢٤", "192.168.1.5-192.168.1.9", "*",
        ):
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError) as caught:
                    parse_allowlist([entry])
                self.assertIn("Örnek: 192.168.1.25", str(caught.exception))
        for value in ([5], [None], [b"10.0.0.1"], 5, b"10.0.0.1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_allowlist(value)
        with self.assertRaises(ValueError):
            normalize_allowlist("192.168.1.5")  # metin değil, dizi beklenir

    def test_error_message_shortens_and_cleans_the_echoed_entry(self) -> None:
        with self.assertRaises(ValueError) as caught:
            parse_allowlist(["x" * 500])
        self.assertLess(len(str(caught.exception)), 200)
        with self.assertRaises(ValueError) as caught:
            parse_allowlist(["a\x00b\x1bc"])
        self.assertNotIn("\x00", str(caught.exception))
        self.assertNotIn("\x1b", str(caught.exception))

    def test_sixty_fifth_entry_is_refused(self) -> None:
        entries = [f"10.1.{index}.1" for index in range(MAX_ALLOWLIST_ENTRIES)]
        self.assertEqual(64, MAX_ALLOWLIST_ENTRIES)
        self.assertEqual(64, len(parse_allowlist(entries)))
        with self.assertRaisesRegex(ValueError, "en çok 64"):
            parse_allowlist(entries + ["10.2.0.1"])
        # Yinelenen girdi sayılmaz.
        self.assertEqual(64, len(parse_allowlist(entries + entries[:5])))
        with self.assertRaisesRegex(ValueError, "çok uzun"):
            parse_allowlist("10.0.0.1 " * 4000)


class ClientDecisionTests(unittest.TestCase):
    """Kabul kararı tablosu: (kapsam, liste, karşı adres) → izin/ret + neden."""

    LIST = ("192.168.1.25", "192.168.2.0/24", "10.5.0.0/16")
    OWN = "192.168.1.10"

    def test_decision_table(self) -> None:
        table = [
            # kapsam, adres, izin, neden
            (SCOPE_LOCAL, "127.0.0.1", True, "bu_bilgisayar"),
            (SCOPE_LOCAL, "127.9.8.7", True, "bu_bilgisayar"),
            (SCOPE_LOCAL, "::ffff:127.0.0.1", True, "bu_bilgisayar"),
            (SCOPE_LOCAL, "192.168.1.25", False, "kapsam"),
            (SCOPE_LOCAL, "10.0.0.5", False, "kapsam"),
            (SCOPE_LOCAL, "8.8.8.8", False, "ag_disi"),
            (SCOPE_LIST, "127.0.0.1", True, "bu_bilgisayar"),
            (SCOPE_LIST, "192.168.1.25", True, "liste"),
            (SCOPE_LIST, "192.168.1.26", False, "liste_disi"),
            (SCOPE_LIST, "192.168.2.1", True, "liste"),
            (SCOPE_LIST, "192.168.2.255", True, "liste"),
            (SCOPE_LIST, "192.168.3.1", False, "liste_disi"),
            (SCOPE_LIST, "10.5.200.9", True, "liste"),
            (SCOPE_LIST, "10.6.0.1", False, "liste_disi"),
            (SCOPE_LIST, "::ffff:192.168.1.25", True, "liste"),
            (SCOPE_LIST, "8.8.8.8", False, "ag_disi"),
            (SCOPE_NETWORK, "127.0.0.1", True, "bu_bilgisayar"),
            (SCOPE_NETWORK, "192.168.77.3", True, "yerel_ag"),
            (SCOPE_NETWORK, "10.200.1.1", True, "yerel_ag"),
            (SCOPE_NETWORK, "172.16.0.1", True, "yerel_ag"),
            (SCOPE_NETWORK, "172.31.255.254", True, "yerel_ag"),
            (SCOPE_NETWORK, "172.32.0.1", False, "ag_disi"),
            (SCOPE_NETWORK, "8.8.8.8", False, "ag_disi"),
            (SCOPE_NETWORK, "100.64.0.1", False, "ag_disi"),
            (SCOPE_NETWORK, "169.254.1.1", False, "ag_disi"),
            (SCOPE_NETWORK, "0.0.0.0", False, "ag_disi"),
            (SCOPE_NETWORK, "255.255.255.255", False, "ag_disi"),
            (SCOPE_NETWORK, "224.0.0.1", False, "ag_disi"),
            (SCOPE_NETWORK, "::ffff:8.8.8.8", False, "ag_disi"),
            (SCOPE_NETWORK, "::1", False, "adres_gecersiz"),
            (SCOPE_NETWORK, "fe80::1", False, "adres_gecersiz"),
            (SCOPE_NETWORK, "fd00::1", False, "adres_gecersiz"),
            (SCOPE_NETWORK, "", False, "adres_gecersiz"),
            (SCOPE_NETWORK, "192.168.01.5", False, "adres_gecersiz"),
            (SCOPE_NETWORK, " 192.168.1.5", False, "adres_gecersiz"),
            (SCOPE_NETWORK, "192.168.1.5/24", False, "adres_gecersiz"),
        ]
        for scope, peer, allowed, reason in table:
            with self.subTest(scope=scope, peer=peer):
                decision = decide_client(scope, self.LIST, peer)
                self.assertEqual((allowed, reason), (decision.allowed, decision.reason))
                self.assertEqual(reason == "bu_bilgisayar", decision.local)

    def test_public_addresses_are_refused_in_every_scope_even_when_listed(self) -> None:
        # K2: özel ağ dışı adres her kipte reddedilir; listeye sızmış olsa bile.
        hostile_list = ("8.8.8.8", "0.0.0.0/0", "8.0.0.0/8", "169.254.0.0/16")
        for scope in (*SCOPES, "herkes", None, 5):
            for peer in ("8.8.8.8", "8.1.2.3", "169.254.5.5", "100.64.1.1", "1.2.3.4"):
                with self.subTest(scope=scope, peer=peer):
                    self.assertFalse(decide_client(scope, hostile_list, peer).allowed)
                    self.assertFalse(decide_client(scope, hostile_list, peer, own_address=peer).allowed)

    def test_unknown_scope_values_allow_only_this_computer(self) -> None:
        for scope in ("herkes", "", None, 5, "YEREL_AG", ("yerel_ag",)):
            with self.subTest(scope=scope):
                self.assertFalse(decide_client(scope, self.LIST, "192.168.1.25").allowed)
                self.assertTrue(decide_client(scope, self.LIST, "127.0.0.1").allowed)

    def test_invalid_list_entries_never_widen_access(self) -> None:
        for entries in (("bozuk",), ("0.0.0.0/0",), (None, 5), None, 5, ("192.168.1.0/33",)):
            with self.subTest(entries=entries):
                self.assertFalse(decide_client(SCOPE_LIST, entries, "192.168.1.25").allowed)  # type: ignore[arg-type]
        # Geçersiz girdi geçerli olanı bozmaz.
        self.assertTrue(decide_client(SCOPE_LIST, ("bozuk", "192.168.1.25"), "192.168.1.25").allowed)

    def test_own_lan_address_counts_as_this_computer(self) -> None:
        decision = decide_client(SCOPE_LIST, self.LIST, self.OWN, own_address=self.OWN)
        self.assertEqual((True, "bu_bilgisayar", True), (decision.allowed, decision.reason, decision.local))
        self.assertFalse(decide_client(SCOPE_LIST, self.LIST, self.OWN).allowed)
        self.assertFalse(decide_client(SCOPE_LIST, self.LIST, "192.168.1.11", own_address=self.OWN).allowed)

    def test_never_raises_on_hostile_peer(self) -> None:
        for peer in (None, 5, b"127.0.0.1", ("127.0.0.1", 80), ["10.0.0.5"], 1.5, "x" * 500):
            with self.subTest(peer=type(peer).__name__):
                self.assertFalse(decide_client(SCOPE_NETWORK, (), peer).allowed)

    def test_lan_client_is_narrower_than_private(self) -> None:
        for address in ("10.0.0.5", "172.16.0.1", "192.168.1.1", "::ffff:10.0.0.5"):
            self.assertTrue(is_lan_client(address), address)
        for address in ("127.0.0.1", "169.254.1.1", "8.8.8.8", "100.64.0.1", "::1", "", None):
            self.assertFalse(is_lan_client(address), address)
        self.assertTrue(is_private_client("169.254.1.1"))  # Faz 10 işlevi değişmedi


class NetworkThrottleTests(unittest.TestCase):
    """K6: giriş sınırı ağa göre — sahte saatle."""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.throttle = PanelThrottle(clock=self.clock, verify_wait_seconds=WAIT)
        self.calls = 0

    def wrong(self) -> bool:
        self.calls += 1
        return False

    def right(self) -> bool:
        self.calls += 1
        return True

    def hammer(self, address: str, seconds: float, step: float = 1.0) -> int:
        """Bir adresten ``seconds`` boyunca her ``step`` saniyede yanlış parola dener."""
        failures = 0
        elapsed = 0.0
        while elapsed < seconds:
            failures += self.throttle.attempt(address, self.wrong).code == "hatali"
            self.clock.advance(step)
            elapsed += step
        return failures

    def test_one_address_cannot_lock_out_other_addresses(self) -> None:
        # Tek adres bir gün boyunca saniyede bir dener: yalnız kendisi kilitlenir.
        bad = "192.168.1.66"
        failures = self.hammer(bad, 6 * 3600.0)
        self.assertGreaterEqual(failures, remote_access.SUSTAINED_FAILURE_LIMIT)
        self.assertEqual(0, self.throttle.global_trip_count)
        self.assertFalse(self.throttle.take_global_alarm())
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        # Kötü adresin kendisi kilitlidir ve uyarı üretilmiştir.
        self.assertGreater(self.throttle.wait_seconds(bad), 0)
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertTrue(self.throttle.take_client_alarm())
        # Hiç giriş yapmamış başka bir adres, bu bilgisayar ve tanınan adres serbesttir.
        self.assertEqual(0, self.throttle.wait_seconds("192.168.1.20"))
        self.assertTrue(self.throttle.attempt("192.168.1.20", self.right).ok)
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)
        # Kötü adres saatte en çok ~12 deneme yapabildi (20 + 6 saat × 12).
        self.assertLessEqual(failures, remote_access.SUSTAINED_FAILURE_LIMIT + 6 * 12 + 1)

    def test_one_address_contributes_at_most_its_share_to_the_network_window(self) -> None:
        share = remote_access.NETWORK_SHARE_PER_CLIENT
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        self.assertLess(share * 3, limit)  # üç adres yetmez, dördüncü gerekir
        self.hammer("192.168.1.66", 3600.0)
        # Üç ayrı kişinin ikişer yanlış yazımı (toplam pay 5 + 6 = 11 < 20).
        for index in range(3):
            for _ in range(2):
                self.assertEqual("hatali", self.throttle.attempt(f"192.168.1.{30 + index}", self.wrong).code)
                self.clock.advance(61)
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertTrue(self.throttle.attempt("192.168.1.99", self.right).ok)

    def test_one_address_cannot_trip_the_short_window_alone(self) -> None:
        failures = self.hammer("10.1.1.1", remote_access.GLOBAL_WINDOW_SECONDS, step=0.05)
        self.assertLessEqual(failures, remote_access.GLOBAL_FAILURE_LIMIT)
        self.assertEqual(0, self.throttle.global_trip_count)
        self.assertEqual(0, self.throttle.global_lockout_remaining)

    def test_network_lock_spares_loopback_and_recognised_addresses(self) -> None:
        teacher = "192.168.1.20"
        self.assertFalse(self.throttle.is_recognized(teacher))
        self.assertTrue(self.throttle.attempt(teacher, self.right).ok)
        self.assertTrue(self.throttle.is_recognized(teacher))
        self.assertFalse(self.throttle.is_recognized("127.0.0.1"))  # geri döngü zaten muaftır
        for index in range(remote_access.GLOBAL_FAILURE_LIMIT + 1):
            self.throttle.attempt(f"10.0.9.{index}", self.wrong)
        self.assertTrue(self.throttle.take_global_alarm())
        self.assertEqual(remote_access.GLOBAL_LOCKOUT_SECONDS, self.throttle.global_lockout_remaining)
        # Tanınmayan adres kilitlidir (doğru parolayla bile).
        self.assertEqual("kilitli", self.throttle.attempt("192.168.1.21", self.right).code)
        self.assertEqual(remote_access.GLOBAL_LOCKOUT_SECONDS, self.throttle.wait_seconds("192.168.1.21"))
        # Tanınan adres ve bu bilgisayar etkilenmez.
        self.assertEqual(0, self.throttle.wait_seconds(teacher))
        self.assertTrue(self.throttle.attempt(teacher, self.right).ok)
        self.assertEqual(0, self.throttle.wait_seconds("127.0.0.1"))
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)

    def test_recognised_address_keeps_its_own_backoff_and_own_lock(self) -> None:
        teacher = "192.168.1.20"
        self.assertTrue(self.throttle.attempt(teacher, self.right).ok)
        for _ in range(remote_access.PANEL_FREE_FAILURES):
            self.assertEqual("hatali", self.throttle.attempt(teacher, self.wrong).code)
        self.assertEqual("bekle", self.throttle.attempt(teacher, self.right).code)
        # Tanınan adresin hataları ağ sayaçlarına katılmaz…
        failures = self.hammer(teacher, 2 * 3600.0)
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertTrue(self.throttle.attempt("192.168.1.77", self.right).ok)
        # …ama 24 saatte 20 hatadan sonra kendisi kilitlenir.
        self.assertGreater(failures + remote_access.PANEL_FREE_FAILURES, remote_access.SUSTAINED_FAILURE_LIMIT)
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertGreater(self.throttle.wait_seconds(teacher), 0)

    def test_recognised_set_is_bounded_and_expires(self) -> None:
        limit = remote_access.MAX_RECOGNIZED_CLIENTS
        for index in range(limit + 5):
            self.assertTrue(self.throttle.attempt(f"10.3.0.{index + 1}", self.right).ok)
            self.clock.advance(1)
        self.assertEqual(limit, len(self.throttle._recognized))
        self.assertFalse(self.throttle.is_recognized("10.3.0.1"))  # en eski düştü
        self.assertTrue(self.throttle.is_recognized(f"10.3.0.{limit + 5}"))
        self.clock.advance(remote_access.RECOGNIZED_FORGET_SECONDS)
        self.assertFalse(self.throttle.is_recognized(f"10.3.0.{limit + 5}"))
        self.assertEqual(limit - 1, len(self.throttle._recognized))

    def test_forget_recognised_on_password_change_and_reset_keeps_them(self) -> None:
        self.assertTrue(self.throttle.attempt("10.3.0.1", self.right).ok)
        self.throttle.reset()
        self.assertTrue(self.throttle.is_recognized("10.3.0.1"))
        self.assertEqual(1, self.throttle.forget_recognized())
        self.assertFalse(self.throttle.is_recognized("10.3.0.1"))

    def test_distributed_guessing_is_limited_and_alarmed(self) -> None:
        # 250 adres, her biri 5 serbest hakkını seyrek tempoyla kullanır: kısa
        # pencere dolmaz, ama 24 saatlik paylı toplam 20'de ağ kilidi başlar.
        limit = remote_access.SUSTAINED_FAILURE_LIMIT
        tried = 0
        codes: list[str] = []
        for index in range(250 * 5):
            address = f"10.20.{index // 5 // 250}.{index // 5 % 250 + 1}"
            code = self.throttle.attempt(address, self.wrong).code
            codes.append(code)
            tried += code == "hatali"
            self.clock.advance(7.0)
        elapsed = 250 * 5 * 7.0
        self.assertEqual(["hatali"] * limit, codes[:limit])
        self.assertEqual("kilitli", codes[limit])
        self.assertLessEqual(tried, limit + int(elapsed // remote_access.GLOBAL_LOCKOUT_SECONDS) + 1)
        self.assertEqual(tried, self.calls)
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertFalse(self.throttle.take_global_alarm())
        # Bu sırada bu bilgisayardan giriş açık kalır.
        self.assertTrue(self.throttle.attempt("127.0.0.1", self.right).ok)

    def test_sustained_alarm_tells_network_lock_from_one_address_lock(self) -> None:
        # Tek adres kendi sınırını aştı: yalnız o adres kilitlenir.
        self.hammer("192.168.1.66", 6 * 3600.0)
        self.assertEqual(remote_access.SUSTAINED_KIND_CLIENT, self.throttle.take_sustained_alarm_kind())
        self.assertIsNone(self.throttle.take_sustained_alarm_kind())
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        # Bu bilgisayarın kendi kilidi de "tek adres" türündedir.
        other = PanelThrottle(clock=self.clock, verify_wait_seconds=WAIT)
        self.throttle = other
        self.hammer("127.0.0.1", 6 * 3600.0)
        self.assertEqual(remote_access.SUSTAINED_KIND_CLIENT, other.take_sustained_alarm_kind())
        # Dört adrese dağılmış denemeler ağ kilidini kurar.
        spread = PanelThrottle(clock=self.clock, verify_wait_seconds=WAIT)
        for index in range(4):
            for _ in range(remote_access.NETWORK_SHARE_PER_CLIENT):
                spread.attempt(f"10.30.0.{index + 1}", self.wrong)
                self.clock.advance(30.0)
        # Yirminci hata (dördüncü adresin payı içindeki son hatası) ağ kilidini kurar.
        self.assertEqual("kilitli", spread.attempt("10.30.0.99", self.wrong).code)
        self.assertEqual(remote_access.SUSTAINED_KIND_NETWORK, spread.take_sustained_alarm_kind())
        self.assertGreater(spread.global_lockout_remaining, 0)
        self.assertFalse(spread.take_sustained_alarm())

    def test_fast_distributed_guessing_trips_the_short_window(self) -> None:
        for index in range(remote_access.GLOBAL_FAILURE_LIMIT + 1):
            self.assertEqual("hatali", self.throttle.attempt(f"10.21.0.{index + 1}", self.wrong).code)
        self.assertTrue(self.throttle.take_global_alarm())
        self.assertEqual("kilitli", self.throttle.attempt("10.21.0.200", self.wrong).code)
        self.assertEqual(remote_access.GLOBAL_FAILURE_LIMIT + 1, self.calls)

    def test_loopback_failures_never_lock_the_network(self) -> None:
        self.hammer("127.0.0.1", 6 * 3600.0)
        self.assertTrue(self.throttle.take_sustained_alarm())
        self.assertGreater(self.throttle.wait_seconds("127.0.0.1"), 0)
        self.assertEqual(0, self.throttle.global_lockout_remaining)
        self.assertEqual(0, self.throttle.wait_seconds("192.168.1.20"))
        self.assertTrue(self.throttle.attempt("192.168.1.20", self.right).ok)

    def test_own_lock_table_is_bounded(self) -> None:
        with mock.patch.object(remote_access, "MAX_TRACKED_CLIENTS", 4):
            for index in range(12):
                self.throttle._lock_key(f"10.22.0.{index + 1}", self.clock())
                self.clock.advance(1)
        self.assertEqual(4, len(self.throttle._key_locks))
        self.assertIn("10.22.0.12", self.throttle._key_locks)


class SessionPruneTests(unittest.TestCase):
    def test_remove_where_closes_only_matching_sessions(self) -> None:
        store = SessionStore(clock=FakeClock())
        local = store.create("127.0.0.1")
        first = store.create("192.168.1.20")
        second = store.create("192.168.1.21")
        generation = store.generation
        self.assertEqual({"127.0.0.1", "192.168.1.20", "192.168.1.21"}, set(store.clients()))
        self.assertEqual(1, store.remove_where(lambda session: session.client == "192.168.1.21"))
        self.assertIsNone(store.get(second.session_id, "192.168.1.21"))
        self.assertIsNotNone(store.get(first.session_id, "192.168.1.20"))
        self.assertIsNotNone(store.get(local.session_id, "127.0.0.1"))
        self.assertEqual(generation, store.generation)  # kuşak ilerlemez

        def broken(session: object) -> bool:
            raise RuntimeError("yüklem bozuk")

        # Yüklem hata verirse oturum güvenli tarafta kapanır.
        self.assertEqual(2, store.remove_where(broken))
        self.assertEqual(0, store.count())


class LocalAddressTests(unittest.TestCase):
    def test_windows_address_table_parser(self) -> None:
        def row(address: str, mask: str, kind: int = 1) -> bytes:
            return struct.pack(
                "<4sI4sIIHH",
                bytes(int(part) for part in address.split(".")),
                7,
                bytes(int(part) for part in mask.split(".")),
                1,
                65535,
                0,
                kind,
            )

        rows = [
            row("192.168.1.10", "255.255.255.0"),
            row("127.0.0.1", "255.0.0.0"),
            row("10.4.5.6", "255.255.0.0"),
            row("169.254.7.7", "255.255.0.0"),
            row("8.8.4.4", "255.255.255.0"),
            row("172.16.9.9", "255.0.255.0"),  # bitişik olmayan maske
            row("192.168.50.2", "255.255.255.0", kind=0x0008),  # bağlantısı kesik
            row("192.168.60.2", "255.255.255.0", kind=0x0040),  # siliniyor
        ]
        table = struct.pack("<I", len(rows)) + b"".join(rows)
        pairs = remote_access._parse_ipaddr_table(table)
        self.assertIn(("192.168.1.10", 24), pairs)
        self.assertIn(("172.16.9.9", None), pairs)
        self.assertNotIn("192.168.50.2", [address for address, _ in pairs])
        interfaces = remote_access._lan_interfaces(pairs)
        self.assertEqual(
            [("10.4.5.6", 16), ("172.16.9.9", None), ("192.168.1.10", 24)],
            [(item.address, item.prefix) for item in interfaces],
        )
        self.assertEqual("192.168.1.0/24", interfaces[2].network)
        self.assertIsNone(interfaces[1].network)
        # Kırpılmış ya da boş tablo istisna üretmez.
        self.assertEqual([], remote_access._parse_ipaddr_table(b""))
        self.assertEqual([], remote_access._parse_ipaddr_table(b"\x05\x00"))
        self.assertEqual(1, len(remote_access._parse_ipaddr_table(struct.pack("<I", 9) + rows[0] + b"\x01")))

    def test_linux_ip_and_fib_trie_parsers(self) -> None:
        output = (
            "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever\n"
            "2: enp3s0    inet 192.168.1.10/24 brd 192.168.1.255 scope global dynamic enp3s0\\  valid_lft 80000sec\n"
            "3: wlan0    inet 10.0.0.7/8 brd 10.255.255.255 scope global wlan0\n"
            "4: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\n"
        )
        pairs = remote_access._parse_ip_addr_output(output)
        self.assertEqual(
            [("127.0.0.1", 8), ("192.168.1.10", 24), ("10.0.0.7", 8), ("172.17.0.1", 16)], pairs
        )
        self.assertEqual(
            ["10.0.0.7", "172.17.0.1", "192.168.1.10"],
            [item.address for item in remote_access._lan_interfaces(pairs)],
        )
        trie = (
            "Main:\n"
            "  +-- 0.0.0.0/0 3 0 5\n"
            "     |-- 0.0.0.0\n"
            "        /0 universe UNICAST\n"
            "     +-- 127.0.0.0/8 2 0 2\n"
            "        |-- 127.0.0.1\n"
            "           /32 host LOCAL\n"
            "     +-- 192.168.1.0/24 2 0 2\n"
            "        |-- 192.168.1.0\n"
            "           /24 link UNICAST\n"
            "        |-- 192.168.1.10\n"
            "           /32 host LOCAL\n"
            "        |-- 192.168.1.255\n"
            "           /32 link BROADCAST\n"
        )
        self.assertEqual(
            [("127.0.0.1", None), ("192.168.1.10", None)], remote_access._parse_fib_trie(trie)
        )
        self.assertEqual([], remote_access._parse_ip_addr_output(""))
        self.assertEqual([], remote_access._parse_fib_trie("bozuk\n|-- x\n"))

    def test_local_interfaces_never_raise_and_return_only_lan_addresses(self) -> None:
        # Gerçek sistem çağrısı (salt okunur; soket açmaz, ağa veri göndermez).
        interfaces = local_ipv4_interfaces()
        self.assertIsInstance(interfaces, tuple)
        for item in interfaces:
            self.assertTrue(is_lan_client(item.address), item.address)
            self.assertEqual(item.address, validate_bind_address(item.address))
        self.assertEqual(tuple(item.address for item in interfaces), local_ipv4_addresses())
        with mock.patch.object(remote_access, "_parse_ipaddr_table", side_effect=RuntimeError), mock.patch.object(
            remote_access, "_linux_address_pairs", side_effect=RuntimeError
        ):
            self.assertEqual((), local_ipv4_interfaces())

    def test_address_listing_uses_no_socket_or_outbound_call(self) -> None:
        # "UDP soketi açıp dış adrese bağlan" hilesi dâhil hiçbir ağ çağrısı yok.
        tree = ast.parse(Path(remote_access.__file__).read_text(encoding="utf-8"))
        names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        names |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        for forbidden in ("socket", "create_connection", "connect", "connect_ex", "sendto", "getaddrinfo", "gethostbyname", "gethostname"):
            self.assertNotIn(forbidden, names)


class ModuleIsolationTests(unittest.TestCase):
    NETWORK_MODULES = {
        "socket", "socketserver", "http", "ssl", "select", "selectors", "asyncio", "urllib",
    }

    def test_source_imports_no_network_module(self) -> None:
        tree = ast.parse(Path(remote_access.__file__).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(set(), imported & self.NETWORK_MODULES)

    def test_importing_module_loads_no_server_module(self) -> None:
        import subprocess

        code = (
            "import sys\n"
            "import okul_zili.remote_access\n"
            "bad = [n for n in ('http.server', 'socketserver', 'okul_zili.remote_panel') "
            "if n in sys.modules]\n"
            "print(','.join(bad))\n"
        )
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(Path(remote_access.__file__).resolve().parents[1])
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
            env=environment,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout.strip())


class RecognitionRaceTests(unittest.TestCase):
    def test_login_verified_before_a_password_change_is_not_recognized(self) -> None:
        throttle = PanelThrottle(clock=FakeClock())

        def check() -> bool:
            throttle.forget_recognized()  # doğrulama sürerken parola değişti
            return True

        self.assertTrue(throttle.attempt("10.0.0.5", check).ok)
        self.assertFalse(throttle.is_recognized("10.0.0.5"))
        throttle.attempt("10.0.0.5", lambda: True)
        self.assertTrue(throttle.is_recognized("10.0.0.5"))


if __name__ == "__main__":
    unittest.main()
