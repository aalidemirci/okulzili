from __future__ import annotations

import ast
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from okul_zili import audit_trail
from okul_zili.audit_trail import (
    FIELDS,
    FILE_NAME,
    RET_FILE_NAME,
    AuditExportError,
    AuditLogHandler,
    AuditTrail,
    attach_audit_trail,
    clean_value,
    is_audit_event,
    mask_address,
    neutralize_cell,
    sanitize_fields,
)
from okul_zili.event_log import log_event

STAMP = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone(timedelta(hours=3)))


class TrailTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name)
        self.warnings: list[str] = []
        self.trail = AuditTrail(self.data_dir, on_warning=self.warnings.append, clock=lambda: STAMP)

    def raw_lines(self, path: Path | None = None) -> list[str]:
        return (path or self.trail.path).read_text(encoding="utf-8").splitlines()

    def raw_items(self, path: Path | None = None) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.raw_lines(path)]


class RecordTests(TrailTestCase):
    def test_record_writes_one_json_line_with_time_and_known_fields(self) -> None:
        self.assertTrue(
            self.trail.record(
                "eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.37",
                eylem="zil_cal", ses="ogrenci", sonuc="tamam",
            )
        )
        self.assertEqual(self.data_dir / FILE_NAME, self.trail.path)
        self.assertEqual(
            [{
                "zaman": "2026-11-28T10:00:00+03:00", "olay": "eylem", "aktor": "panel",
                "rol": "nobetci", "kaynak": "192.168.1.37", "eylem": "zil_cal",
                "ses": "ogrenci", "sonuc": "tamam",
            }],
            self.raw_items(),
        )
        self.assertTrue(self.trail.path.read_bytes().endswith(b"\n"))

    def test_fields_outside_allow_list_are_never_written(self) -> None:
        self.trail.record(
            "panel_giris", sonuc="hatali", kaynak="10.0.0.5",
            parola="cok-gizli-parola", Parola="cok-gizli-parola", yeni_parola="cok-gizli-parola",
            metin="anons-metni-gizli", anons_metni="anons-metni-gizli", sifre="cok-gizli-parola",
            csrf="cok-gizli-parola", oturum="cok-gizli-parola", rastgele="cok-gizli-parola",
        )
        # Hatalı giriş parola bilmeden üretilebilir: ret dosyasına yazılır.
        item = self.raw_items(self.trail.ret_path)[0]
        self.assertEqual({"zaman", "olay", "sonuc", "kaynak"}, set(item))
        self.assertFalse(self.trail.path.exists())
        text = self.trail.ret_path.read_text(encoding="utf-8")
        self.assertNotIn("cok-gizli-parola", text)
        self.assertNotIn("anons-metni-gizli", text)
        self.assertNotIn("parola", text.casefold())
        self.assertNotIn("metin", text.casefold())

    def test_allow_list_is_fixed_and_has_no_secret_like_field(self) -> None:
        self.assertEqual(
            ("zaman", "olay", "aktor", "rol", "kaynak", "eylem", "ses", "sonuc", "ayrinti"), FIELDS
        )
        for name in FIELDS + audit_trail.DETAIL_KEYS:
            self.assertFalse(audit_trail._is_secret_key(name), name)
        for name in ("parola", "Yeni_Parola", "anons_metni", "METIN", "sifre", "csrf_belirteci"):
            self.assertTrue(audit_trail._is_secret_key(name), name)

    def test_non_scalar_values_are_dropped(self) -> None:
        self.trail.record("eylem", aktor={"parola": "x"}, rol=["a"], kaynak=object(), eylem="ertele", ses=None)
        self.assertEqual({"zaman", "olay", "eylem"}, set(self.raw_items()[0]))

    def test_values_are_trimmed_to_field_limits(self) -> None:
        self.trail.record("o" * 500, aktor="a" * 500, kaynak="k" * 500, ayrinti="d" * 5000)
        item = self.raw_items()[0]
        for name, value in item.items():
            self.assertLessEqual(len(str(value)), audit_trail.FIELD_LIMITS[name], name)
        self.assertEqual("a" * 64, item["aktor"])
        self.assertLess(len(self.raw_lines()[0]), 700)

    def test_line_injection_is_not_possible(self) -> None:
        forged = '{"zaman":"2026-01-01T00:00:00+03:00","olay":"eylem","aktor":"Yönetici","sonuc":"tamam"}'
        for separator in ("\n", "\r\n", "\r", "\u2028", "\u2029", "\x0b", "\x0c", "\x85", "\x1e"):
            self.trail.record("eylem", aktor="panel" + separator + forged, eylem="zil" + separator + "cal")
        self.trail.record("eylem\n" + forged, kaynak="10.0.0.5\x00\x1b[31m")
        raw = self.trail.path.read_bytes()
        self.assertEqual(10, raw.count(b"\n"))
        self.assertNotIn(b"\r", raw)
        lines = raw.decode("utf-8").split("\n")[:-1]
        self.assertEqual(10, len(lines))
        for line in lines:
            item = json.loads(line)
            self.assertEqual(STAMP.isoformat(), item["zaman"])
            self.assertNotEqual("Yönetici", item.get("aktor"))
        self.assertEqual(10, len(self.trail.read_recent()))
        self.assertEqual("10.0.0.5[31m", self.trail.read_recent()[-1]["kaynak"])

    def test_clean_value_strips_control_and_direction_characters(self) -> None:
        self.assertEqual("ab", clean_value("a\x00\t\n\u202e\u200bb", 10))
        self.assertEqual("a b", clean_value(" a\u00a0b ", 10))
        self.assertEqual("", clean_value(None, 10))
        self.assertEqual("evet", clean_value(True, 10))
        self.assertEqual("8765", clean_value(8765, 10))
        self.assertEqual("abc", clean_value("abcdef", 3))

    def test_supplied_time_is_kept_only_if_valid(self) -> None:
        self.trail.record("eylem", zaman="2026-11-27T08:30:00+03:00")
        self.trail.record("eylem", zaman="dün sabah")
        self.trail.record("eylem", zaman=12)
        times = [item["zaman"] for item in self.raw_items()]
        self.assertEqual(["2026-11-27T08:30:00+03:00", STAMP.isoformat(), STAMP.isoformat()], times)

    def test_empty_event_is_refused(self) -> None:
        self.assertFalse(self.trail.record(""))
        self.assertFalse(self.trail.record("\n\x00"))
        self.assertFalse(self.trail.path.exists())

    def test_sanitize_fields_ignores_unknown_and_empty(self) -> None:
        self.assertEqual({"olay": "x"}, sanitize_fields({"olay": "x", "ses": "", "parola": "p", 5: "y"}))


