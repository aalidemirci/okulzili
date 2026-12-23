from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from okul_zili.config import ConfigError, ConfigRepository, ensure_current_schema
from okul_zili.defaults import default_config
from okul_zili.domain import CURRENT_SCHEMA_VERSION, EventType


class ConfigTests(unittest.TestCase):
    def test_current_schema_is_accepted(self) -> None:
        raw = default_config().to_dict()
        self.assertIs(raw, ensure_current_schema(raw))

    def test_old_schema_is_rejected_without_migration(self) -> None:
        for old_version in (1, 3, 5, CURRENT_SCHEMA_VERSION + 1):
            raw = default_config().to_dict()
            raw["schema_version"] = old_version
            with self.assertRaises(ConfigError):
                ensure_current_schema(raw)

    def test_atomic_round_trip_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repo = ConfigRepository(path)
            config = default_config()
            repo.save(config)
            loaded = repo.load()
            self.assertEqual(config.to_dict(), loaded.to_dict())
            repo.save(config)
            self.assertTrue(path.with_suffix(".json.bak").exists())
            parsed = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(CURRENT_SCHEMA_VERSION, parsed["schema_version"])

    def test_corrupt_primary_recovers_from_last_good_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repo = ConfigRepository(path)
            config = replace(default_config(), school_name="Sağlam Okul")
            repo.save(config)
            repo.save(config)
            path.write_text("{bozuk", encoding="utf-8")
            recovered = repo.load()
            self.assertEqual("Sağlam Okul", recovered.school_name)
            self.assertEqual(config.to_dict(), json.loads(path.read_text(encoding="utf-8")))
            self.assertIsNotNone(repo.recovery_note)
            quarantined = [
                item for item in path.parent.iterdir() if "bozuk" in item.name
            ]
            self.assertEqual(1, len(quarantined))

    def test_unreadable_config_and_backup_fall_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            backup = path.with_suffix(".json.bak")
            path.write_text("{bozuk", encoding="utf-8")
            backup.write_text("{o da bozuk", encoding="utf-8")
            repo = ConfigRepository(path)
            recovered = repo.load()
            self.assertEqual(default_config().school_name, recovered.school_name)
            self.assertIsNotNone(repo.recovery_note)
            # Hem ana dosya hem yedek incelenebilir kopya olarak kenara alınır.
            quarantined = sorted(
                item.name for item in path.parent.iterdir() if "bozuk-" in item.name
            )
            self.assertEqual(2, len(quarantined))
            # Kurtarma, son yedeğin üzerine yazmaz: içerik olduğu gibi kalır.
            self.assertEqual("{o da bozuk", backup.read_text(encoding="utf-8"))
            # Uygulama tekrar açılabilir durumda: ana dosya artık geçerli.
            self.assertEqual(
                CURRENT_SCHEMA_VERSION,
                json.loads(path.read_text(encoding="utf-8"))["schema_version"],
            )

    def test_v6_file_splits_manual_events_into_extra_events(self) -> None:
        # v6 → v7 ayrıştırması: elle eklenen olaylar haftalık listeden
        # extra_events'e taşınır; veri kaybı olmaz, dosya karantinaya düşmez.
        raw = default_config().to_dict()
        raw["schema_version"] = 6
        del raw["extra_events"]
        announcement = {
            "at": "09:45:00",
            "event_type": "anons",
            "label": "Bayrak töreni anonsu",
            "sound_id": "anons",
            "session": "normal",
            "sequence": 0,
        }
        raw["weekly_schedule"]["0"] = sorted(
            [*raw["weekly_schedule"]["0"], announcement], key=lambda item: str(item["at"])
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            repo = ConfigRepository(path)
            loaded = repo.load()
        self.assertIsNone(repo.recovery_note)
        self.assertEqual(CURRENT_SCHEMA_VERSION, loaded.schema_version)
        self.assertEqual([], loaded.validate())
        self.assertEqual(("Bayrak töreni anonsu",), tuple(item.label for item in loaded.extra_events[0]))
        self.assertFalse(
            any(item.event_type is EventType.ANNOUNCEMENT for item in loaded.weekly_schedule[0])
        )
        self.assertIn(loaded.extra_events[0][0], loaded.combined_weekly(0))

    def test_corrupt_v6_event_list_is_quarantined_not_crashing(self) -> None:
        # 6.7: elle bozulmuş v6 dosyası (olay listesinde nesne olmayan öğe)
        # açılışta AttributeError ile çökmek yerine karantina zincirine düşer.
        raw = default_config().to_dict()
        raw["schema_version"] = 6
        del raw["extra_events"]
        raw["weekly_schedule"]["0"] = ["bozuk"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            repo = ConfigRepository(path)
            recovered = repo.load()
            self.assertEqual(CURRENT_SCHEMA_VERSION, recovered.schema_version)
            self.assertIsNotNone(repo.recovery_note)
            self.assertTrue(any("bozuk-" in item.name for item in path.parent.iterdir()))

    def test_old_schema_file_is_quarantined_and_replaced_with_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            raw = default_config().to_dict()
            raw["schema_version"] = 3
            path.write_text(json.dumps(raw), encoding="utf-8")
            repo = ConfigRepository(path)
            recovered = repo.load()
            self.assertEqual(CURRENT_SCHEMA_VERSION, recovered.schema_version)
            self.assertIsNotNone(repo.recovery_note)

    def test_sound_path_cannot_escape_data_directory(self) -> None:
        config = replace(default_config(), sounds={"ders": "../gizli.wav"})
        self.assertTrue(any("dışında" in error for error in config.validate()))

    def test_announcement_device_round_trip_and_selection(self) -> None:
        config = replace(default_config(), announcement_device="anons-karti")
        restored = type(config).from_dict(config.to_dict())
        from okul_zili.domain import EventType

        self.assertEqual("anons-karti", restored.device_for(EventType.ANNOUNCEMENT))
        self.assertEqual("anons-karti", restored.device_for(EventType.CEREMONY))
        self.assertEqual("varsayilan", restored.device_for(EventType.LESSON_START))

    def test_event_type_grace_is_validated_and_round_trips(self) -> None:
        config = replace(
            default_config(), grace_seconds_by_type={"toren": 300, "anons": 180}
        )
        restored = type(config).from_dict(config.to_dict())
        self.assertEqual(config.grace_seconds_by_type, restored.grace_seconds_by_type)
        invalid = replace(default_config(), grace_seconds_by_type={"bilinmeyen": 10})
        self.assertTrue(any("Bilinmeyen" in item for item in invalid.validate()))

    def test_time_check_flag_round_trips_and_defaults_off(self) -> None:
        config = default_config()
        self.assertFalse(config.time_check_enabled)
        enabled = replace(config, time_check_enabled=True)
        restored = type(config).from_dict(enabled.to_dict())
        self.assertTrue(restored.time_check_enabled)


class ConfigConcurrencyTests(unittest.TestCase):
    """9.2 (U7): eşzamanlı kayıt, benzersiz geçici ad ve hata sarmalama."""

    @staticmethod
    def _temporaries(path: Path) -> list[str]:
        return sorted(item.name for item in path.parent.iterdir() if item.name.endswith(".tmp"))

    def test_concurrent_saves_never_raise_and_leave_valid_files(self) -> None:
        # Gerçek iş parçacıkları: 6 x 40 kayıt. Düzeltmeden önce sabit ".tmp"
        # adı yüzünden Windows'ta PermissionError/FileNotFoundError çıkıyordu.
        thread_count, rounds = 6, 40
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            shared = ConfigRepository(path)
            base = default_config()
            written: list[dict] = []
            failures: list[BaseException] = []
            guard = threading.Lock()
            barrier = threading.Barrier(thread_count)

            def worker(index: int) -> None:
                # Yarısı ortak depoyu, yarısı aynı yola kurulmuş kendi deposunu
                # kullanır: kilit nesneye değil dosya yoluna bağlı olmalıdır.
                repo = shared if index % 2 == 0 else ConfigRepository(path)
                try:
                    barrier.wait(timeout=30)
                    for step in range(rounds):
                        config = replace(base, school_name=f"Okul {index}-{step}")
                        with guard:
                            written.append(config.to_dict())
                        repo.save(config)
                except BaseException as exc:  # noqa: BLE001 - test her hatayı toplar
                    with guard:
                        failures.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(thread_count)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=120)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual([], failures)
            self.assertEqual(thread_count * rounds, len(written))

            final = json.loads(path.read_text(encoding="utf-8"))
            backup = json.loads(path.with_suffix(".json.bak").read_text(encoding="utf-8"))
            self.assertIn(final, written)
            self.assertIn(backup, written)
            # Yedek, son kayıttan bir önceki kopyadır; ikisi aynı olamaz.
            self.assertNotEqual(final["school_name"], backup["school_name"])
            self.assertEqual([], self._temporaries(path))
            self.assertEqual(final, ConfigRepository(path).load().to_dict())

    def test_repositories_for_same_path_share_one_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            first, second = ConfigRepository(path), ConfigRepository(Path(str(path)))
            other = ConfigRepository(Path(directory) / "baska.json")
            self.assertIs(first._lock, second._lock)
            self.assertIsNot(first._lock, other._lock)

    @staticmethod
    def _link_directory(target: Path, link: Path) -> bool:
        """Klasöre bağlantı kurar: önce simgesel bağlantı, Windows'ta junction."""
        try:
            os.symlink(target, link, target_is_directory=True)
            return True
        except (OSError, NotImplementedError):
            pass
        if os.name != "nt":
            return False
        try:
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
            return True
        except (ImportError, AttributeError, OSError):
            return False

    @staticmethod
    def _unlink_directory(link: Path) -> None:
        for remover in (os.unlink, os.rmdir):
            try:
                remover(link)
                return
            except OSError:
                continue

    def test_linked_directory_spelling_shares_one_lock(self) -> None:
        # Aynı dosyaya bağlantı/junction üzerinden ulaşan depo ayrı kilit
        # almamalıdır (yalnız abspath kullanılırken alıyordu). Dosya henüz
        # yokken de, yazıldıktan sonra da aynı anahtar üretilmelidir.
        with tempfile.TemporaryDirectory() as directory:
            real_dir = Path(directory) / "gercek"
            real_dir.mkdir()
            link_dir = Path(directory) / "baglanti"
            if not self._link_directory(real_dir, link_dir):
                self.skipTest("Bu ortamda klasör bağlantısı kurulamıyor.")
            try:
                direct = ConfigRepository(real_dir / "ayarlar.json")
                linked = ConfigRepository(link_dir / "ayarlar.json")
                self.assertIs(direct._lock, linked._lock)
                direct.save(replace(default_config(), school_name="Bağlantı Okulu"))
                self.assertIs(direct._lock, ConfigRepository(link_dir / "ayarlar.json")._lock)
                self.assertEqual("Bağlantı Okulu", linked.load().school_name)
            finally:
                self._unlink_directory(link_dir)

    def test_relative_spelling_shares_lock_with_absolute(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            absolute = ConfigRepository(path)
            previous = os.getcwd()
            os.chdir(directory)
            try:
                relative = ConfigRepository(Path("ayarlar.json"))
                dotted = ConfigRepository(Path(directory) / "alt" / ".." / "ayarlar.json")
            finally:
                os.chdir(previous)
            self.assertIs(absolute._lock, relative._lock)
            self.assertIs(absolute._lock, dotted._lock)

    @unittest.skipUnless(os.name == "nt", "8.3 kısa ad yalnız Windows'ta vardır.")
    def test_windows_short_name_spelling_shares_one_lock(self) -> None:
        import ctypes

        with tempfile.TemporaryDirectory() as directory:
            long_dir = Path(directory) / "uzun adli ayar klasoru"
            long_dir.mkdir()
            buffer = ctypes.create_unicode_buffer(1024)
            length = ctypes.windll.kernel32.GetShortPathNameW(str(long_dir), buffer, 1024)
            short_dir = buffer.value if 0 < length < 1024 else ""
            if not short_dir or os.path.normcase(short_dir) == os.path.normcase(str(long_dir)):
                self.skipTest("Bu birimde 8.3 kısa ad üretimi kapalı.")
            direct = ConfigRepository(long_dir / "ayarlar.json")
            short = ConfigRepository(Path(short_dir) / "ayarlar.json")
            self.assertIs(direct._lock, short._lock)

    def test_unresolvable_path_falls_back_to_absolute_key(self) -> None:
        # realpath hata verse bile depo kurulabilmeli ve aynı yol aynı kilidi almalı.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            with mock.patch("okul_zili.config.os.path.realpath", side_effect=OSError(5, "x")):
                first, second = ConfigRepository(path), ConfigRepository(path)
            self.assertIs(first._lock, second._lock)

    def test_cleanup_failure_surfaces_as_config_error(self) -> None:
        # Windows'ta geçici dosya başka bir tutamaçta açıkken unlink
        # PermissionError verir; bu, asıl hatanın yerine ham olarak çıkmamalı.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repo = ConfigRepository(path)
            original = replace(default_config(), school_name="İlk Kayıt")
            repo.save(original)
            with mock.patch(
                "okul_zili.config.os.replace", side_effect=PermissionError(13, "erişim engellendi")
            ), mock.patch.object(
                Path, "unlink", side_effect=PermissionError(13, "dosya kullanımda")
            ) as unlink:
                with self.assertRaises(ConfigError) as caught:
                    repo.save(replace(original, school_name="İkinci Kayıt"))
            self.assertTrue(unlink.called)
            self.assertIn("erişim engellendi", str(caught.exception))
            self.assertIsInstance(caught.exception.__cause__, PermissionError)
            # Ana dosya dokunulmadan kalır (atomiklik).
            self.assertEqual("İlk Kayıt", json.loads(path.read_text(encoding="utf-8"))["school_name"])

    def test_every_os_failure_in_save_is_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repo = ConfigRepository(path)
            config = default_config()
            repo.save(config)
            targets = {
                "klasör oluşturma": mock.patch.object(Path, "mkdir", side_effect=PermissionError(13, "x")),
                "yedek kopyası": mock.patch("okul_zili.config.shutil.copy2", side_effect=PermissionError(13, "x")),
                "geçici dosya açma": mock.patch.object(Path, "open", side_effect=PermissionError(13, "x")),
                "fsync": mock.patch("okul_zili.config.os.fsync", side_effect=OSError(5, "x")),
                "yer değiştirme": mock.patch("okul_zili.config.os.replace", side_effect=PermissionError(13, "x")),
            }
            for label, patcher in targets.items():
                with self.subTest(label):
                    with patcher:
                        with self.assertRaises(ConfigError):
                            repo.save(config)
                    self.assertEqual([], self._temporaries(path))
            self.assertEqual(config.to_dict(), json.loads(path.read_text(encoding="utf-8")))

    def test_failed_write_removes_its_own_temporary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repo = ConfigRepository(path)
            with mock.patch("okul_zili.config.os.replace", side_effect=OSError(5, "x")):
                with self.assertRaises(ConfigError):
                    repo.save(default_config())
            self.assertEqual([], list(path.parent.iterdir()))

    def test_stale_temporaries_are_swept_but_fresh_and_foreign_files_stay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            old = time.time() - 2 * 3600
            stale_unique = path.with_name("ayarlar.json.4242-0a1b2c3d4e5f.tmp")
            stale_legacy = path.with_name("ayarlar.json.tmp")
            fresh = path.with_name("ayarlar.json.4243-ffffffffffff.tmp")
            foreign_tmp = path.with_name("baska.json.tmp")
            quarantined = path.with_name("ayarlar.json.bozuk-20260101-000000")
            for item in (stale_unique, stale_legacy, fresh, foreign_tmp, quarantined):
                item.write_text("yarım", encoding="utf-8")
            for item in (stale_unique, stale_legacy, foreign_tmp, quarantined):
                os.utime(item, (old, old))
            repo = ConfigRepository(path)
            repo.save(default_config())
            self.assertFalse(stale_unique.exists())
            self.assertFalse(stale_legacy.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(foreign_tmp.exists())
            self.assertTrue(quarantined.exists())
            # Yükleme de süpürür.
            os.utime(fresh, (old, old))
            repo.load()
            self.assertFalse(fresh.exists())

    def test_sweep_failure_does_not_block_save(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            stale = path.with_name("ayarlar.json.1-aaaaaaaaaaaa.tmp")
            stale.write_text("yarım", encoding="utf-8")
            old = time.time() - 2 * 3600
            os.utime(stale, (old, old))
            repo = ConfigRepository(path)
            with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "kullanımda")):
                repo.save(default_config())
            self.assertTrue(stale.exists())
            self.assertEqual(
                CURRENT_SCHEMA_VERSION,
                json.loads(path.read_text(encoding="utf-8"))["schema_version"],
            )


class MissingConfigRecoveryTests(unittest.TestCase):
    def test_deleted_settings_come_back_from_the_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            repository = ConfigRepository(path)
            for name in ("Örnek Lisesi", "Örnek Anadolu Lisesi"):
                repository.save(replace(default_config(), school_name=name))
            path.unlink()
            fresh = ConfigRepository(path)
            self.assertEqual("Örnek Lisesi", fresh.load().school_name)
            self.assertIn("yedekten", fresh.recovery_note or "")
            self.assertTrue(path.exists())

    def test_unreadable_backup_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ayarlar.json"
            path.with_suffix(".json.bak").write_text("{bozuk", encoding="utf-8")
            self.assertEqual(default_config().school_name, ConfigRepository(path).load().school_name)


if __name__ == "__main__":
    unittest.main()
