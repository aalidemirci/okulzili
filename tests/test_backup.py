from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import unittest
import zipfile
import zlib

from unittest import mock

from okul_zili.audit_trail import FILE_NAME as AUDIT_TRAIL_FILE_NAME, AuditTrail
from okul_zili.backup import BackupError, export_bundle, import_bundle
from okul_zili.defaults import default_config
from okul_zili.remote_access import FILE_NAME as REMOTE_ACCESS_FILE_NAME
from tests.helpers import write_wave


class BackupTests(unittest.TestCase):
    def test_export_import_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_dir = root / "kaynak"
            target_dir = root / "hedef"
            config = default_config()
            for relative in config.sounds.values():
                write_wave(source_dir / relative)
            bundle = root / "okul.okulzili"
            export_bundle(config, source_dir, bundle)
            restored = import_bundle(bundle, target_dir)
            self.assertEqual(config.to_dict(), restored.to_dict())
            self.assertTrue((target_dir / "sesler" / "ogretmen.wav").is_file())

    def test_failed_commit_rolls_back_replaced_sound_files(self) -> None:
        # 8.8: ayar kaydı düşerse sesler yeni, ayar eski kalmamalı.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_dir = root / "kaynak"
            target_dir = root / "hedef"
            config = default_config()
            for relative in config.sounds.values():
                write_wave(source_dir / relative)
            bundle = root / "okul.okulzili"
            export_bundle(config, source_dir, bundle)
            existing = target_dir / "sesler" / "ogretmen.wav"
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"ESKI")

            def failing_commit(_config: object) -> None:
                raise OSError("disk dolu")

            with self.assertRaises(BackupError) as caught:
                import_bundle(bundle, target_dir, commit=failing_commit)
            self.assertIn("geri alındı", str(caught.exception))
            self.assertEqual(b"ESKI", existing.read_bytes())
            # Yedekle gelen yeni dosyalar da temizlenir; yarım geri yükleme kalmaz.
            self.assertFalse((target_dir / "sesler" / "ogrenci.wav").exists())
            self.assertFalse(any(item.name.startswith("yedek-") for item in target_dir.iterdir()))

    def test_successful_commit_is_called_with_restored_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / "kaynak" / relative)
            bundle = root / "okul.okulzili"
            export_bundle(config, root / "kaynak", bundle)
            seen: list[object] = []
            restored = import_bundle(bundle, root / "hedef", commit=seen.append)
            self.assertEqual([restored], seen)

    def test_oversized_bundle_is_rejected_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / "kaynak" / relative)
            bundle = root / "okul.okulzili"
            export_bundle(config, root / "kaynak", bundle)
            with mock.patch("okul_zili.backup.MAX_BUNDLE_BYTES", 16):
                with self.assertRaises(BackupError) as caught:
                    import_bundle(bundle, root / "hedef")
            self.assertIn("çok büyük", str(caught.exception))

    def test_modified_bundle_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "bozuk.okulzili"
            manifest = {"format": 1, "files": {"ayarlar.json": "0" * 64}}
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("ayarlar.json", "{}")
                archive.writestr("manifest.json", json.dumps(manifest))
            with self.assertRaises(BackupError):
                import_bundle(bundle, Path(directory) / "hedef")

    def test_backslash_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "kacis.okulzili"
            placeholder = "dosyalar#..#..#kacak.wav"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr(placeholder, b"x")
                archive.writestr("manifest.json", "{}")
            # Python zipfile ters bölüyü hem yazarken hem okurken '/'
            # olarak normalize eder; ham baytları yamalayarak Python dışı bir
            # araçla üretilmiş arşiv taklit edilir. Normalize edilen ad '..'
            # denetimine, normalize edilemeyen olası bir ad ise ters bölü
            # denetimine takılmalıdır — her iki durumda da içe aktarma reddedilir.
            bundle.write_bytes(bundle.read_bytes().replace(b"#", b"\\"))
            with self.assertRaises(BackupError):
                import_bundle(bundle, Path(directory) / "hedef")

    def test_parent_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "yol.okulzili"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("../zarar.txt", "x")
                archive.writestr("manifest.json", json.dumps({"format": 1, "files": {}}))
            with self.assertRaises(BackupError):
                import_bundle(bundle, Path(directory) / "hedef")