class RotationTests(TrailTestCase):
    def test_rotation_keeps_bounded_generations(self) -> None:
        trail = AuditTrail(self.data_dir, max_bytes=2048, generations=3, clock=lambda: STAMP)
        for index in range(400):
            self.assertTrue(trail.record("eylem", aktor="panel", eylem="zil_cal", ayrinti=f"sira={index}"))
        names = sorted(item.name for item in self.data_dir.iterdir())
        self.assertEqual([FILE_NAME, FILE_NAME + ".1", FILE_NAME + ".2"], names)
        for item in self.data_dir.iterdir():
            self.assertLessEqual(item.stat().st_size, 2048, item.name)
        recent = trail.read_recent(30)
        self.assertEqual([f"sira={index}" for index in range(370, 400)], [item["ayrinti"] for item in recent])
        # Dosyalar arası sıra korunur: en eski kuşaktan en yeniye kesintisiz.
        everything = [int(item["ayrinti"].split("=")[1]) for item in trail.read_recent(10_000)]
        self.assertEqual(list(range(everything[0], 400)), everything)
        self.assertGreater(everything[0], 0)
        self.assertEqual([FILE_NAME + ".2", FILE_NAME + ".1", FILE_NAME], [item.name for item in trail.files()])

    def test_single_generation_starts_over(self) -> None:
        trail = AuditTrail(self.data_dir, max_bytes=1024, generations=1, clock=lambda: STAMP)
        for index in range(100):
            trail.record("eylem", ayrinti=f"sira={index}")
        self.assertEqual([FILE_NAME], [item.name for item in self.data_dir.iterdir()])
        self.assertLessEqual(trail.path.stat().st_size, 1024)
        self.assertEqual("sira=99", trail.read_recent(1)[0]["ayrinti"])

    def test_failed_rotation_does_not_lose_record_but_stays_bounded(self) -> None:
        trail = AuditTrail(self.data_dir, max_bytes=1024, generations=3, on_warning=self.warnings.append, clock=lambda: STAMP)
        with mock.patch.object(audit_trail.os, "replace", side_effect=PermissionError("açık")):
            results = [trail.record("eylem", ayrinti=f"sira={index}") for index in range(200)]
        self.assertTrue(results[0])
        self.assertIn(False, results)
        self.assertLessEqual(trail.path.stat().st_size, 1024 * 4)
        self.assertGreater(trail.path.stat().st_size, 1024)
        self.assertEqual(1, len(self.warnings))
        # Engel kalkınca döndürme ve yazım kendiliğinden sürer.
        self.assertTrue(trail.record("eylem", ayrinti="sonra"))
        self.assertEqual("sonra", trail.read_recent(1)[0]["ayrinti"])
        self.assertIsNone(trail.last_error)


