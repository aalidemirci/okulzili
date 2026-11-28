from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

from okul_zili import remote_access
from okul_zili.remote_access import (
    DEFAULT_PORT,
    FILE_NAME,
    PanelThrottle,
    PasswordRecord,
    RemoteAccessError,
    RemoteAccessRepository,
    SessionStore,
    generate_password,
    is_guessable_password,
    is_loopback_client,
    is_private_client,
    throttle_key,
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
            {"schema_version", "enabled", "port", "bind_host", "password", "password_changed_at"},
            set(raw),
        )
        self.assertEqual(1, raw["schema_version"])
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
        for version in (0, 2, 99, "1", 1.0, True, None, -1):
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
        self.assertEqual(remote_access.GLOBAL_LOCKOUT_SECONDS, self.throttle.global_lockout_remaining)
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


if __name__ == "__main__":
    unittest.main()