class PanelSettingsExclusionTests(unittest.TestCase):
    """Faz 10.4: ``uzak-erisim.json`` yedeğe girmez, geri yüklemeyle değişmez."""

    PANEL_BYTES = b'{"schema_version": 1, "isaret": "bu-okulun-panel-ayari"}\n'

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source_dir = self.root / "kaynak"
        self.target_dir = self.root / "hedef"
        self.config = default_config()
        for relative in self.config.sounds.values():
            write_wave(self.source_dir / relative)
        self.bundle = self.root / "okul.okulzili"

    def crafted_bundle(self, extra_name: str, data: bytes = b"SALDIRGAN") -> Path:
        """Geçerli bir yedeğe, bildirimiyle birlikte ek bir dosya yerleştirir."""
        export_bundle(self.config, self.source_dir, self.bundle)
        crafted = self.root / "hazirlanmis.okulzili"
        with zipfile.ZipFile(self.bundle, "r") as original:
            manifest = json.loads(original.read("manifest.json"))
            members = {
                name: original.read(name)
                for name in original.namelist()
                if name != "manifest.json"
            }
        members[extra_name] = data
        manifest["files"][extra_name] = hashlib.sha256(data).hexdigest()
        with zipfile.ZipFile(crafted, "w") as archive:
            for name, content in members.items():
                archive.writestr(name, content)
            archive.writestr("manifest.json", json.dumps(manifest))
        return crafted

    def test_file_name_matches_remote_access_module(self) -> None:
        self.assertEqual("uzak-erisim.json", REMOTE_ACCESS_FILE_NAME)

    def test_export_never_contains_panel_settings(self) -> None:
        panel = self.source_dir / REMOTE_ACCESS_FILE_NAME
        panel.write_bytes(self.PANEL_BYTES)
        (self.source_dir / (REMOTE_ACCESS_FILE_NAME + ".bozuk-20261128-101500")).write_bytes(
            self.PANEL_BYTES
        )
        export_bundle(self.config, self.source_dir, self.bundle)
        with zipfile.ZipFile(self.bundle, "r") as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read("manifest.json"))
            payload = b"".join(archive.read(name) for name in names)
        self.assertFalse([name for name in names if "uzak-erisim" in name.casefold()])
        self.assertFalse([name for name in manifest["files"] if "uzak-erisim" in name.casefold()])
        self.assertNotIn(b"bu-okulun-panel-ayari", payload)
        self.assertEqual(self.PANEL_BYTES, panel.read_bytes())

    def test_export_skips_panel_settings_even_if_listed_as_sound(self) -> None:
        # Elle düzenlenmiş ayar ses yolunu panel dosyasına çevirse bile.
        (self.source_dir / REMOTE_ACCESS_FILE_NAME).write_bytes(self.PANEL_BYTES)
        for spelling in (
            REMOTE_ACCESS_FILE_NAME,
            "UZAK-ERISIM.JSON",
            ".\\uzak-erisim.json",
            "sesler/../uzak-erisim.json",
            "uzak-erisim.json.",
            "uzak-erisim.json ",
        ):
            with self.subTest(spelling=spelling):
                sounds = dict(self.config.sounds)
                sounds["ogretmen"] = spelling
                config = dataclasses.replace(self.config, sounds=sounds)
                export_bundle(config, self.source_dir, self.bundle)
                with zipfile.ZipFile(self.bundle, "r") as archive:
                    names = archive.namelist()
                    payload = b"".join(archive.read(name) for name in names if name != "ayarlar.json")
                self.assertFalse([name for name in names if "uzak-erisim" in name.casefold()])
                self.assertNotIn(b"bu-okulun-panel-ayari", payload)

    def test_import_does_not_create_panel_settings(self) -> None:
        (self.source_dir / REMOTE_ACCESS_FILE_NAME).write_bytes(self.PANEL_BYTES)
        export_bundle(self.config, self.source_dir, self.bundle)
        import_bundle(self.bundle, self.target_dir)
        self.assertTrue((self.target_dir / "sesler" / "ogretmen.wav").is_file())
        self.assertFalse(
            [item.name for item in self.target_dir.rglob("*") if "uzak-erisim" in item.name.casefold()]
        )

    def test_import_does_not_change_existing_panel_settings(self) -> None:
        (self.source_dir / REMOTE_ACCESS_FILE_NAME).write_bytes(b'{"baska": "okul"}')
        export_bundle(self.config, self.source_dir, self.bundle)
        self.target_dir.mkdir()
        panel = self.target_dir / REMOTE_ACCESS_FILE_NAME
        panel.write_bytes(self.PANEL_BYTES)
        stamp = panel.stat().st_mtime_ns
        import_bundle(self.bundle, self.target_dir)
        self.assertEqual(self.PANEL_BYTES, panel.read_bytes())
        self.assertEqual(stamp, panel.stat().st_mtime_ns)

    def test_crafted_bundle_cannot_plant_or_overwrite_panel_settings(self) -> None:
        for name in (
            "dosyalar/uzak-erisim.json",
            "dosyalar/UZAK-ERISIM.JSON",
            "dosyalar/Uzak-Erisim.json.",
            "dosyalar/uzak-erisim.json ",
            "dosyalar/uzak-erisim.json.abc.tmp",
            "dosyalar/uzak-erisim.json/ic.wav",
            "dosyalar/./uzak-erisim.json",
            "uzak-erisim.json",
        ):
            for existing in (False, True):
                with self.subTest(name=name, existing=existing):
                    shutil.rmtree(self.target_dir, ignore_errors=True)
                    self.target_dir.mkdir()
                    panel = self.target_dir / REMOTE_ACCESS_FILE_NAME
                    if existing:
                        panel.write_bytes(self.PANEL_BYTES)
                    crafted = self.crafted_bundle(name)
                    committed: list[object] = []
                    with self.assertRaises(BackupError):
                        import_bundle(crafted, self.target_dir, commit=committed.append)
                    self.assertEqual([], committed)
                    if existing:
                        self.assertEqual(self.PANEL_BYTES, panel.read_bytes())
                    else:
                        self.assertFalse(panel.exists())
                    # Reddedilen yedek hiçbir şeyi değiştirmez.
                    self.assertFalse((self.target_dir / "sesler").exists())

    def test_crafted_bundle_with_other_file_still_imports(self) -> None:
        # Denetim yalnız panel dosyasını hedefler; olağan ek dosya engellenmez.
        crafted = self.crafted_bundle("dosyalar/sesler/ek-anons.wav", b"RIFF")
        import_bundle(crafted, self.target_dir)
        self.assertEqual(b"RIFF", (self.target_dir / "sesler" / "ek-anons.wav").read_bytes())

    def test_import_refuses_alias_that_resolves_to_panel_settings(self) -> None:
        # Ad denetimini aşan bir yazım (ör. 8.3 kısa adı) aynı dosyaya
        # çözülürse ikinci savunma katmanı geri yüklemeyi durdurur.
        self.target_dir.mkdir()
        panel = self.target_dir / REMOTE_ACCESS_FILE_NAME
        panel.write_bytes(self.PANEL_BYTES)
        crafted = self.crafted_bundle("dosyalar/sesler/takma-ad.wav")
        real_samefile = Path.samefile

        def fake_samefile(first: Path, other: object) -> bool:
            if first.name == "takma-ad.wav":
                return True
            return real_samefile(first, other)

        (self.target_dir / "sesler").mkdir(exist_ok=True)
        (self.target_dir / "sesler" / "takma-ad.wav").write_bytes(b"ESKI")
        with mock.patch.object(Path, "samefile", fake_samefile):
            with self.assertRaises(BackupError):
                import_bundle(crafted, self.target_dir)
        self.assertEqual(self.PANEL_BYTES, panel.read_bytes())
        self.assertEqual(b"ESKI", (self.target_dir / "sesler" / "takma-ad.wav").read_bytes())


