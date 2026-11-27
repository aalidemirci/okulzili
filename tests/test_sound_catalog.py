from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import wave

from okul_zili.audio import AudioError, validate_wave
from okul_zili.sound_catalog import MEB_CENTRAL_BELL_PAGE, SOUND_BY_ID, import_audio_file
from tests.helpers import write_wave


def _converter_available() -> bool:
    try:
        import miniaudio  # noqa: F401
    except ImportError:
        return shutil.which("ffmpeg") is not None
    return True


class SoundCatalogTests(unittest.TestCase):
    def test_lesson_bells_are_packaged_as_official_meb_sounds(self) -> None:
        self.assertTrue(MEB_CENTRAL_BELL_PAGE.startswith("https://meb.gov.tr/"))
        for sound_id in ("ogrenci", "ogretmen", "teneffus", "blok_gecis"):
            definition = SOUND_BY_ID[sound_id]
            self.assertEqual(MEB_CENTRAL_BELL_PAGE, definition.source_page)
            self.assertIsNone(definition.official_url)
            self.assertEqual("MEB Resmî Zil Sesleri", definition.category)
            self.assertEqual("meb_paket", definition.source_kind)

    def test_valid_wave_is_imported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kaynak.wav"
            destination = root / "sesler" / "ogrenci.wav"
            write_wave(source)
            import_audio_file(source, destination)
            self.assertTrue(destination.is_file())

    def test_unsupported_extension_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "ses.txt"
            source.write_text("ses değil", encoding="utf-8")
            with self.assertRaises(ValueError):
                import_audio_file(source, root / "sonuc.wav")

    def test_failed_conversion_preserves_existing_sound(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "bozuk.mp3"
            destination = root / "sesler" / "ogretmen.wav"
            source.write_bytes(b"mp3-degil")
            write_wave(destination)
            before = destination.read_bytes()
            with self.assertRaises(ValueError):
                import_audio_file(source, destination)
            self.assertEqual(before, destination.read_bytes())

    @staticmethod
    def _make_wave(path: Path, width: int, channels: int = 2, rate: int = 44100, frames: int = 4410) -> None:
        with wave.open(str(path), "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(width)
            output.setframerate(rate)
            output.writeframes(b"\x00" * (width * channels * frames))

    def test_pcm16_wave_is_copied_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kaynak.wav"
            destination = root / "sesler" / "ogrenci.wav"
            write_wave(source)
            with mock.patch("okul_zili.sound_catalog.convert_to_pcm16_wave") as converter:
                import_audio_file(source, destination)
            converter.assert_not_called()
            self.assertEqual(source.read_bytes(), destination.read_bytes())

    @unittest.skipUnless(_converter_available(), "miniaudio/ffmpeg yok")
    def test_non_16_bit_wave_is_converted_instead_of_copied(self) -> None:
        # U8: 8/24/32 bit WAV "geçerli RIFF" diye aynen kopyalanmaz.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for width in (1, 3, 4):
                source = root / f"kaynak{width}.wav"
                destination = root / "sesler" / f"sonuc{width}.wav"
                self._make_wave(source, width)
                import_audio_file(source, destination)
                with wave.open(str(destination), "rb") as result:
                    self.assertEqual(2, result.getsampwidth(), width)
                    self.assertEqual(2, result.getnchannels(), width)
                    self.assertEqual(44100, result.getframerate(), width)
                    self.assertEqual(4410, result.getnframes(), width)
                self.assertTrue(validate_wave(destination)[0])
            leftovers = [item.name for item in (root / "sesler").iterdir() if item.name.startswith(".")]
            self.assertEqual([], leftovers)

    def test_non_16_bit_wave_is_rejected_clearly_when_converter_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kaynak24.wav"
            destination = root / "sesler" / "ogretmen.wav"
            self._make_wave(source, 3)
            write_wave(destination)
            before = destination.read_bytes()
            with mock.patch(
                "okul_zili.sound_catalog.convert_to_pcm16_wave",
                side_effect=AudioError(
                    "Bu ses biçimini dönüştürmek için miniaudio veya ffmpeg kurulu değil."
                ),
            ):
                with self.assertRaises(ValueError) as caught:
                    import_audio_file(source, destination)
            message = str(caught.exception)
            self.assertIn("24 bit", message)
            self.assertIn("kurulu değil", message)
            self.assertEqual(before, destination.read_bytes())
            self.assertEqual(["ogretmen.wav"], [item.name for item in (root / "sesler").iterdir()])

    def test_converted_result_must_still_pass_strict_validation(self) -> None:
        # Dönüştürücü kurallara uymayan çıktı üretirse (ör. azami süreyi aşan)
        # içe aktarma reddedilir ve eski ses korunur.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kaynak24.wav"
            destination = root / "sesler" / "ogretmen.wav"
            self._make_wave(source, 3)
            write_wave(destination)
            before = destination.read_bytes()

            def fake_convert(_source: Path, target: Path) -> None:
                self._make_wave(target, 2, 1, 96000)

            with mock.patch("okul_zili.sound_catalog.convert_to_pcm16_wave", side_effect=fake_convert):
                with self.assertRaises(ValueError) as caught:
                    import_audio_file(source, destination)
            self.assertIn("96000 Hz", str(caught.exception))
            self.assertEqual(before, destination.read_bytes())

    def test_music_slot_accepts_longer_file_with_explicit_limit(self) -> None:
        # Teneffüs müziği için çağıran daha geniş süre sınırı geçirir.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "muzik.wav"
            destination = root / "sesler" / "muzik_bach_prelud.wav"
            self._make_wave(source, 2, 1, 8000, frames=8000 * 3)
            with mock.patch("okul_zili.audio.MAX_WAVE_DURATION_SECONDS", 2):
                with self.assertRaises(ValueError) as caught:
                    import_audio_file(source, destination)
                self.assertIn("çok uzun", str(caught.exception))
                self.assertFalse(destination.exists())
                import_audio_file(source, destination, max_duration_seconds=10)
            self.assertEqual(source.read_bytes(), destination.read_bytes())
            with self.assertRaises(ValueError):
                import_audio_file(source, root / "sesler" / "baska.wav", max_duration_seconds=2)


if __name__ == "__main__":
    unittest.main()
