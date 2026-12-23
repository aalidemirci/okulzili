from __future__ import annotations

import dataclasses
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import wave
from array import array

from okul_zili.audio import (
    AudioError,
    MAX_MUSIC_DURATION_SECONDS,
    MAX_PLAYBACK_SECONDS,
    MAX_WAVE_DURATION_SECONDS,
    PLAYBACK_TIMEOUT_CAP_SECONDS,
    PLAYBACK_TIMEOUT_MARGIN_SECONDS,
    PlatformAudioBackend,
    PlaybackInfo,
    PlaybackManager,
    PlaybackResult,
    PlaybackStopped,
    convert_to_pcm16_wave,
    inspect_wave,
    playback_timeout_seconds,
    validate_wave,
)
from okul_zili.audio import fallback_wave_bytes
from tests.helpers import MockAudioBackend, write_wave


class AudioTests(unittest.TestCase):
    def test_volume_control_scales_pcm_without_changing_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            original = path.read_bytes()

            class InspectBackend(MockAudioBackend):
                peak = 0

                def play_file(self, adjusted: Path, device_id: str) -> None:
                    with wave.open(str(adjusted), "rb") as source:
                        samples = array("h", source.readframes(source.getnframes()))
                    self.peak = max(abs(item) for item in samples)
                    super().play_file(adjusted, device_id)

            full = InspectBackend()
            half = InspectBackend()
            PlaybackManager(full).play(path, "varsayilan", 100)
            PlaybackManager(half).play(path, "varsayilan", 50)
            self.assertLessEqual(half.peak, full.peak * 0.51)
            self.assertEqual(original, path.read_bytes())

    def test_volume_scaled_copy_is_cached_and_reused(self) -> None:
        # D5: ölçeklenmiş kopya bir kez üretilir, sonraki çalmalar onu kullanır.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "zil.wav"
            write_wave(path)
            backend = MockAudioBackend()
            manager = PlaybackManager(backend, cache_dir=root / "onbellek")
            self.assertTrue(manager.play(path, "varsayilan", 50).success)
            cached = list((root / "onbellek").glob("*.wav"))
            self.assertEqual(1, len(cached))
            first_stamp = cached[0].stat().st_mtime_ns
            self.assertTrue(manager.play(path, "varsayilan", 50).success)
            self.assertEqual(first_stamp, cached[0].stat().st_mtime_ns)
            self.assertEqual(1, len(list((root / "onbellek").glob("*.wav"))))
            files = [value for kind, value in backend.calls if kind == "file"]
            self.assertTrue(all("yuzde-50" in name for name in files), files)
            # Kaynak değişince (boyut/mtime) yeni kopya üretilir.
            path.write_bytes(fallback_wave_bytes(140, 660))
            self.assertTrue(manager.play(path, "varsayilan", 50).success)
            self.assertEqual(2, len(list((root / "onbellek").glob("*.wav"))))

    def test_prewarm_prepares_volume_copies_before_first_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good = root / "iyi.wav"
            write_wave(good)
            missing = root / "yok.wav"
            backend = MockAudioBackend()
            manager = PlaybackManager(backend, cache_dir=root / "onbellek")
            self.assertEqual(1, manager.prewarm_volume_cache([good, missing], 70))
            self.assertEqual(0, manager.prewarm_volume_cache([good], 100))
            cached = list((root / "onbellek").glob("*.wav"))
            self.assertEqual(1, len(cached))
            stamp = cached[0].stat().st_mtime_ns
            manager.play(good, "varsayilan", 70)
            self.assertEqual(stamp, cached[0].stat().st_mtime_ns)

    def test_windows_device_name_resolves_to_real_waveout_index(self) -> None:
        devices = ("Dahili Hoparlör", "USB Ses Kartı")
        self.assertEqual(
            1,
            PlatformAudioBackend._windows_device_index("usb ses kartı", devices),
        )
        self.assertEqual(
            -1,
            PlatformAudioBackend._windows_device_index("varsayilan", devices),
        )
        with self.assertRaises(AudioError):
            PlatformAudioBackend._windows_device_index("yok", devices)

    def test_windows_availability_requires_device_to_be_openable(self) -> None:
        backend = PlatformAudioBackend()
        backend.system = "windows"
        with mock.patch.object(
            backend, "list_devices", return_value=("USB Ses Kartı",)
        ), mock.patch.object(
            backend, "_windows_device_can_open", return_value=False
        ) as probe:
            self.assertFalse(backend.is_device_available("USB Ses Kartı"))
            probe.assert_called_once_with(0)

    def test_valid_wave_plays_normally(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = MockAudioBackend()
            result = PlaybackManager(backend).play(path, "varsayilan")
            self.assertTrue(result.success)
            self.assertFalse(result.used_fallback)
            self.assertEqual([("prepare", ""), ("device", "varsayilan"), ("file", "zil.wav")], backend.calls)

    def test_missing_file_uses_fallback_beep(self) -> None:
        backend = MockAudioBackend()
        result = PlaybackManager(backend).play(Path("yok.wav"), "varsayilan")
        self.assertTrue(result.success)
        self.assertTrue(result.used_fallback)
        self.assertIn(("beep", "varsayilan"), backend.calls)

    def test_corrupt_file_uses_fallback_beep(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bozuk.wav"
            path.write_text("ses değil", encoding="utf-8")
            backend = MockAudioBackend()
            result = PlaybackManager(backend).play(path, "varsayilan")
            self.assertTrue(result.used_fallback)

    def test_playback_start_failure_uses_fallback_beep(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = MockAudioBackend(file_failure=True)
            result = PlaybackManager(backend).play(path, "varsayilan")
            self.assertTrue(result.success)
            self.assertTrue(result.used_fallback)
            self.assertIn(("beep", "varsayilan"), backend.calls)

    def test_playback_and_fallback_failure_stays_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = MockAudioBackend(file_failure=True, beep_failure=True)
            result = PlaybackManager(backend).play(path, "varsayilan")
            self.assertFalse(result.success)
            self.assertIn("yedek bip başarısız", result.message)

    def test_device_lost_during_playback_beeps_on_default_output(self) -> None:
        # O7: çalma sırasında cihaz kaybolursa yedek bip önce kaybolan
        # cihazda, o da başarısızsa varsayılan çıkışta denenir.
        class DeviceLostBackend(MockAudioBackend):
            def play_fallback_beep(self, device_id: str) -> None:
                self.calls.append(("beep", device_id))
                if device_id != "varsayilan":
                    raise RuntimeError("cihaz kayboldu")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = DeviceLostBackend(file_failure=True)
            result = PlaybackManager(backend).play(path, "usb-kart")
            self.assertTrue(result.success)
            self.assertTrue(result.used_fallback)
            self.assertIn(("beep", "usb-kart"), backend.calls)
            self.assertIn(("beep", "varsayilan"), backend.calls)
            self.assertIn("varsayılan çıkış", result.message)

    def test_missing_device_is_critical_and_cannot_beep(self) -> None:
        backend = MockAudioBackend(available=False)
        result = PlaybackManager(backend).play(Path("zil.wav"), "usb-kart")
        self.assertFalse(result.success)
        self.assertIn("cihaz", result.message.lower())
        self.assertNotIn(("beep", "usb-kart"), backend.calls)

    def test_missing_selected_device_beeps_on_available_default_output(self) -> None:
        backend = MockAudioBackend(available_devices={"varsayilan"})
        result = PlaybackManager(backend).play(Path("zil.wav"), "usb-kart")
        self.assertTrue(result.success)
        self.assertTrue(result.used_fallback)
        self.assertIn(("beep", "varsayilan"), backend.calls)
        self.assertIn("varsayılan çıkış", result.message)

    def test_playback_timeout_covers_long_ceremony_recordings(self) -> None:
        # Y2: 120 sn sabit tavan AFAD/tören kayıtlarını (~180 sn) ortadan
        # kesiyordu; zaman aşımı artık dosya süresinden türetiliyor.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "afad.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                output.writeframes(b"\x00\x00" * 8000 * 180)
            timeout = playback_timeout_seconds(path)
            self.assertGreater(timeout, 180)
            self.assertLess(timeout, 240)

    def test_playback_timeout_uses_cap_when_duration_unreadable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bozuk.wav"
            path.write_text("ses değil", encoding="utf-8")
            self.assertEqual(PLAYBACK_TIMEOUT_CAP_SECONDS, playback_timeout_seconds(path))

    def test_wave_validation_rejects_empty_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bos.wav"
            path.write_bytes(b"")
            self.assertFalse(validate_wave(path)[0])

    def test_second_simultaneous_play_is_rejected(self) -> None:
        class BlockingBackend(MockAudioBackend):
            def __init__(self) -> None:
                super().__init__()
                self.started = threading.Event()
                self.release = threading.Event()

            def play_file(self, path: Path, device_id: str) -> None:
                self.calls.append(("file", path.name))
                self.started.set()
                self.release.wait(timeout=2)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = BlockingBackend()
            manager = PlaybackManager(backend)
            first_result = []
            worker = threading.Thread(target=lambda: first_result.append(manager.play(path, "varsayilan")))
            worker.start()
            self.assertTrue(backend.started.wait(timeout=1))
            second = manager.play(path, "varsayilan")
            backend.release.set()
            worker.join(timeout=2)
            self.assertFalse(second.success)
            self.assertIn("çift çalma", second.message)
            self.assertTrue(first_result[0].success)

    def test_active_playback_can_be_stopped_without_fallback_beep(self) -> None:
        class StoppableBackend(MockAudioBackend):
            def __init__(self) -> None:
                super().__init__()
                self.started = threading.Event()
                self.release = threading.Event()

            def play_file(self, path: Path, device_id: str) -> None:
                self.calls.append(("file", path.name))
                self.started.set()
                self.release.wait(timeout=2)

            def stop_playback(self) -> None:
                super().stop_playback()
                self.release.set()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = StoppableBackend()
            manager = PlaybackManager(backend)
            result = []
            worker = threading.Thread(target=lambda: result.append(manager.play(path, "varsayilan")))
            worker.start()
            self.assertTrue(backend.started.wait(timeout=1))
            self.assertTrue(manager.stop())
            worker.join(timeout=2)
            self.assertFalse(manager.busy)
            self.assertTrue(result[0].success)
            self.assertTrue(result[0].stopped)
            self.assertIn("durduruldu", result[0].message)
            self.assertNotIn(("beep", "varsayilan"), backend.calls)

    def test_stop_without_active_playback_is_noop(self) -> None:
        backend = MockAudioBackend()
        manager = PlaybackManager(backend)
        self.assertFalse(manager.stop())
        self.assertNotIn(("stop", ""), backend.calls)


def make_wave(path: Path, width: int = 2, channels: int = 1, rate: int = 8000, frames: int = 800) -> None:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(width)
        output.setframerate(rate)
        output.writeframes(b"\x00" * (width * channels * frames))


def write_lying_wave(path: Path, real_bytes: int = 100) -> None:
    """Başlığı ~4 GB veri bildiren ama yalnız ``real_bytes`` bayt içeren PCM16 WAV."""
    header = (
        b"RIFF"
        + struct.pack("<I", 0xFFFFFFF0)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16)
        + b"data"
        + struct.pack("<I", 0xFFFFFF00)
    )
    path.write_bytes(header + b"\x00" * real_bytes)


def converter_available() -> bool:
    try:
        import miniaudio  # noqa: F401
    except ImportError:
        return shutil.which("ffmpeg") is not None
    return True


class WaveFormatTests(unittest.TestCase):
    """9.3 / U8, U14: biçim denetimi, zaman aşımı tavanı, 16 bit dışı dosyalar."""

    def test_strict_validation_accepts_pcm16_mono_and_stereo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for channels, rate in ((1, 8000), (2, 44100), (1, 48000)):
                path = Path(directory) / f"iyi-{channels}-{rate}.wav"
                make_wave(path, 2, channels, rate)
                self.assertEqual((True, "Ses dosyası kullanılabilir."), validate_wave(path))

    def test_strict_validation_rejects_non_16_bit_with_turkish_reason(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for width in (1, 3, 4):
                path = Path(directory) / f"w{width}.wav"
                make_wave(path, width)
                valid, detail = validate_wave(path)
                self.assertFalse(valid, width)
                self.assertIn(f"{width * 8} bit", detail)
                self.assertIn("16 bit PCM", detail)
                # Çalma anı denetimi eski dosyalar için hoşgörülü kalır.
                self.assertTrue(validate_wave(path, strict=False)[0], width)

    def test_strict_validation_rejects_channel_count_and_sample_rate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_wave(root / "uc-kanal.wav", 2, 3, 44100)
            valid, detail = validate_wave(root / "uc-kanal.wav")
            self.assertFalse(valid)
            self.assertIn("3 kanallı", detail)
            for rate in (4000, 96000):
                path = root / f"hiz-{rate}.wav"
                make_wave(path, 2, 1, rate, frames=rate // 10)
                valid, detail = validate_wave(path)
                self.assertFalse(valid, rate)
                self.assertIn(f"{rate} Hz", detail)

    def test_too_long_file_is_rejected_strictly_but_not_at_play_time(self) -> None:
        # Azami süre içe aktarma/ön denetim kuralıdır; çalma anında (strict=False)
        # veri klasöründe duran uzun kayıt reddedilmez.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "uzun.wav"
            make_wave(path, 2, 1, 8000, frames=8000 * 3)
            with mock.patch("okul_zili.audio.MAX_WAVE_DURATION_SECONDS", 2):
                valid, detail = validate_wave(path)
                self.assertFalse(valid)
                self.assertIn("çok uzun", detail)
                self.assertTrue(validate_wave(path, strict=False)[0])
            self.assertTrue(validate_wave(path)[0])

    def test_explicit_duration_limit_overrides_default_in_both_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "muzik.wav"
            make_wave(path, 2, 1, 8000, frames=8000 * 3)
            with mock.patch("okul_zili.audio.MAX_WAVE_DURATION_SECONDS", 2):
                # Daha geniş sınır (teneffüs müziği) varsayılanı aşan dosyayı kabul eder.
                self.assertTrue(validate_wave(path, max_duration_seconds=10)[0])
            for strict in (True, False):
                valid, detail = validate_wave(path, strict=strict, max_duration_seconds=2)
                self.assertFalse(valid, strict)
                self.assertIn("çok uzun", detail)
            self.assertGreater(MAX_MUSIC_DURATION_SECONDS, MAX_WAVE_DURATION_SECONDS)

    def test_existing_sixteen_minute_recording_plays_instead_of_beeping(self) -> None:
        # 0.9.1'de çalan 15 dakikadan uzun kullanıcı kaydı güncellemeden sonra
        # zil saatinde yedek bipe düşmemeli; içe aktarma ise yine reddeder.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "toren.wav"
            make_wave(path, 2, 1, 8000, frames=8000 * 16 * 60)
            self.assertFalse(validate_wave(path)[0])
            backend = MockAudioBackend()
            result = PlaybackManager(backend, cache_dir=root / "c").play(path, "varsayilan", 100)
            self.assertTrue(result.success, result.message)
            self.assertFalse(result.used_fallback, result.message)
            self.assertIn(("file", "toren.wav"), backend.calls)
            self.assertFalse(any(kind == "beep" for kind, _ in backend.calls))
            # Zaman aşımı dosyanın tamamını kapsar, mutlak tavanın altında kalır.
            timeout = playback_timeout_seconds(path)
            self.assertGreater(timeout, 16 * 60)
            self.assertLess(timeout, PLAYBACK_TIMEOUT_CAP_SECONDS)

    def test_platform_backend_does_not_reject_long_file_at_play_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "uzun.wav"
            make_wave(path, 2, 1, 8000, frames=8000 * 3)
            backend = PlatformAudioBackend()
            backend.system = "windows"
            with mock.patch("okul_zili.audio.MAX_WAVE_DURATION_SECONDS", 2), mock.patch.object(
                backend, "is_device_available", return_value=True
            ), mock.patch.object(backend, "_play_windows_wave") as play:
                backend.play_file(path, "varsayilan")
            play.assert_called_once()

    def test_strict_validation_rejects_header_claiming_more_than_file_holds(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "yalan.wav"
            write_lying_wave(path)
            valid, detail = validate_wave(path)
            self.assertFalse(valid)
            self.assertIn("başlık", detail)
            self.assertIn("50 kare", detail)

    def test_truncated_wave_is_rejected_strictly_but_still_playable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kirpik.wav"
            make_wave(path, 2, 1, 8000, frames=8000)
            path.write_bytes(path.read_bytes()[:-4000])
            self.assertFalse(validate_wave(path)[0])
            self.assertTrue(validate_wave(path, strict=False)[0])

    def test_bundled_sounds_pass_strict_validation(self) -> None:
        import okul_zili

        sounds = Path(okul_zili.__file__).parent / "assets" / "sounds"
        files = sorted(sounds.glob("*.wav"))
        self.assertTrue(files)
        for path in files:
            valid, detail = validate_wave(path)
            self.assertTrue(valid, f"{path.name}: {detail}")
            self.assertLess(inspect_wave(path).duration_seconds, MAX_WAVE_DURATION_SECONDS / 2)

    def test_timeout_ignores_lying_header_and_is_always_capped(self) -> None:
        # Tavan içe aktarma sınırından değil, çalmanın mutlak üst sınırından türer.
        self.assertEqual(
            MAX_PLAYBACK_SECONDS + PLAYBACK_TIMEOUT_MARGIN_SECONDS,
            PLAYBACK_TIMEOUT_CAP_SECONDS,
        )
        self.assertGreater(MAX_PLAYBACK_SECONDS, MAX_MUSIC_DURATION_SECONDS)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lying = root / "yalan.wav"
            write_lying_wave(lying)
            # Başlığa göre ~74 saat; gerçek veri 100 bayt.
            self.assertLess(playback_timeout_seconds(lying), PLAYBACK_TIMEOUT_MARGIN_SECONDS + 1)
            long_file = root / "uzun.wav"
            make_wave(long_file, 2, 1, 8000, frames=8000 * 3)
            with mock.patch("okul_zili.audio.PLAYBACK_TIMEOUT_CAP_SECONDS", 2.0):
                self.assertEqual(2.0, playback_timeout_seconds(long_file))

    def test_legacy_24_bit_file_still_plays_directly_at_full_volume(self) -> None:
        # Uyumluluk: eski sürümlerin aynen kopyaladığı 24 bit dosya %100 düzeyde
        # önceki gibi doğrudan arka uca verilir, yedek bipe düşmez.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "eski24.wav"
            make_wave(path, 3, 2, 44100)
            backend = MockAudioBackend()
            result = PlaybackManager(backend, cache_dir=Path(directory) / "c").play(path, "varsayilan", 100)
            self.assertTrue(result.success)
            self.assertFalse(result.used_fallback)
            self.assertIn(("file", "eski24.wav"), backend.calls)

    @unittest.skipUnless(converter_available(), "miniaudio/ffmpeg yok")
    def test_legacy_24_bit_file_is_converted_for_volume_instead_of_beeping(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "eski24.wav"
            make_wave(path, 3, 2, 44100, frames=4410)
            original = path.read_bytes()

            class InspectBackend(MockAudioBackend):
                widths: list[int] = []

                def play_file(self, adjusted: Path, device_id: str) -> None:
                    with wave.open(str(adjusted), "rb") as source:
                        self.widths.append(source.getsampwidth())
                    super().play_file(adjusted, device_id)

            backend = InspectBackend()
            manager = PlaybackManager(backend, cache_dir=root / "c")
            result = manager.play(path, "varsayilan", 80)
            self.assertTrue(result.success, result.message)
            self.assertFalse(result.used_fallback, result.message)
            self.assertEqual([2], backend.widths)
            self.assertNotIn(("beep", "varsayilan"), backend.calls)
            self.assertEqual(original, path.read_bytes())
            # Önbellekte yalnız bitmiş kopya kalır; geçici dosyalar temizlenir.
            self.assertEqual(1, len(list((root / "c").iterdir())))
            self.assertEqual(1, manager.prewarm_volume_cache([path], 80))

    def test_non_pcm16_volume_falls_back_with_clear_message_without_converter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "eski24.wav"
            make_wave(path, 3, 2, 44100)
            backend = MockAudioBackend()
            manager = PlaybackManager(backend, cache_dir=root / "c")
            with mock.patch(
                "okul_zili.audio.convert_to_pcm16_wave",
                side_effect=AudioError("miniaudio veya ffmpeg kurulu değil."),
            ):
                result = manager.play(path, "varsayilan", 80)
            self.assertTrue(result.used_fallback)
            self.assertIn("16 bit PCM değil", result.message)
            self.assertIn("kurulu değil", result.message)
            self.assertEqual([], list((root / "c").glob("*")))

    def test_volume_cache_is_reused_for_out_of_range_pcm16_source(self) -> None:
        # 96 kHz / çok kanallı PCM16 kaynağın kopyası sıkı denetimden geçemez;
        # önbellek isabeti sıkı denetime bağlanırsa her zilde yeniden ölçeklenir.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, channels, rate in (("hizli.wav", 2, 96000), ("dort-kanal.wav", 4, 44100)):
                path = root / name
                make_wave(path, 2, channels, rate, frames=960)
                self.assertFalse(validate_wave(path)[0])
                backend = MockAudioBackend()
                manager = PlaybackManager(backend, cache_dir=root / "c")
                import okul_zili.audio as audio_module

                with mock.patch.object(
                    audio_module, "scale_pcm16", wraps=audio_module.scale_pcm16
                ) as scale:
                    for _ in range(3):
                        result = manager.play(path, "varsayilan", 80)
                        self.assertTrue(result.success and not result.used_fallback, result.message)
                    self.assertEqual(1, scale.call_count, name)
                    # Ön ısıtma da hazır kopyayı yeniden üretmez.
                    self.assertEqual(1, manager.prewarm_volume_cache([path], 80))
                    self.assertEqual(1, scale.call_count, name)

    def test_ffmpeg_branch_normalizes_rate_and_channels(self) -> None:
        # Pardus paketi yalnız ffmpeg içerir; miniaudio yokmuş gibi sınanır.
        import subprocess

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "kaynak.flac"
            target = Path(directory) / "hedef.wav"
            completed = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.dict("sys.modules", {"miniaudio": None}), mock.patch(
                "okul_zili.audio.shutil.which", return_value="/usr/bin/ffmpeg"
            ) as which, mock.patch(
                "okul_zili.audio.subprocess.run", return_value=completed
            ) as run:
                convert_to_pcm16_wave(source, target)
            which.assert_called_once_with("ffmpeg")
            command = run.call_args.args[0]
            self.assertEqual("/usr/bin/ffmpeg", command[0])
            self.assertEqual(str(target), command[-1])
            self.assertEqual(str(source), command[command.index("-i") + 1])
            self.assertEqual("pcm_s16le", command[command.index("-acodec") + 1])
            # miniaudio yoluyla aynı çıktı: 44,1 kHz, çift kanal.
            self.assertEqual("44100", command[command.index("-ar") + 1])
            self.assertEqual("2", command[command.index("-ac") + 1])
            self.assertLess(command.index("-i"), command.index("-ar"))
            self.assertIn("-nostdin", command)
            self.assertFalse(run.call_args.kwargs.get("check", False))
            self.assertTrue(run.call_args.kwargs.get("timeout"))

    def test_ffmpeg_branch_wraps_failures_as_audio_error(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "kaynak.flac"
            target = Path(directory) / "hedef.wav"
            with mock.patch.dict("sys.modules", {"miniaudio": None}):
                with mock.patch("okul_zili.audio.shutil.which", return_value=None):
                    with self.assertRaises(AudioError) as missing:
                        convert_to_pcm16_wave(source, target)
                self.assertIn("kurulu değil", str(missing.exception))
                with mock.patch("okul_zili.audio.shutil.which", return_value="ffmpeg"):
                    failed = subprocess.CompletedProcess([], 1, "", "Invalid data found\n")
                    with mock.patch("okul_zili.audio.subprocess.run", return_value=failed):
                        with self.assertRaises(AudioError) as bad:
                            convert_to_pcm16_wave(source, target)
                    self.assertEqual("Invalid data found", str(bad.exception))
                    for error in (
                        subprocess.TimeoutExpired("ffmpeg", 90),
                        OSError("çalıştırılamıyor"),
                    ):
                        with mock.patch("okul_zili.audio.subprocess.run", side_effect=error):
                            with self.assertRaises(AudioError) as wrapped:
                                convert_to_pcm16_wave(source, target)
                        self.assertIn("ffmpeg çalıştırılamadı", str(wrapped.exception))

    def test_device_probe_exception_enters_fallback_chain(self) -> None:
        # U14: is_device_available istisnası play() dışına kaçmaz.
        class ProbeFailsBackend(MockAudioBackend):
            def is_device_available(self, device_id: str) -> bool:
                self.calls.append(("device", device_id))
                raise OSError("sürücü yanıt vermiyor")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = ProbeFailsBackend()
            manager = PlaybackManager(backend)
            result = manager.play(path, "varsayilan")
            self.assertTrue(result.success)
            self.assertTrue(result.used_fallback)
            self.assertIn("denetlenemedi", result.message)
            self.assertIn(("beep", "varsayilan"), backend.calls)
            self.assertFalse(manager.busy)

    def test_device_probe_and_beep_failure_is_reported_not_raised(self) -> None:
        class DeadBackend(MockAudioBackend):
            def is_device_available(self, device_id: str) -> bool:
                raise OSError("sürücü yanıt vermiyor")

        backend = DeadBackend(beep_failure=True)
        manager = PlaybackManager(backend)
        result = manager.play(Path("zil.wav"), "usb-kart")
        self.assertFalse(result.success)
        self.assertIn("yedek bip başarısız", result.message)
        self.assertFalse(manager.busy)

    def test_prepare_exception_enters_fallback_chain(self) -> None:
        class PrepareFailsBackend(MockAudioBackend):
            def prepare_playback(self) -> None:
                raise RuntimeError("hazırlık hatası")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "zil.wav"
            write_wave(path)
            backend = PrepareFailsBackend()
            manager = PlaybackManager(backend)
            result = manager.play(path, "varsayilan")
            self.assertTrue(result.used_fallback)
            self.assertIn("hazırlanamadı", result.message)
            self.assertNotIn(("file", "zil.wav"), backend.calls)
            self.assertFalse(manager.busy)
            self.assertIsNone(manager.current())


class FlaggedBackend(MockAudioBackend):
    """Gerçek arka uç gibi kendi durdurma bayrağını tutan sahte arka uç.

    ``prepare_playback`` bayrağı temizler, ``stop_playback`` kurar;
    ``play_file`` bayrak kurulana ya da ``hold`` süresi dolana kadar "çalar".
    ``on_prepare`` kancası, eski kodda durdurmanın kaybolduğu pencereye
    (kilit alındı, bayraklar henüz temizlenmedi/yeni temizlendi) girmeyi sağlar.
    """

    def __init__(self, hold: float = 2.0) -> None:
        super().__init__()
        self.hold = hold
        self.flag = threading.Event()
        self.started = threading.Event()
        self.on_prepare = None
        self.completed = 0
        self.interrupted = 0
        self.concurrent = 0
        self.max_concurrent = 0
        self._count_lock = threading.Lock()

    def prepare_playback(self) -> None:
        if self.on_prepare is not None:
            self.on_prepare()
        self.flag.clear()
        super().prepare_playback()

    def stop_playback(self) -> None:
        super().stop_playback()
        self.flag.set()

    def play_file(self, path: Path, device_id: str) -> None:
        with self._count_lock:
            self.concurrent += 1
            self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            self.calls.append(("file", path.name))
            self.started.set()
            if self.flag.wait(self.hold):
                self.interrupted += 1
                raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
            self.completed += 1
        finally:
            with self._count_lock:
                self.concurrent -= 1


class PlaybackGenerationTests(unittest.TestCase):
    """9.4 / U13: çalma kuşağı, atomik durdurma, "şu an çalan" bilgisi."""

    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.path = Path(self._directory.name) / "zil.wav"
        write_wave(self.path)

    def _play_in_thread(self, manager: PlaybackManager, **kwargs) -> tuple[threading.Thread, list]:
        results: list = []
        worker = threading.Thread(
            target=lambda: results.append(manager.play(self.path, "varsayilan", **kwargs))
        )
        worker.start()
        return worker, results

    def test_tokens_increase_and_old_constructor_calls_still_work(self) -> None:
        manager = PlaybackManager(MockAudioBackend())
        first = manager.play(self.path, "varsayilan")
        second = manager.play(self.path, "varsayilan")
        self.assertEqual(1, first.token)
        self.assertEqual(2, second.token)
        self.assertEqual(0, PlaybackResult(True, False, "eski çağrı").token)
        self.assertEqual(0, PlaybackResult(True, False, "eski", True).token)

    def test_busy_result_has_no_token_and_does_not_consume_generation(self) -> None:
        backend = FlaggedBackend()
        manager = PlaybackManager(backend)
        worker, results = self._play_in_thread(manager)
        self.assertTrue(backend.started.wait(timeout=2))
        rejected = manager.play(self.path, "varsayilan", label="ikinci")
        self.assertTrue(rejected.busy)
        self.assertEqual(0, rejected.token)
        self.assertEqual(1, manager.current().token)
        manager.stop()
        worker.join(timeout=3)
        self.assertEqual(1, results[0].token)

    def test_current_reports_label_source_and_busy_since(self) -> None:
        ticks = iter([100.0, 200.0])
        backend = FlaggedBackend()
        manager = PlaybackManager(backend, monotonic=lambda: next(ticks))
        self.assertIsNone(manager.current())
        self.assertIsNone(manager.busy_since)
        worker, results = self._play_in_thread(manager, label="1. ders öğrenci zili", source="zamanli")
        self.assertTrue(backend.started.wait(timeout=2))
        info = manager.current()
        self.assertEqual(
            PlaybackInfo("1. ders öğrenci zili", "zamanli", 100.0, 1), info
        )
        self.assertEqual(100.0, manager.busy_since)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            info.label = "değişti"  # type: ignore[misc]
        self.assertTrue(manager.stop())
        worker.join(timeout=3)
        self.assertIsNone(manager.current())
        self.assertIsNone(manager.busy_since)
        self.assertFalse(manager.busy)
        self.assertTrue(results[0].stopped)

    def test_label_defaults_to_file_stem(self) -> None:
        seen: list = []

        class PeekBackend(MockAudioBackend):
            def play_file(inner, path: Path, device_id: str) -> None:  # noqa: N805
                seen.append(manager.current())

        manager = PlaybackManager(PeekBackend())
        manager.play(self.path, "varsayilan")
        self.assertEqual("zil", seen[0].label)
        self.assertEqual("", seen[0].source)

    def test_stop_during_start_window_is_not_lost(self) -> None:
        # Eski kod: play() kilidi alıp bayrakları temizlerken gelen stop()
        # True dönüyor ama arka uç bayrağı prepare_playback ile silindiği için
        # ses baştan sona çalıyordu. Kanca tam o pencerede stop() çağırır.
        backend = FlaggedBackend(hold=3.0)
        manager = PlaybackManager(backend)
        stop_results: list = []
        stopper = threading.Thread(target=lambda: stop_results.append(manager.stop()))

        def hook() -> None:
            backend.on_prepare = None
            stopper.start()
            # Yeni kodda stop() iç kilitte bekler; eski kodda burada tamamlanırdı.
            stopper.join(timeout=0.3)

        backend.on_prepare = hook
        started = time.monotonic()
        result = manager.play(self.path, "varsayilan")
        elapsed = time.monotonic() - started
        stopper.join(timeout=3)
        self.assertEqual([True], stop_results)
        self.assertTrue(result.stopped)
        self.assertEqual(0, backend.completed, "durdurma kayboldu; ses sonuna kadar çaldı")
        self.assertLess(elapsed, 2.0)
        self.assertNotIn(("beep", "varsayilan"), backend.calls)

    def test_stop_with_old_token_does_not_kill_newer_playback(self) -> None:
        backend = FlaggedBackend()
        manager = PlaybackManager(backend)
        worker, results = self._play_in_thread(manager, label="eski", source="elle")
        self.assertTrue(backend.started.wait(timeout=2))
        old_token = manager.current().token
        self.assertTrue(manager.stop(token=old_token))
        worker.join(timeout=3)
        self.assertTrue(results[0].stopped)
        self.assertEqual(old_token, results[0].token)

        backend.started.clear()
        worker, results = self._play_in_thread(manager, label="İstiklâl Marşı", source="zamanli")
        self.assertTrue(backend.started.wait(timeout=2))
        stops_before = backend.calls.count(("stop", ""))
        # Eski oynatma için gecikmiş durdurma: yenisine dokunmaz.
        self.assertFalse(manager.stop(token=old_token))
        outcome = manager.stop_with_info(token=old_token)
        self.assertFalse(outcome)
        self.assertIsNone(outcome.playback)
        self.assertEqual(stops_before, backend.calls.count(("stop", "")))
        self.assertFalse(backend.flag.is_set())
        self.assertTrue(manager.busy)
        new_token = manager.current().token
        self.assertGreater(new_token, old_token)
        outcome = manager.stop_with_info(token=new_token)
        self.assertTrue(outcome)
        self.assertEqual("İstiklâl Marşı", outcome.playback.label)
        self.assertEqual("zamanli", outcome.playback.source)
        worker.join(timeout=3)
        self.assertTrue(results[0].stopped)
        self.assertEqual(outcome.playback, manager.last_stopped)

    def test_stop_reports_what_was_stopped(self) -> None:
        backend = FlaggedBackend()
        manager = PlaybackManager(backend)
        self.assertIsNone(manager.last_stopped)
        idle = manager.stop_with_info()
        self.assertFalse(idle)
        self.assertIsNone(idle.playback)
        worker, _results = self._play_in_thread(manager, label="Anons", source="elle")
        self.assertTrue(backend.started.wait(timeout=2))
        outcome = manager.stop_with_info()
        worker.join(timeout=3)
        self.assertTrue(outcome.stopped)
        self.assertEqual(("Anons", "elle", 1), (outcome.playback.label, outcome.playback.source, outcome.playback.token))
        self.assertEqual(outcome.playback, manager.last_stopped)

    def test_stale_stop_flag_does_not_leak_into_next_playback(self) -> None:
        backend = FlaggedBackend(hold=0.05)
        manager = PlaybackManager(backend)
        worker, results = self._play_in_thread(manager)
        self.assertTrue(backend.started.wait(timeout=2))
        manager.stop()
        worker.join(timeout=3)
        self.assertTrue(results[0].stopped)
        following = manager.play(self.path, "varsayilan")
        self.assertTrue(following.success)
        self.assertFalse(following.stopped)
        self.assertEqual(1, backend.completed)

    def test_concurrent_players_and_stoppers_never_overlap_or_leak_lock(self) -> None:
        backend = FlaggedBackend(hold=0.01)
        manager = PlaybackManager(backend)
        errors: list[BaseException] = []
        results: list = []
        results_lock = threading.Lock()
        barrier = threading.Barrier(12)

        def player() -> None:
            try:
                barrier.wait(timeout=5)
                for _ in range(25):
                    outcome = manager.play(self.path, "varsayilan", source="test")
                    with results_lock:
                        results.append(outcome)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def stopper() -> None:
            try:
                barrier.wait(timeout=5)
                for _ in range(200):
                    manager.stop()
                    manager.current()
                    manager.busy_since
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=player) for _ in range(8)]
        threads += [threading.Thread(target=stopper) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual([], errors)
        self.assertEqual(1, backend.max_concurrent)
        self.assertFalse(manager.busy)
        self.assertIsNone(manager.current())
        played = [item for item in results if not item.busy]
        tokens = [item.token for item in played]
        self.assertEqual(len(tokens), len(set(tokens)))
        self.assertTrue(all(item.success for item in played))
        self.assertFalse(any(item.used_fallback for item in played))
        # Kilidi alan her oynatma arka uca tam bir kez ulaşır.
        self.assertEqual(backend.interrupted + backend.completed, len(played))


class LinuxPlayerFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "zil.wav"
        write_wave(self.path)
        self.backend = PlatformAudioBackend()
        self.backend.system = "linux"
        self.tried: list[str] = []
        for patcher in (
            mock.patch.object(self.backend, "is_device_available", return_value=True),
            mock.patch("okul_zili.audio.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _play(self, failing: dict[str, Exception]) -> None:
        def run(player: str, _path: Path, _device: str) -> None:
            self.tried.append(player)
            if player in failing:
                raise failing[player]

        with mock.patch.object(self.backend, "_run_linux_player", side_effect=run):
            self.backend.play_file(self.path, "varsayilan")

    def test_next_player_is_tried_when_the_first_cannot_connect(self) -> None:
        self._play({"paplay": AudioError("bağlantı reddedildi")})
        self.assertEqual(["paplay", "pw-play"], self.tried)

    def test_error_names_every_player(self) -> None:
        failing = {name: AudioError("yok") for name in PlatformAudioBackend.LINUX_PLAYERS}
        with self.assertRaises(AudioError) as caught:
            self._play(failing)
        for name in PlatformAudioBackend.LINUX_PLAYERS:
            self.assertIn(name, str(caught.exception))

    def test_user_stop_does_not_start_another_player(self) -> None:
        with self.assertRaises(PlaybackStopped):
            self._play({"paplay": PlaybackStopped("durduruldu")})
        self.assertEqual(["paplay"], self.tried)

    def test_sound_cut_in_the_middle_is_not_played_twice(self) -> None:
        with mock.patch.object(PlatformAudioBackend, "PLAYER_RETRY_SECONDS", -1.0), self.assertRaises(AudioError):
            self._play({"paplay": AudioError("koptu")})
        self.assertEqual(["paplay"], self.tried)

    def test_dummy_output_is_not_a_sound_device(self) -> None:
        # Ses kartı yokken PulseAudio/PipeWire "auto_null" açar: hiçbir şey duyulmaz.
        def devices(output: str) -> tuple[str, ...]:
            result = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
            with mock.patch("okul_zili.audio.subprocess.run", return_value=result):
                return PlatformAudioBackend._linux_devices()

        self.assertEqual((), devices("0\tauto_null\tmodule-null-sink.c\ts16le\n"))
        self.assertEqual(("hoparlor",), devices("0\tauto_null\tx\n1\thoparlor\tx\n"))


class CorruptWaveTests(unittest.TestCase):
    def test_chunk_running_past_the_file_is_reported_not_raised(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bozuk.wav"
            write_wave(path)
            with mock.patch("okul_zili.audio.wave.open", side_effect=RuntimeError):
                with self.assertRaises(wave.Error):
                    inspect_wave(path)
                valid, message = validate_wave(path)
            self.assertFalse(valid)
            self.assertTrue(message)


if __name__ == "__main__":
    unittest.main()