class AuditTrailExclusionTests(PanelSettingsExclusionTests):
    """Faz 11.6: ``denetim-izi.jsonl`` ve kuşakları yedeğe girmez, geri yüklemeyle değişmez.

    Panel ayar dosyası sınamaları bu sınıfta da koşar: denetim izi koruması
    eklenirken öncekinin gevşemediği böylece görülür.
    """

    TRAIL_BYTES = b'{"zaman":"2026-11-28T10:00:00+03:00","olay":"eylem","aktor":"bu-okulun-denetim-kaydi"}\n'

    def trail_files(self, directory: Path) -> list[Path]:
        return [
            directory / AUDIT_TRAIL_FILE_NAME,
            directory / (AUDIT_TRAIL_FILE_NAME + ".1"),
            directory / (AUDIT_TRAIL_FILE_NAME + ".2"),
        ]

    def write_trail(self, directory: Path) -> list[Path]:
        directory.mkdir(parents=True, exist_ok=True)
        paths = self.trail_files(directory)
        for path in paths:
            path.write_bytes(self.TRAIL_BYTES)
        return paths

    def test_file_name_matches_audit_trail_module(self) -> None:
        self.assertEqual("denetim-izi.jsonl", AUDIT_TRAIL_FILE_NAME)
        self.assertEqual(AUDIT_TRAIL_FILE_NAME, AuditTrail(self.source_dir).path.name)
        self.assertEqual(self.source_dir, AuditTrail(self.source_dir).path.parent)

    def test_export_never_contains_audit_trail(self) -> None:
        paths = self.write_trail(self.source_dir)
        export_bundle(self.config, self.source_dir, self.bundle)
        with zipfile.ZipFile(self.bundle, "r") as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read("manifest.json"))
            payload = b"".join(archive.read(name) for name in names)
        self.assertFalse([name for name in names if "denetim-izi" in name.casefold()])
        self.assertFalse([name for name in manifest["files"] if "denetim-izi" in name.casefold()])
        self.assertNotIn(b"bu-okulun-denetim-kaydi", payload)
        for path in paths:
            self.assertEqual(self.TRAIL_BYTES, path.read_bytes())

    def test_export_skips_audit_trail_even_if_listed_as_sound(self) -> None:
        self.write_trail(self.source_dir)
        for spelling in (
            AUDIT_TRAIL_FILE_NAME,
            "DENETIM-IZI.JSONL",
            ".\\denetim-izi.jsonl",
            "sesler/../denetim-izi.jsonl",
            "denetim-izi.jsonl.",
            "denetim-izi.jsonl ",
            "denetim-izi.jsonl.1",
            "denetim-izi.jsonl.2",
        ):
            with self.subTest(spelling=spelling):
                sounds = dict(self.config.sounds)
                sounds["ogretmen"] = spelling
                config = dataclasses.replace(self.config, sounds=sounds)
                export_bundle(config, self.source_dir, self.bundle)
                with zipfile.ZipFile(self.bundle, "r") as archive:
                    names = archive.namelist()
                    payload = b"".join(archive.read(name) for name in names if name != "ayarlar.json")
                self.assertFalse([name for name in names if "denetim-izi" in name.casefold()])
                self.assertNotIn(b"bu-okulun-denetim-kaydi", payload)

    def test_export_skips_alias_that_resolves_to_audit_trail(self) -> None:
        self.write_trail(self.source_dir)
        (self.source_dir / "sesler" / "takma-ad.wav").write_bytes(b"TAKMA-AD-ICERIGI")
        sounds = dict(self.config.sounds)
        sounds["ogretmen"] = "sesler/takma-ad.wav"
        config = dataclasses.replace(self.config, sounds=sounds)
        real_samefile = Path.samefile

        def fake_samefile(first: Path, other: object) -> bool:
            if first.name == "takma-ad.wav":
                return Path(str(other)).name == AUDIT_TRAIL_FILE_NAME + ".1"
            return real_samefile(first, other)

        with mock.patch.object(Path, "samefile", fake_samefile):
            export_bundle(config, self.source_dir, self.bundle)
        with zipfile.ZipFile(self.bundle, "r") as archive:
            self.assertNotIn("dosyalar/sesler/takma-ad.wav", archive.namelist())

    def test_import_does_not_create_or_change_audit_trail(self) -> None:
        self.write_trail(self.source_dir)
        export_bundle(self.config, self.source_dir, self.bundle)
        import_bundle(self.bundle, self.target_dir)
        self.assertFalse(
            [item.name for item in self.target_dir.rglob("*") if "denetim-izi" in item.name.casefold()]
        )
        paths = self.write_trail(self.target_dir)
        stamps = [path.stat().st_mtime_ns for path in paths]
        import_bundle(self.bundle, self.target_dir)
        for path, stamp in zip(paths, stamps):
            self.assertEqual(self.TRAIL_BYTES, path.read_bytes())
            self.assertEqual(stamp, path.stat().st_mtime_ns)

    def test_crafted_bundle_cannot_plant_or_overwrite_audit_trail(self) -> None:
        for name in (
            "dosyalar/denetim-izi.jsonl",
            "dosyalar/DENETIM-IZI.JSONL",
            "dosyalar/Denetim-Izi.jsonl.",
            "dosyalar/denetim-izi.jsonl ",
            "dosyalar/denetim-izi.jsonl.1",
            "dosyalar/denetim-izi.jsonl.2",
            "dosyalar/denetim-izi.jsonl.abc.tmp",
            "dosyalar/denetim-izi.jsonl/ic.wav",
            "dosyalar/./denetim-izi.jsonl",
            "dosyalar/sesler/denetim-izi.jsonl",
            "denetim-izi.jsonl",
        ):
            for existing in (False, True):
                with self.subTest(name=name, existing=existing):
                    shutil.rmtree(self.target_dir, ignore_errors=True)
                    self.target_dir.mkdir()
                    paths = self.write_trail(self.target_dir) if existing else []
                    crafted = self.crafted_bundle(name)
                    committed: list[object] = []
                    with self.assertRaises(BackupError) as caught:
                        import_bundle(crafted, self.target_dir, commit=committed.append)
                    self.assertIn("denetim izi", str(caught.exception))
                    self.assertEqual([], committed)
                    for path in paths:
                        self.assertEqual(self.TRAIL_BYTES, path.read_bytes())
                    if not existing:
                        self.assertEqual([], list(self.target_dir.rglob("*")))
                    # Reddedilen yedek hiçbir şeyi değiştirmez.
                    self.assertFalse((self.target_dir / "sesler").exists())

    def test_import_refuses_alias_that_resolves_to_audit_trail(self) -> None:
        # Ad denetimini aşan bir yazım (ör. 8.3 kısa adı) döndürülmüş kuşağa
        # çözülürse ikinci savunma katmanı geri yüklemeyi durdurur.
        paths = self.write_trail(self.target_dir)
        crafted = self.crafted_bundle("dosyalar/sesler/takma-ad.wav")
        real_samefile = Path.samefile

        def fake_samefile(first: Path, other: object) -> bool:
            if first.name == "takma-ad.wav":
                return Path(str(other)).name == AUDIT_TRAIL_FILE_NAME + ".2"
            return real_samefile(first, other)

        (self.target_dir / "sesler").mkdir(exist_ok=True)
        (self.target_dir / "sesler" / "takma-ad.wav").write_bytes(b"ESKI")
        with mock.patch.object(Path, "samefile", fake_samefile):
            with self.assertRaises(BackupError):
                import_bundle(crafted, self.target_dir)
        for path in paths:
            self.assertEqual(self.TRAIL_BYTES, path.read_bytes())
        self.assertEqual(b"ESKI", (self.target_dir / "sesler" / "takma-ad.wav").read_bytes())

    def test_live_trail_survives_restore_and_keeps_recording(self) -> None:
        export_bundle(self.config, self.source_dir, self.bundle)
        trail = AuditTrail(self.target_dir)
        self.assertTrue(trail.record("eylem", aktor="panel", kaynak="192.168.1.37", eylem="zil_cal", sonuc="tamam"))
        import_bundle(self.bundle, self.target_dir)
        self.assertTrue(trail.record("panel_cikis", kaynak="192.168.1.37"))
        self.assertEqual(["eylem", "panel_cikis"], [item["olay"] for item in trail.read_recent()])