class ChannelTests(TrailTestCase):
    """Kimliksiz gürültü ayrı dosyadadır; gerçek giriş/eylem kaydını dışarı itemez."""

    def test_unauthenticated_events_go_to_the_ret_file(self) -> None:
        table = (
            ("panel_baglanti_reddi", {"kaynak": "192.168.1.99", "ayrinti": "liste_disi"}, True),
            ("panel_istek_reddi", {"ayrinti": "neden=host"}, True),
            ("panel_gunluk_bastirildi", {"ayrinti": "adet=3"}, True),
            ("panel_isleyici_hatasi", {"ayrinti": "hata=ValueError"}, True),
            ("panel_giris", {"sonuc": "hatali", "kaynak": "192.168.1.40"}, True),
            ("panel_giris", {"sonuc": "bekle", "kaynak": "192.168.1.40"}, True),
            ("panel_giris", {"sonuc": "kilitli", "kaynak": "192.168.1.40"}, True),
            ("panel_giris", {"sonuc": "degisti", "kaynak": "192.168.1.40"}, True),
            ("panel_giris", {"sonuc": "tamam", "kaynak": "192.168.1.40"}, False),
            ("panel_cikis", {"kaynak": "192.168.1.40"}, False),
            ("eylem", {"aktor": "panel", "kaynak": "192.168.1.40", "eylem": "zil_cal"}, False),
            ("panel_ayari", {"ayrinti": "etkin=evet"}, False),
            ("panel_risk_onayi", {"ayrinti": "surum=1"}, False),
            ("panel_ses_reddi", {"kaynak": "192.168.1.40"}, False),
        )
        for event, fields, noise in table:
            with self.subTest(olay=event, alanlar=fields):
                self.assertEqual(noise, audit_trail.is_unauthenticated_entry({"olay": event, **fields}))
                self.assertTrue(self.trail.record(event, **fields))
        self.assertEqual(8, len(self.raw_lines(self.trail.ret_path)))
        self.assertEqual(6, len(self.raw_lines()))
        self.assertEqual(RET_FILE_NAME, self.trail.ret_path.name)
        # Yedekleme koruması ada ön ekle bakar: ret dosyası ve kuşakları da kapsanır.
        from okul_zili import backup

        self.assertTrue(RET_FILE_NAME.startswith(FILE_NAME))
        for name in (RET_FILE_NAME, RET_FILE_NAME + ".1", "veri/" + RET_FILE_NAME.upper()):
            self.assertTrue(backup._is_audit_trail_path(name), name)
        self.assertIn(self.trail.ret_path, backup._protected_files(self.data_dir))

    def test_refusal_flood_cannot_push_real_records_out(self) -> None:
        trail = AuditTrail(
            self.data_dir, max_bytes=4096, generations=3, ret_max_bytes=2048, ret_generations=2,
            clock=lambda: STAMP,
        )
        trail.record("panel_giris", sonuc="tamam", kaynak="192.168.1.66")
        trail.record("eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.66", eylem="zil_cal", ses="ogrenci", sonuc="tamam")
        # Liste dışı adreslerden ve her seferinde farklı kaynaktan gelen ret seli.
        for index in range(300):
            trail.record("panel_baglanti_reddi", kaynak=f"192.168.{index % 250}.{index % 199 + 1}", ayrinti="liste_disi")
            trail.record("panel_giris", sonuc="hatali", kaynak=f"10.0.{index % 250}.{index % 199 + 1}")
        main = self.raw_items()
        self.assertEqual(["panel_giris", "eylem"], [item["olay"] for item in main])
        self.assertEqual("192.168.1.66", main[1]["kaynak"])
        self.assertFalse(trail._main.rotated(1).exists())
        # Ret dosyası kendi içinde döner ve sınırlı kalır.
        ret_files = [path for path in trail.files() if path.name.startswith(RET_FILE_NAME)]
        self.assertEqual([RET_FILE_NAME + ".1", RET_FILE_NAME], [path.name for path in ret_files])
        for path in ret_files:
            self.assertLessEqual(path.stat().st_size, 2048)
        # Okuma iki dosyayı birleştirir; gerçek kayıtlar hâlâ görünür.
        events = [item["olay"] for item in trail.read_recent(10_000)]
        self.assertIn("eylem", events)
        self.assertEqual("zil_cal", trail.last_remote_action()["eylem"])  # type: ignore[index]

    def test_ret_flood_cannot_hide_identified_records_from_export_or_badge(self) -> None:
        """Ret dosyasındaki yeni kayıtlar ana dosyanın kayıtlarını dışa aktarımdan ve şeritten düşürmez."""
        actions = 6000
        rejections = 6000

        def stamp(seconds: int) -> str:
            return (STAMP + timedelta(seconds=seconds)).isoformat(timespec="seconds")

        main_lines = [
            json.dumps({
                "zaman": stamp(index), "olay": "eylem", "aktor": "panel", "rol": "nobetci",
                "kaynak": "192.168.1.66", "eylem": "zil_cal", "ses": "ogrenci", "sonuc": "tamam",
                "ayrinti": f"sira={index}",
            }) for index in range(actions)
        ]
        # Bütün retler eylemlerden SONRA ve farklı adreslerden gelir.
        ret_lines = [
            json.dumps({
                "zaman": stamp(actions + index), "olay": "panel_baglanti_reddi",
                "kaynak": f"192.168.{index % 250}.{index % 199 + 1}", "ayrinti": "liste_disi",
            }) for index in range(rejections)
        ]
        (self.data_dir / FILE_NAME).write_text("\n".join(main_lines) + "\n", encoding="utf-8")
        half = rejections // 2
        (self.data_dir / (RET_FILE_NAME + ".1")).write_text("\n".join(ret_lines[:half]) + "\n", encoding="utf-8")
        (self.data_dir / RET_FILE_NAME).write_text("\n".join(ret_lines[half:]) + "\n", encoding="utf-8")
        # Yeniden açılış (yeni süreç): son uzak eylem dosyadan bulunur.
        restarted = AuditTrail(self.data_dir, clock=lambda: STAMP)
        last = restarted.last_remote_action()
        self.assertIsNotNone(last)
        self.assertEqual(f"sira={actions - 1}", last["ayrinti"])  # type: ignore[index]
        # Dışa aktarım iki dosyanın tamamını aktarır; hiçbir eylem kaydı düşmez.
        target = self.data_dir / "tam.txt"
        self.assertEqual(actions + rejections, restarted.export(target))
        text = target.read_text(encoding="utf-8-sig")
        self.assertEqual(actions, text.count("zil_cal"))
        self.assertIn("sira=0", text)
        # Açıkça sınır verilirse son kayıtlar yazılır (çağıranın seçimi).
        self.assertEqual(10, restarted.export(self.data_dir / "son.txt", limit=10))

    def test_identical_record_is_capped_per_hour_and_summarised(self) -> None:
        now = [1000.0]
        trail = AuditTrail(self.data_dir, clock=lambda: STAMP, repeat_limit=3, monotonic=lambda: now[0])
        fields = dict(aktor="panel", rol="nobetci", kaynak="192.168.1.66", eylem="bugun_sustur", sonuc="reddedildi")
        results = [trail.record("eylem", **fields) for _ in range(50)]
        self.assertEqual([True] * 3 + [False] * 47, results)
        self.assertEqual(3, len(self.raw_lines()))
        # Farklı bir kayıt sınırdan etkilenmez.
        self.assertTrue(trail.record("eylem", **{**fields, "eylem": "zil_cal", "ses": "ogrenci"}))
        # Bastırılan yineleme de "son uzak eylem" olarak görünür.
        self.assertEqual("zil_cal", trail.last_remote_action()["eylem"])  # type: ignore[index]
        # Saat dolunca tek özet satırı yazılır ve sayaç yeniden başlar.
        now[0] += audit_trail.REPEAT_WINDOW_SECONDS + 1
        self.assertTrue(trail.record("eylem", **fields))
        items = self.raw_items()
        self.assertEqual(6, len(items))
        self.assertEqual("tekrar=47", items[4]["ayrinti"])
        self.assertEqual("bugun_sustur", items[4]["eylem"])
        self.assertNotIn("ayrinti", items[5])

    def test_flush_repeats_writes_pending_summaries(self) -> None:
        trail = AuditTrail(self.data_dir, clock=lambda: STAMP, repeat_limit=1)
        for _ in range(4):
            trail.record("eylem", aktor="panel", kaynak="192.168.1.66", eylem="ertele", sonuc="olay_yok")
        self.assertEqual(1, trail.flush_repeats())
        self.assertEqual(0, trail.flush_repeats())
        self.assertEqual("tekrar=3", self.raw_items()[-1]["ayrinti"])

    def test_authenticated_flood_is_bounded(self) -> None:
        # Parolayı bilen biri aynı istekleri yineleyerek dosyayı döndüremez.
        trail = AuditTrail(self.data_dir, max_bytes=4096, clock=lambda: STAMP)
        trail.record("panel_giris", sonuc="tamam", kaynak="192.168.1.66")
        for _ in range(500):
            for target in ("ac", "kapat"):
                trail.record("eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.66", eylem="bugun_sustur", sonuc=target)
        self.assertEqual(1 + 2 * audit_trail.REPEAT_LIMIT, len(self.raw_lines()))
        self.assertEqual("panel_giris", self.raw_items()[0]["olay"])


