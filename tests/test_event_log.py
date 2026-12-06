from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from okul_zili.audit_trail import mask_address
from okul_zili.event_log import configure_logging, export_masked_log, log_event, masked_log_lines


class EventLogTests(unittest.TestCase):
    def test_log_is_structured_turkish_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "olay.jsonl"
            logger = configure_logging(path, max_bytes=10_000, backup_count=2)
            log_event(
                logger,
                "zil_sonucu",
                level="kritik",
                mesaj="Ses cihazı yok",
                olay="bu değer çekirdek alanı bozamaz",
            )
            for handler in logger.handlers:
                handler.flush()
            item = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual("zil_sonucu", item["olay"])
            self.assertEqual("kritik", item["seviye"])
            self.assertIn("zaman", item)
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()

    def test_log_rotates_and_switches_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "bir" / "olay.jsonl"
            logger = configure_logging(first, max_bytes=180, backup_count=2)
            for index in range(12):
                log_event(logger, "uzun_olay", sıra=index, açıklama="x" * 80)
            for handler in logger.handlers:
                handler.flush()
            self.assertTrue(first.with_name("olay.jsonl.1").exists())

            second = root / "iki" / "olay.jsonl"
            logger = configure_logging(second, max_bytes=180, backup_count=2)
            log_event(logger, "yeni_dizin")
            for handler in logger.handlers:
                handler.flush()
            self.assertIn("yeni_dizin", second.read_text(encoding="utf-8"))
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


class MaskedLogLinesTests(unittest.TestCase):
    """Dışa aktarılan olay günlüğünde ağ adresleri maskelenir (5a)."""

    ZAMAN = "2026-12-06T10:15:00+03:00"

    def line(self, **fields: object) -> str:
        return json.dumps({"zaman": self.ZAMAN, **fields}, ensure_ascii=False, sort_keys=True)

    def test_private_address_is_masked(self) -> None:
        (masked,) = masked_log_lines([self.line(olay="panel_giris", kaynak="192.168.1.37")])
        item = json.loads(masked)
        self.assertEqual("192.168.1.x", item["kaynak"])
        self.assertNotIn("192.168.1.37", masked)

    def test_loopback_address_uses_mask_address_label(self) -> None:
        (masked,) = masked_log_lines([self.line(olay="panel_giris", kaynak="127.0.0.1")])
        self.assertEqual(mask_address("127.0.0.1"), json.loads(masked)["kaynak"])
        self.assertNotIn("127.0.0.1", masked)

    def test_address_inside_free_text_and_nested_values_is_masked(self) -> None:
        (masked,) = masked_log_lines(
            [
                self.line(
                    olay="panel_reddedildi",
                    mesaj="istemci 10.0.0.5:51234 reddedildi",
                    ayrinti={"adres": "172.16.4.20", "liste": ["192.168.0.9", 3]},
                    adet=2,
                )
            ]
        )
        item = json.loads(masked)
        self.assertEqual("istemci 10.0.0.x reddedildi", item["mesaj"])
        self.assertEqual("172.16.4.x", item["ayrinti"]["adres"])
        self.assertEqual(["192.168.0.x", 3], item["ayrinti"]["liste"])
        self.assertEqual(2, item["adet"])
        for raw in ("10.0.0.5", "51234", "172.16.4.20", "192.168.0.9"):
            self.assertNotIn(raw, masked)

    def test_time_field_is_kept_verbatim(self) -> None:
        (masked,) = masked_log_lines([self.line(olay="zil_sonucu", kaynak="192.168.1.37")])
        item = json.loads(masked)
        self.assertEqual(self.ZAMAN, item["zaman"])
        self.assertEqual("zil_sonucu", item["olay"])

    def test_broken_json_line_is_masked_as_a_whole(self) -> None:
        lines = masked_log_lines(['{"kaynak": "192.168.1.37", bozuk', "", "[1, 2]"])
        self.assertEqual([mask_address('{"kaynak": "192.168.1.37", bozuk'), "", "[1, 2]"], lines)
        self.assertNotIn("192.168.1.37", lines[0])
        self.assertIn("192.168.1.x", lines[0])

    def test_line_endings_are_dropped_and_line_count_kept(self) -> None:
        source = [self.line(olay="a", kaynak="192.168.1.37") + "\n", self.line(olay="b") + "\r\n"]
        lines = masked_log_lines(source)
        self.assertEqual(2, len(lines))
        self.assertFalse([line for line in lines if line.endswith(("\n", "\r"))])
        self.assertEqual(["a", "b"], [json.loads(line)["olay"] for line in lines])

    def test_written_log_round_trips_through_masking(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "olay.jsonl"
            logger = configure_logging(path, max_bytes=10_000, backup_count=2)
            log_event(logger, "panel_giris", kaynak="192.168.1.37", mesaj="Gülşen öğretmen")
            for handler in list(logger.handlers):
                handler.flush()
                logger.removeHandler(handler)
                handler.close()
            raw = path.read_text(encoding="utf-8").splitlines()
            (masked,) = masked_log_lines(raw)
            original = json.loads(raw[0])
            item = json.loads(masked)
            self.assertEqual(original["zaman"], item["zaman"])
            self.assertEqual("192.168.1.x", item["kaynak"])
            self.assertEqual("Gülşen öğretmen", item["mesaj"])


class ExportMaskedLogTests(unittest.TestCase):
    """Dışa aktarma satırları yalnız satır sonunda böler (inceleme bulgusu).

    ``log_event`` ``ensure_ascii=False`` yazdığı için U+2028/U+2029/U+0085
    kaçışsız kalır; ``str.splitlines`` bunlarda da böler ve JSON satırını
    ikiye ayırırdı.
    """

    def test_unicode_line_separators_do_not_split_a_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "okul-zili.jsonl"
            destination = Path(tmp) / "disa.jsonl"
            records = [
                {"zaman": "2026-12-06T10:15:00+03:00", "olay": "a", "neden": "x y 192.168.1.5"},
                {"zaman": "2026-12-06T10:16:00+03:00", "olay": "b", "neden": "p q\x85r"},
            ]
            source.write_text(
                "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records),
                encoding="utf-8",
                newline="\n",
            )
            count = export_masked_log(source, destination)
            lines = destination.read_bytes().decode("utf-8").split("\n")
            self.assertEqual(2, count)
            self.assertEqual("", lines[-1])
            parsed = [json.loads(line) for line in lines[:-1]]
            self.assertEqual(["a", "b"], [item["olay"] for item in parsed])
            self.assertEqual("x y 192.168.1.x", parsed[0]["neden"])
            self.assertNotIn("192.168.1.5", destination.read_text(encoding="utf-8"))

    def test_crlf_endings_are_normalised(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "okul-zili.jsonl"
            destination = Path(tmp) / "disa.jsonl"
            source.write_bytes(b'{"olay": "a"}\r\n{"olay": "b"}\r\n')
            self.assertEqual(2, export_masked_log(source, destination))
            self.assertEqual(b'{"olay": "a"}\n{"olay": "b"}\n', destination.read_bytes())


if __name__ == "__main__":
    unittest.main()