class SoundOnlyRestoreTests(unittest.TestCase):
    """5b: ``dosyalar/`` altında yalnız ``sesler/<ad>.wav`` taşınır.

    Hazırlanmış bir yedek, ses dosyası kılığında uygulama durum dosyalarını
    (PIN özetleri, giriş denemesi sayaçları, güncelleme durumu…) veri
    dizinine yazamaz; elle düzenlenmiş bir ayar da bu dosyaları paylaşım
    yedeğine sokamaz.
    """

    PIN_BYTES = b'{"profiller": [{"ad": "nobetci", "pin_ozeti": "bu-okulun-pin-ozeti"}]}\n'

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source_dir = self.root / "kaynak"
        self.target_dir = self.root / "hedef"
        self.config = default_config()
        for relative in self.config.sounds.values():
            write_wave(self.source_dir / relative)
        self.bundle = self.root / "okul.okulzili"

    def crafted_bundle(self, extra_name: str, data: bytes = b"SALDIRGAN") -> Path:
        return PanelSettingsExclusionTests.crafted_bundle(self, extra_name, data)  # type: ignore[arg-type]

    def snapshot(self, directory: Path) -> dict[str, bytes]:
        return {
            str(item.relative_to(directory)): item.read_bytes()
            for item in directory.rglob("*")
            if item.is_file()
        }

    def test_crafted_bundle_with_non_sound_file_is_rejected_without_changes(self) -> None:
        for name in (
            "dosyalar/profiller.json",
            "dosyalar/giris-denemeleri.json",
            "dosyalar/calisma-durumu.json",
            "dosyalar/guncelleme-denetimi.json",
            "dosyalar/arayuz.json",
            "dosyalar/ayarlar.json",
            "dosyalar/okul-zili.lock",
            "dosyalar/gunlukler/okul-zili.jsonl",
            "dosyalar/alt/x.wav",
            "dosyalar/x.wav",
            "dosyalar/sesler/alt/x.wav",
            "dosyalar/sesler/x.mp3",
            "dosyalar/sesler/x.wav.json",
            "dosyalar/sesler/.wav",
            "dosyalar/sesler/profiller.json",
            "dosyalar/Sesler/x.wav",
        ):
            with self.subTest(name=name):
                shutil.rmtree(self.target_dir, ignore_errors=True)
                self.target_dir.mkdir()
                (self.target_dir / "profiller.json").write_bytes(self.PIN_BYTES)
                (self.target_dir / "sesler").mkdir()
                (self.target_dir / "sesler" / "ogretmen.wav").write_bytes(b"ESKI")
                before = self.snapshot(self.target_dir)
                crafted = self.crafted_bundle(name)
                committed: list[object] = []
                with self.assertRaises(BackupError) as caught:
                    import_bundle(crafted, self.target_dir, commit=committed.append)
                self.assertIn("ses dışı dosya", str(caught.exception))
                self.assertIn("geri yüklenmedi", str(caught.exception))
                self.assertEqual([], committed)
                # Yarım uygulama yok: veri dizininde hiçbir dosya değişmez.
                self.assertEqual(before, self.snapshot(self.target_dir))
                self.assertEqual(
                    ["profiller.json", "sesler"],
                    sorted(item.name for item in self.target_dir.iterdir()),
                )

    def test_legitimate_bundle_with_extra_sound_restores(self) -> None:
        for name in ("dosyalar/sesler/ek-anons.wav", "dosyalar/sesler/EK-ANONS.WAV"):
            with self.subTest(name=name):
                shutil.rmtree(self.target_dir, ignore_errors=True)
                crafted = self.crafted_bundle(name, b"RIFF")
                restored = import_bundle(crafted, self.target_dir)
                self.assertEqual(self.config.to_dict(), restored.to_dict())
                self.assertEqual(
                    b"RIFF", (self.target_dir / PurePosixPath(name).relative_to("dosyalar")).read_bytes()
                )

    def test_export_contains_every_default_sound(self) -> None:
        export_bundle(self.config, self.source_dir, self.bundle)
        with zipfile.ZipFile(self.bundle, "r") as archive:
            names = set(archive.namelist())
        expected = {"dosyalar/" + relative for relative in self.config.sounds.values()}
        self.assertEqual(set(), expected - names)
        restored = import_bundle(self.bundle, self.target_dir)
        for relative in self.config.sounds.values():
            self.assertTrue((self.target_dir / relative).is_file(), relative)
        self.assertEqual(self.config.to_dict(), restored.to_dict())

    def test_export_skips_sound_path_pointing_to_state_file(self) -> None:
        (self.source_dir / "profiller.json").write_bytes(self.PIN_BYTES)
        (self.source_dir / "giris-denemeleri.json").write_bytes(self.PIN_BYTES)
        (self.source_dir / "alt").mkdir()
        (self.source_dir / "alt" / "x.wav").write_bytes(self.PIN_BYTES)
        (self.source_dir / "sesler" / "profiller.json").write_bytes(self.PIN_BYTES)
        for spelling in (
            "profiller.json",
            "PROFILLER.JSON",
            "./profiller.json",
            "sesler/../profiller.json",
            "giris-denemeleri.json",
            "alt/x.wav",
            "sesler/profiller.json",
        ):
            with self.subTest(spelling=spelling):
                sounds = dict(self.config.sounds)
                sounds["ogretmen"] = spelling
                config = dataclasses.replace(self.config, sounds=sounds)
                export_bundle(config, self.source_dir, self.bundle)
                with zipfile.ZipFile(self.bundle, "r") as archive:
                    names = archive.namelist()
                    payload = b"".join(archive.read(name) for name in names)
                self.assertNotIn(b"bu-okulun-pin-ozeti", payload)
                self.assertFalse(
                    [name for name in names if name.startswith("dosyalar/") and not name.startswith("dosyalar/sesler/")]
                )
                self.assertNotIn("dosyalar/sesler/profiller.json", names)
                # Diğer sesler yine yedeğe girer.
                self.assertIn("dosyalar/sesler/ogrenci.wav", names)


class BackupLimitTests(unittest.TestCase):
    def test_backup_that_cannot_be_restored_is_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / relative)
            bundle = root / "okul.okulzili"
            with mock.patch("okul_zili.backup.MAX_BUNDLE_BYTES", 1000), self.assertRaises(BackupError) as caught:
                export_bundle(config, root, bundle)
            self.assertIn("çok büyük", str(caught.exception))
            self.assertFalse(bundle.exists())

    def test_damaged_compression_is_a_readable_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / relative)
            bundle = root / "okul.okulzili"
            export_bundle(config, root, bundle)
            with mock.patch("zipfile.ZipFile.read", side_effect=zlib.error("bozuk")), self.assertRaises(BackupError):
                import_bundle(bundle, root / "hedef")


if __name__ == "__main__":
    unittest.main()