class ConcurrencyTests(TrailTestCase):
    def test_concurrent_writers_never_corrupt_lines(self) -> None:
        trail = AuditTrail(self.data_dir, max_bytes=8192, generations=3, clock=lambda: STAMP)
        threads_count, per_thread = 8, 50
        start = threading.Barrier(threads_count)
        failures: list[BaseException] = []

        def writer(number: int) -> None:
            try:
                start.wait(timeout=10)
                for index in range(per_thread):
                    trail.record("eylem", aktor=f"is-{number}", eylem="zil_cal", ayrinti=f"n={number}:{index}")
            except BaseException as exc:  # pragma: no cover - yalnız hata durumunda
                failures.append(exc)

        threads = [threading.Thread(target=writer, args=(number,)) for number in range(threads_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual([], failures)
        seen: dict[str, list[int]] = {}
        total = 0
        for path in trail.files():
            for line in path.read_text(encoding="utf-8").splitlines():
                item = json.loads(line)  # bozuk satır burada patlar
                self.assertEqual({"zaman", "olay", "aktor", "eylem", "ayrinti"}, set(item))
                number, index = item["ayrinti"][2:].split(":")
                seen.setdefault(number, []).append(int(index))
                total += 1
        self.assertGreater(total, 0)
        for number, indexes in seen.items():
            # Her iş parçacığının kayıtları kendi içinde sıralı, yinelenmesiz ve
            # (döndürmeyle düşen en eskiler dışında) kesintisizdir.
            self.assertEqual(list(range(indexes[0], indexes[0] + len(indexes))), indexes, number)
            self.assertLess(indexes[-1], per_thread, number)


class ReadTests(TrailTestCase):
    def test_corrupt_lines_are_skipped(self) -> None:
        self.trail.record("eylem", eylem="ilk")
        with self.trail.path.open("ab") as stream:
            stream.write(b"{yarim satir\n")
            stream.write(b"\xff\xfe\x00bozuk bayt\n")
            stream.write(b"[1, 2, 3]\n")
            stream.write(b'"duz metin"\n')
            stream.write(b"\n   \n")
            stream.write(b'{"zaman": "x", "eylem": "olaysiz"}\n')
            stream.write(b"[" * 20_000 + b"\n")
            stream.write(b'{"zaman":"2026-11-28T10:00:01+03:00","olay":"eylem","eylem":"son","parola":"sizinti",'
                         b'"aktor":{"ic":"ice"},"kaynak":"10.0.0.7\\nikinci"}\n')
            stream.write(b'{"olay":"eylem","eylem":"kesik"')  # süreç yazarken kapandı
        entries = self.trail.read_recent()
        self.assertEqual(["ilk", "son"], [item["eylem"] for item in entries])
        self.assertEqual({"zaman", "olay", "eylem", "kaynak"}, set(entries[1]))
        self.assertEqual("10.0.0.7ikinci", entries[1]["kaynak"])
        # Yeniden başlatmadan sonra kesik son satıra yapışmadan yazım sürer.
        restarted = AuditTrail(self.data_dir, clock=lambda: STAMP)
        restarted.record("eylem", eylem="yeni")
        restarted.record("eylem", eylem="daha yeni")
        self.assertEqual(["ilk", "son", "yeni", "daha yeni"], [item["eylem"] for item in restarted.read_recent()])

    def test_read_recent_limits_and_missing_file(self) -> None:
        self.assertEqual([], self.trail.read_recent())
        self.assertIsNone(self.trail.last_remote_action())
        for index in range(5):
            self.trail.record("eylem", ayrinti=f"s={index}")
        self.assertEqual(["s=3", "s=4"], [item["ayrinti"] for item in self.trail.read_recent(2)])
        self.assertEqual([], self.trail.read_recent(0))
        self.assertEqual([], self.trail.read_recent(-3))

    def test_last_remote_action_ignores_local_window_and_non_actions(self) -> None:
        self.trail.record("eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.37", eylem="zil_cal", ses="ogrenci", sonuc="tamam")
        self.trail.record("eylem", aktor="Yönetici", rol="yonetici", kaynak="yerel", eylem="ertele", sonuc="tamam")
        self.trail.record("panel_giris", kaynak="192.168.1.40", sonuc="hatali")
        self.trail.record("eylem", eylem="kaynaksiz")
        expected = {
            "zaman": STAMP.isoformat(), "olay": "eylem", "aktor": "panel", "rol": "nobetci",
            "kaynak": "192.168.1.37", "eylem": "zil_cal", "ses": "ogrenci", "sonuc": "tamam",
        }
        self.assertEqual(expected, self.trail.last_remote_action())
        # Yeni süreç (bellek boş) aynı özeti dosyadan bulur.
        fresh = AuditTrail(self.data_dir)
        self.assertEqual(expected, fresh.last_remote_action())
        # Dönen sözlük kopyadır; çağıran iç durumu bozamaz.
        fresh.last_remote_action()["eylem"] = "degisti"  # type: ignore[index]
        self.assertEqual("zil_cal", fresh.last_remote_action()["eylem"])  # type: ignore[index]
        self.trail.record("eylem", aktor="panel", rol="nobetci", kaynak="127.0.0.1", eylem="ses_durdur", sonuc="tamam")
        self.assertEqual("ses_durdur", self.trail.last_remote_action()["eylem"])  # type: ignore[index]


class UnwritableTests(TrailTestCase):
    def test_unwritable_directory_never_raises_and_warns_once(self) -> None:
        blocker = self.data_dir / "dosya"
        blocker.write_bytes(b"dizin degil")
        trail = AuditTrail(blocker / "alt", on_warning=self.warnings.append)
        for _ in range(5):
            self.assertFalse(trail.record("eylem", eylem="zil_cal"))
        self.assertEqual(1, len(self.warnings))
        self.assertIn("Denetim izi", self.warnings[0])
        self.assertIsNotNone(trail.last_error)
        self.assertEqual([], trail.read_recent())
        self.assertIsNone(trail.last_remote_action())
        self.assertEqual([], trail.files())

    def test_disk_full_never_raises_and_warns_again_after_recovery(self) -> None:
        with mock.patch.object(audit_trail.os, "write", side_effect=OSError(28, "Aygıtta yer kalmadı")):
            self.assertFalse(self.trail.record("eylem"))
            self.assertFalse(self.trail.record("eylem"))
        self.assertEqual(1, len(self.warnings))
        self.assertEqual("OSError", self.trail.last_error)
        self.assertTrue(self.trail.record("eylem"))
        self.assertIsNone(self.trail.last_error)
        with mock.patch.object(audit_trail.os, "open", side_effect=PermissionError("yazılamaz")):
            self.assertFalse(self.trail.record("eylem"))
        self.assertEqual(2, len(self.warnings))

    def test_failing_warning_callback_and_clock_do_not_escape(self) -> None:
        def broken(_message: str) -> None:
            raise RuntimeError("uyarı gösterilemedi")

        def broken_clock() -> datetime:
            raise RuntimeError("saat yok")

        blocker = self.data_dir / "dosya"
        blocker.write_bytes(b"x")
        self.assertFalse(AuditTrail(blocker / "alt", on_warning=broken).record("eylem"))
        self.assertFalse(AuditTrail(self.data_dir, clock=broken_clock).record("eylem"))
        self.assertFalse(AuditTrail(blocker / "alt").record("eylem"))


class MaskTests(unittest.TestCase):
    def test_addresses_are_masked(self) -> None:
        cases = {
            "192.168.1.37": "192.168.1.x",
            "10.20.30.40": "10.20.30.x",
            "172.16.5.9": "172.16.5.x",
            "192.168.1.37:51234": "192.168.1.x",
            "127.0.0.1": "bu bilgisayar",
            "127.0.0.1:8765": "bu bilgisayar",
            "127.45.6.7": "bu bilgisayar",
            "localhost": "bu bilgisayar",
            "::1": "bu bilgisayar",
            "yerel": "yerel",
            "": "",
            "adres=192.168.1.37,kapi=8765": "adres=192.168.1.x,kapi=8765",
            "10.0.0.5 ve 10.0.0.6": "10.0.0.x ve 10.0.0.x",
            "fe80::1c2d:3e4f:5a6b:7c8d": "IPv6 adresi",
            "2001:db8:0:0:0:0:0:1": "IPv6 adresi",
            "neden=host,durum=421": "neden=host,durum=421",
            "surum=0.9.1": "surum=0.9.1",
            "10:15:00": "10:15:00",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(expected, mask_address(value))
        self.assertEqual("", mask_address(None))

    def test_masked_output_never_contains_last_octet(self) -> None:
        for last in range(0, 256, 5):
            masked = mask_address(f"192.168.7.{last} kaynak 10.1.2.{last}")
            self.assertEqual("192.168.7.x kaynak 10.1.2.x", masked)


class ExportTests(TrailTestCase):
    def fill(self) -> None:
        self.trail.record("panel_giris", kaynak="192.168.1.37", sonuc="tamam")
        self.trail.record("eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.37", eylem="zil_cal", ses="ogrenci", sonuc="tamam")
        self.trail.record("eylem", aktor="panel", rol="nobetci", kaynak="127.0.0.1", eylem="ses_durdur", sonuc="onay_gerekli")
        self.trail.record("panel_istek_reddi", ayrinti="neden=host,adres=10.0.0.99")
        self.trail.record("eylem", aktor="Yönetici", rol="yonetici", kaynak="yerel", eylem="ertele", sonuc="tamam")

    def read_csv(self, path: Path) -> list[list[str]]:
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=";"))

    def test_csv_export_masks_addresses(self) -> None:
        self.fill()
        target = self.data_dir / "cikti" / "denetim.csv"
        self.assertEqual(5, self.trail.export(target))
        rows = self.read_csv(target)
        self.assertEqual(["Zaman", "Olay", "Kim", "Nereden", "Eylem"], [rows[0][0], rows[0][1], rows[0][2], rows[0][4], rows[0][5]])
        self.assertEqual(6, len(rows))
        self.assertTrue(all(len(row) == len(FIELDS) for row in rows))
        self.assertEqual("28.11.2026 10:00:00", rows[1][0])
        # Aynı saniyede ana dosyanın kayıtları önce, ret dosyasınınki sonra gelir.
        self.assertEqual(["192.168.1.x", "192.168.1.x", "bu bilgisayar", "yerel", ""], [row[4] for row in rows[1:]])
        self.assertEqual("neden=host,adres=10.0.0.x", rows[5][8])
        text = target.read_text(encoding="utf-8-sig")
        for secret in ("192.168.1.37", "127.0.0.1", "10.0.0.99"):
            self.assertNotIn(secret, text)
        # Asıl dosya değişmez: maske yalnız dışa aktarımdadır.
        self.assertIn("192.168.1.37", self.trail.path.read_text(encoding="utf-8"))
        self.assertEqual([], [item.name for item in target.parent.iterdir() if item.name.endswith(".tmp")])

    def test_csv_formula_injection_is_neutralized(self) -> None:
        dangerous = ["=HYPERLINK(1)", "+1+1", "-2+3", "@SUM(A1)", "  =1+1", '=1;"x"']
        for value in dangerous:
            self.trail.record("eylem", aktor=value, eylem=value, ayrinti=value)
        # Elle değiştirilmiş dosyadaki sekme/satır başı da okurken temizlenir.
        with self.trail.path.open("ab") as stream:
            stream.write(b'{"olay":"eylem","aktor":"\\t=cmd|calc","eylem":"\\r=2"}\n')
        target = self.data_dir / "denetim.csv"
        self.assertEqual(len(dangerous) + 1, self.trail.export(target, fmt="csv"))
        rows = self.read_csv(target)[1:]
        self.assertEqual(len(dangerous) + 1, len(rows))
        for row in rows:
            self.assertEqual(len(FIELDS), len(row))
            for cell in row:
                self.assertFalse(cell.lstrip(" ").startswith(("=", "+", "-", "@", "\t", "\r")), cell)
        self.assertEqual("'=HYPERLINK(1)", rows[0][2])
        self.assertEqual("'-2+3", rows[2][2])
        self.assertEqual("'=1;\"x\"", rows[5][2])
        self.assertEqual("'=cmd|calc", rows[6][2])

    def test_neutralize_cell(self) -> None:
        self.assertEqual("'=1", neutralize_cell("=1"))
        self.assertEqual("'@a", neutralize_cell("@a"))
        self.assertEqual("'\t=1", neutralize_cell("\t=1"))
        self.assertEqual("tamam", neutralize_cell("tamam"))
        self.assertEqual("192.168.1.x", neutralize_cell("192.168.1.x"))
        self.assertEqual("", neutralize_cell(None))

    def test_export_translates_codes_and_keeps_masking(self) -> None:
        self.fill()
        target = self.data_dir / "turkce.csv"

        def translate(entry: dict[str, str]) -> dict[str, str]:
            shown = dict(entry)
            shown["eylem"] = {"zil_cal": "Zil çal"}.get(entry.get("eylem", ""), entry.get("eylem", ""))
            # Çevirici adres sızdırmaya kalksa da dışa aktarım yeniden maskeler.
            shown["ayrinti"] = "kaynak 192.168.1.37" if entry.get("eylem") == "zil_cal" else entry.get("ayrinti", "")
            shown["bilinmeyen"] = "atılır"
            return shown

        self.assertEqual(5, self.trail.export(target, translate=translate))
        rows = self.read_csv(target)
        self.assertEqual("Zil çal", rows[2][5])
        self.assertEqual("kaynak 192.168.1.x", rows[2][8])
        self.assertTrue(all(len(row) == len(FIELDS) for row in rows))
        self.assertNotIn("192.168.1.37", target.read_text(encoding="utf-8-sig"))

        def broken(_entry: dict[str, str]) -> dict[str, str]:
            raise RuntimeError("çevrilemedi")

        # Çevirici hata verirse satırlar kodlarıyla yazılır; dışa aktarım durmaz.
        self.assertEqual(5, self.trail.export(self.data_dir / "kodlu.csv", translate=broken))
        self.assertEqual("zil_cal", self.read_csv(self.data_dir / "kodlu.csv")[2][5])

    def test_text_export_masks_addresses_and_follows_suffix(self) -> None:
        self.fill()
        target = self.data_dir / "denetim.txt"
        self.assertEqual(5, self.trail.export(target))
        text = target.read_text(encoding="utf-8-sig")
        self.assertIn("28.11.2026 10:00:00  ·  eylem  ·  panel (nobetci, 192.168.1.x)  ·  zil_cal ogrenci  ·  sonuç: tamam", text)
        self.assertIn("panel (nobetci, bu bilgisayar)", text)
        self.assertIn("ayrıntı: neden=host,adres=10.0.0.x", text)
        for secret in ("192.168.1.37", "127.0.0.1", "10.0.0.99"):
            self.assertNotIn(secret, text)
        self.assertEqual(2, self.trail.export(self.data_dir / "son-iki.txt", limit=2))

    def test_export_of_empty_trail_and_bad_target(self) -> None:
        target = self.data_dir / "bos.csv"
        self.assertEqual(0, self.trail.export(target))
        self.assertEqual(1, len(self.read_csv(target)))
        with self.assertRaises(AuditExportError):
            self.trail.export(self.data_dir / "x.csv", fmt="xlsx")
        blocker = self.data_dir / "dosya"
        blocker.write_bytes(b"x")
        with self.assertRaises(AuditExportError) as caught:
            self.trail.export(blocker / "alt" / "denetim.csv")
        self.assertIn("dışa aktarılamadı", str(caught.exception))


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class HandlerTests(TrailTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.logger = logging.Logger("okul_zili.test_denetim")
        self.plain = _ListHandler()
        self.logger.addHandler(self.plain)
        self.handler = attach_audit_trail(self.logger, self.trail)

    def test_action_and_panel_events_reach_trail_others_do_not(self) -> None:
        log_event(self.logger, "eylem", aktor="panel", rol="nobetci", kaynak="192.168.1.37", eylem="zil_cal", ses="ogrenci", sonuc="tamam")
        log_event(self.logger, "zil_sonucu", level="kritik", mesaj="Ses cihazı yok")
        log_event(self.logger, "panel_giris", level="uyarı", sonuc="hatali", kaynak="192.168.1.40")
        log_event(self.logger, "panel_cikis", kaynak="192.168.1.37")
        log_event(self.logger, "uygulama_acildi", surum="0.9.1")
        log_event(self.logger, "eylem_hatasi", level="kritik", eylem="zil_cal", hata="ValueError")
        entries = self.trail.read_recent()
        # Hatalı giriş ret dosyasındadır; aynı saniyede ana dosyanın kayıtlarından sonra okunur.
        self.assertEqual(["eylem", "panel_cikis", "eylem_hatasi", "panel_giris"], [item["olay"] for item in entries])
        self.assertEqual(["panel_giris"], [item["olay"] for item in self.raw_items(self.trail.ret_path)])
        self.assertEqual(6, len(self.plain.lines))
        first = entries[0]
        self.assertEqual(
            {"olay": "eylem", "aktor": "panel", "rol": "nobetci", "kaynak": "192.168.1.37", "eylem": "zil_cal", "ses": "ogrenci", "sonuc": "tamam"},
            {key: value for key, value in first.items() if key != "zaman"},
        )
        # Zaman olay günlüğündeki kayıtla aynıdır (çift kaynak yok).
        self.assertEqual(json.loads(self.plain.lines[0])["zaman"], first["zaman"])
        self.assertEqual("hata=ValueError", entries[2]["ayrinti"])
        self.assertEqual("zil_cal", self.trail.last_remote_action()["eylem"])  # type: ignore[index]

    def test_extra_fields_fold_into_detail_code_and_secrets_are_dropped(self) -> None:
        log_event(self.logger, "panel_istek_reddi", level="uyarı", durum=421, neden="host")
        log_event(self.logger, "panel_ayari", etkin=True, kapi=8765)
        log_event(self.logger, "panel_gunluk_bastirildi", level="uyarı", adet=7, kova="gurultu")
        log_event(
            self.logger, "panel_parolasi_degisti",
            parola="cok-gizli-parola", yeni_parola="cok-gizli-parola", metin="anons-metni-gizli", mesaj="serbest metin",
        )
        log_event(self.logger, "panel_baslatilamadi", level="kritik", neden="kapi kullanimda\n{\"olay\":\"eylem\"}")
        log_event(self.logger, "panel_ayari", ayrinti="kapsam=liste", neden="yok-sayilir")
        main = self.raw_items()
        ret = self.raw_items(self.trail.ret_path)
        self.assertEqual("neden=host,durum=421", ret[0]["ayrinti"])
        self.assertEqual("adet=7,kova=gurultu", ret[1]["ayrinti"])
        self.assertEqual("etkin=evet,kapi=8765", main[0]["ayrinti"])
        self.assertEqual({"zaman", "olay"}, set(main[1]))
        self.assertEqual("neden=kapikullanimdaolay:eylem", main[2]["ayrinti"])
        # Açık ayrıntı ilk parçadır; ek alanlar (neden) atılmaz, ardından eklenir.
        self.assertEqual("kapsam=liste,neden=yok-sayilir", main[3]["ayrinti"])
        self.assertEqual((4, 2), (len(main), len(ret)))
        self.assertEqual(6, len(self.trail.read_recent()))
        text = "".join(path.read_text(encoding="utf-8") for path in self.trail.files())
        for secret in ("cok-gizli-parola", "anons-metni-gizli", "serbest metin", "seviye"):
            self.assertNotIn(secret, text)

    def test_consent_and_scope_change_are_distinguishable(self) -> None:
        log_event(self.logger, "panel_risk_onayi", surum=1, kapsam="liste", onay_zamani="2026-11-28T10:00:00+03:00")
        log_event(
            self.logger, "panel_ayari", etkin=True, kapi=8765, kapsam="liste", etkin_kapsam="liste",
            liste_sayisi=2, adres="192.168.1.10",
        )
        log_event(self.logger, "panel_ayari", etkin=True, kapi=8765, kapatilan_oturum=3)
        log_event(self.logger, "panel_baslatildi", kapi=8765, dinleyici="ag")
        log_event(self.logger, "panel_baglanti_reddi", level="uyarı", neden="adres", ayrinti="liste_disi", kaynak="192.168.1.99")
        main = self.raw_items()
        self.assertEqual("panel_risk_onayi", main[0]["olay"])
        self.assertEqual("kapsam=liste,surum=1", main[0]["ayrinti"])
        self.assertEqual(
            "etkin=evet,kapi=8765,kapsam=liste,etkin_kapsam=liste,liste_sayisi=2,adres=192.168.1.10",
            main[1]["ayrinti"],
        )
        self.assertEqual("etkin=evet,kapi=8765,kapatilan_oturum=3", main[2]["ayrinti"])
        self.assertEqual("kapi=8765,dinleyici=ag", main[3]["ayrinti"])
        # Ret kaydı "kim/nereden" sorusunu yanıtlar: kaynak adres satırdadır.
        refusal = self.raw_items(self.trail.ret_path)[0]
        self.assertEqual(("192.168.1.99", "liste_disi,neden=adres"), (refusal["kaynak"], refusal["ayrinti"]))
        # Dışa aktarımda ağ adresi maskelenir.
        target = self.data_dir / "onay.csv"
        self.trail.export(target)
        text = target.read_text(encoding="utf-8-sig")
        self.assertIn("adres=192.168.1.x", text)
        self.assertNotIn("192.168.1.10", text)

    def test_handler_ignores_non_json_and_never_raises(self) -> None:
        self.logger.info("düz metin")
        self.logger.info("[1, 2]")
        self.logger.info('{"olay": 5}')
        self.logger.info('{"olay": null, "eylem": "x"}')
        self.logger.info("%s", object())
        self.assertEqual([], self.trail.read_recent())
        with mock.patch.object(self.trail, "record_log_payload", side_effect=RuntimeError("beklenmeyen")):
            log_event(self.logger, "eylem", eylem="zil_cal")
        blocker = self.data_dir / "dosya"
        blocker.write_bytes(b"x")
        broken = logging.Logger("okul_zili.test_denetim_bozuk")
        attach_audit_trail(broken, AuditTrail(blocker / "alt"))
        log_event(broken, "eylem", eylem="zil_cal")

    def test_attach_is_idempotent_and_replaces_other_trail(self) -> None:
        self.assertIs(self.handler, attach_audit_trail(self.logger, self.trail))
        self.assertEqual(1, sum(isinstance(item, AuditLogHandler) for item in self.logger.handlers))
        log_event(self.logger, "panel_cikis", kaynak="10.0.0.5")
        self.assertEqual(1, len(self.raw_lines()))
        other_dir = self.data_dir / "baska"
        other = AuditTrail(other_dir)
        replaced = attach_audit_trail(self.logger, other)
        self.assertIsNot(self.handler, replaced)
        self.assertEqual(1, sum(isinstance(item, AuditLogHandler) for item in self.logger.handlers))
        log_event(self.logger, "panel_cikis", kaynak="10.0.0.5")
        self.assertEqual(1, len(self.raw_lines()))
        self.assertEqual(1, len(other.read_recent()))

    def test_event_filter(self) -> None:
        self.assertTrue(is_audit_event("eylem"))
        self.assertTrue(is_audit_event("panel_giris"))
        self.assertFalse(is_audit_event("zil_sonucu"))
        self.assertFalse(is_audit_event("panelsiz"))
        self.assertFalse(is_audit_event(""))
        self.assertFalse(is_audit_event(None))
        custom = AuditLogHandler(self.trail, names={"ag_onayi"}, prefixes=("guvenlik_duvari_",))
        logger = logging.Logger("okul_zili.test_denetim_ozel")
        logger.addHandler(custom)
        log_event(logger, "ag_onayi", surum=2)
        log_event(logger, "guvenlik_duvari_kuruldu", kapi=8765)
        log_event(logger, "eylem", eylem="zil_cal")
        self.assertEqual(["ag_onayi", "guvenlik_duvari_kuruldu"], [item["olay"] for item in self.trail.read_recent()])


class ModuleRuleTests(unittest.TestCase):
    def test_module_has_no_gui_or_network_import(self) -> None:
        source = Path(audit_trail.__file__).read_text(encoding="utf-8")
        imported: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {"tkinter", "customtkinter", "socket", "http", "urllib", "ipaddress", "subprocess"}
        self.assertEqual(set(), imported & forbidden)
        # Yeni olay adı üretmez: olay günlüğüne kendisi yazmaz.
        called = {
            getattr(node.func, "id", getattr(node.func, "attr", ""))
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call)
        }
        self.assertNotIn("log_event", called)


class DetailPreservationTests(TrailTestCase):
    """Bulgu 4a/4b: tekrar özeti ve olay günlüğü katlaması ayrıntı kodunu kaybetmez."""

    def test_repeat_summary_keeps_the_original_detail(self) -> None:
        now = [1000.0]
        trail = AuditTrail(self.data_dir, clock=lambda: STAMP, repeat_limit=2, monotonic=lambda: now[0])
        fields = dict(aktor="panel", kaynak="192.168.1.66", eylem="zil_cal", sonuc="reddedildi")
        for _ in range(5):
            trail.record("eylem", ayrinti="neden=sinir,durum=503", **fields)
        # Farklı ayrıntılı sel ayrı sayılır; özetleri de ayırt edilebilir kalmalı.
        for _ in range(4):
            trail.record("eylem", ayrinti="neden=host,durum=421", **fields)
        now[0] += audit_trail.REPEAT_WINDOW_SECONDS + 1
        self.assertEqual(2, trail.flush_repeats())
        summaries = [item["ayrinti"] for item in self.raw_items() if "tekrar=" in str(item.get("ayrinti", ""))]
        self.assertEqual(["neden=sinir,durum=503,tekrar=3", "neden=host,durum=421,tekrar=2"], summaries)

    def test_repeat_summary_without_detail_is_just_the_counter(self) -> None:
        trail = AuditTrail(self.data_dir, clock=lambda: STAMP, repeat_limit=1)
        for _ in range(3):
            trail.record("eylem", aktor="panel", eylem="ertele", sonuc="olay_yok")
        trail.flush_repeats()
        self.assertEqual("tekrar=2", self.raw_items()[-1]["ayrinti"])

    def test_long_detail_is_cut_on_a_whole_piece_and_counter_stays_last(self) -> None:
        trail = AuditTrail(self.data_dir, clock=lambda: STAMP, repeat_limit=1)
        pieces = [f"k{index}=deger{index:02d}" for index in range(12)]
        detail = ",".join(pieces)[: audit_trail.FIELD_LIMITS["ayrinti"]]
        for _ in range(4):
            trail.record("eylem", aktor="panel", eylem="ertele", ayrinti=detail)
        trail.flush_repeats()
        summary = self.raw_items()[-1]["ayrinti"]
        assert isinstance(summary, str)
        self.assertLessEqual(len(summary), audit_trail.FIELD_LIMITS["ayrinti"])
        self.assertTrue(summary.endswith(",tekrar=3"), summary)
        kept = summary.split(",")[:-1]
        self.assertTrue(kept)
        # Yarım kalmış "anahtar=değ" parçası yazılmaz: kalan her parça özgün parçalardan biridir.
        for piece in kept:
            self.assertIn(piece, pieces)

    def test_log_payload_keeps_explicit_detail_and_extra_fields(self) -> None:
        cases = (
            (
                {"olay": "panel_baslatilamadi", "neden": "soket", "dinleyici": "ag", "ayrinti": "adres_yok"},
                "adres_yok,neden=soket,dinleyici=ag",
            ),
            # ``neden`` açık kodla aynıysa ikinci kez yazılmaz.
            (
                {"olay": "panel_baslatilamadi", "neden": "kapi_kullanimda", "dinleyici": "ag", "ayrinti": "kapi_kullanimda"},
                "kapi_kullanimda,dinleyici=ag",
            ),
            (
                {"olay": "panel_baglanti_reddi", "neden": "adres", "ayrinti": "liste_disi", "kaynak": "192.168.1.99"},
                "liste_disi,neden=adres",
            ),
            ({"olay": "panel_ayari", "etkin": True, "kapi": 8765}, "etkin=evet,kapi=8765"),
            ({"olay": "panel_baglanti_reddi", "ayrinti": "ag_disi"}, "ag_disi"),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload):
                self.assertEqual(expected, audit_trail._detail_code(payload))

    def test_detail_code_respects_the_field_limit_and_keeps_explicit_first(self) -> None:
        payload = {"olay": "panel_ayari", "ayrinti": "adres_yok", "neden": "x" * 60, "kapsam": "y" * 60, "adres": "z" * 60}
        code = audit_trail._detail_code(payload)
        self.assertLessEqual(len(code), audit_trail.FIELD_LIMITS["ayrinti"])
        self.assertTrue(code.startswith("adres_yok,neden="), code)


class RepeatSummaryFailureTests(TrailTestCase):
    def test_summary_survives_a_full_disk(self) -> None:
        trail = AuditTrail(self.data_dir, on_warning=self.warnings.append, clock=lambda: STAMP, repeat_limit=1)
        for _ in range(4):
            trail.record("panel_giris_hatali", istemci="10.0.0.5")
        with mock.patch.object(trail, "_write_locked", side_effect=OSError("disk dolu")):
            self.assertEqual(0, trail.flush_repeats())
        self.assertEqual(1, trail.flush_repeats())
        self.assertEqual(0, trail.flush_repeats())

    def test_failed_record_is_not_counted_as_written(self) -> None:
        trail = AuditTrail(self.data_dir, on_warning=self.warnings.append, clock=lambda: STAMP, repeat_limit=1)
        with mock.patch.object(trail, "_write_locked", side_effect=OSError("disk dolu")):
            self.assertFalse(trail.record("panel_giris_hatali", istemci="10.0.0.5"))
        # Sınır 1'dir; yazılamayan deneme hakkı tüketseydi bu kayıt bastırılırdı.
        self.assertTrue(trail.record("panel_giris_hatali", istemci="10.0.0.5"))


if __name__ == "__main__":
    unittest.main()
