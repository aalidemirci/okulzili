from array import array
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock
import wave

from okul_zili.recess_music import RecessMusicManager, scaled_wave
from tests.helpers import write_wave


class RecessMusicTests(unittest.TestCase):
    def test_scaled_wave_applies_hard_volume_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            destination = root / "scaled.wav"
            write_wave(source)
            with wave.open(str(source), "rb") as original:
                original_samples = array("h", original.readframes(original.getnframes()))
            scaled_wave(source, destination, 20)
            with wave.open(str(destination), "rb") as result:
                scaled_samples = array("h", result.readframes(result.getnframes()))
            self.assertEqual(len(original_samples), len(scaled_samples))
            self.assertLessEqual(max(abs(item) for item in scaled_samples), max(abs(item) for item in original_samples) * 0.21)

    def test_scaled_wave_caps_requested_volume_at_forty_percent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            destination = root / "scaled.wav"
            write_wave(source)
            scaled_wave(source, destination, 100)
            with wave.open(str(source), "rb") as original, wave.open(str(destination), "rb") as result:
                original_samples = array("h", original.readframes(original.getnframes()))
                scaled_samples = array("h", result.readframes(result.getnframes()))
            self.assertLessEqual(max(abs(item) for item in scaled_samples), max(abs(item) for item in original_samples) * 0.41)

    def test_scaled_wave_uses_unique_temporary_file(self) -> None:
        # U14: sabit ".yeni" adı eşzamanlı iki ölçeklemede çakışıyordu.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            destination = root / "onbellek" / "scaled.wav"
            write_wave(source)
            seen: list[str] = []
            real_open = wave.open

            def spy_open(target, mode=None):
                if mode == "wb":
                    seen.append(Path(target).name)
                return real_open(target, mode)

            with mock.patch("okul_zili.recess_music.wave.open", side_effect=spy_open):
                scaled_wave(source, destination, 20)
                scaled_wave(source, destination, 20)
            self.assertEqual(2, len(seen))
            self.assertNotEqual(seen[0], seen[1])
            self.assertEqual(["scaled.wav"], [item.name for item in destination.parent.iterdir()])

    def test_concurrent_scaling_to_same_destination_does_not_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            destination = root / "onbellek" / "scaled.wav"
            with wave.open(str(source), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                output.writeframes(b"\x10\x00" * 40_000)
            errors: list[str] = []
            barrier = threading.Barrier(4)

            def run() -> None:
                try:
                    barrier.wait(timeout=5)
                    scaled_wave(source, destination, 20)
                except FileNotFoundError as exc:
                    # Eski kusur: bir iş parçacığı diğerinin geçici dosyasını siliyordu.
                    errors.append(repr(exc))
                except PermissionError:
                    # Windows'ta hedef başka iş parçacığınca değiştirilirken
                    # replace reddedilebilir; bu çakışma değil, işletim sistemi kilididir.
                    pass

            threads = [threading.Thread(target=run) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            self.assertEqual([], errors)
            self.assertTrue(destination.is_file())
            leftovers = [item.name for item in destination.parent.iterdir() if item.name != "scaled.wav"]
            self.assertEqual([], leftovers)


class _FlagBackend:
    """Kendi durdurma bayrağını tutan sahte arka uç (gerçek ses çalmaz)."""

    def __init__(self) -> None:
        self.flag = threading.Event()
        self.on_prepare = None
        self.started = threading.Event()
        self.play_calls = 0
        self.completed = 0

    def prepare_playback(self) -> None:
        if self.on_prepare is not None:
            self.on_prepare()
        self.flag.clear()

    def stop_playback(self) -> None:
        self.flag.set()

    def is_device_available(self, device_id: str) -> bool:
        return True

    def play_file(self, path: Path, device_id: str) -> None:
        self.play_calls += 1
        self.started.set()
        if not self.flag.wait(3.0):
            self.completed += 1


class RecessMusicManagerTests(unittest.TestCase):
    def _manager(self, root: Path) -> tuple[RecessMusicManager, _FlagBackend, Path]:
        source = root / "muzik.wav"
        write_wave(source)
        manager = RecessMusicManager(root / "onbellek")
        backend = _FlagBackend()
        manager.backend = backend  # type: ignore[assignment]
        return manager, backend, source

    def _wait_inactive(self, manager: RecessMusicManager, backend: _FlagBackend) -> None:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            names = {thread.name for thread in threading.enumerate()}
            if not manager.active and "teneffus-muzigi" not in names:
                return
            time.sleep(0.01)
        self.fail("teneffüs müziği işçisi durmadı")

    def test_stop_interrupts_active_music(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manager, backend, source = self._manager(Path(directory))
            self.assertTrue(manager.start(source, "varsayilan", 20, datetime.now() + timedelta(minutes=5)))
            self.assertTrue(backend.started.wait(timeout=3))
            self.assertTrue(manager.active)
            self.assertTrue(manager.stop())
            self._wait_inactive(manager, backend)
            self.assertEqual(1, backend.play_calls)
            self.assertEqual(0, backend.completed)

    def test_music_longer_than_bell_limit_still_starts(self) -> None:
        # Zil/tören sınırını (15 dk) aşan müzik dosyası teneffüs müziği olarak
        # kabul edilir; müziğin kendi, daha geniş sınırı vardır.
        with tempfile.TemporaryDirectory() as directory:
            manager, backend, source = self._manager(Path(directory))
            with mock.patch("okul_zili.audio.MAX_WAVE_DURATION_SECONDS", 0.01):
                started = manager.start(
                    source, "varsayilan", 20, datetime.now() + timedelta(minutes=5)
                )
            self.assertTrue(started, manager.last_error)
            self.assertEqual("", manager.last_error)
            self.assertTrue(backend.started.wait(timeout=3))
            manager.stop()
            self._wait_inactive(manager, backend)

    def test_rejected_start_reports_reason(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manager, backend, source = self._manager(Path(directory))
            later = datetime.now() + timedelta(minutes=5)
            with mock.patch("okul_zili.recess_music.MAX_MUSIC_DURATION_SECONDS", 0.01):
                self.assertFalse(manager.start(source, "varsayilan", 20, later))
            self.assertIn("çok uzun", manager.last_error)
            self.assertFalse(manager.start(Path(directory) / "yok.wav", "varsayilan", 20, later))
            self.assertIn("bulunamadı", manager.last_error)
            # Süresi dolmuş istek hata değildir; gerekçe alanı temizlenir.
            self.assertFalse(
                manager.start(source, "varsayilan", 20, datetime.now() - timedelta(seconds=1))
            )
            self.assertEqual("", manager.last_error)
            self.assertEqual(0, backend.play_calls)

    def test_app_reports_music_that_could_not_start(self) -> None:
        # Uygulama False dönüşünü sessizce yutmaz: günlük + uyarı paneli.
        from types import SimpleNamespace

        from okul_zili import app as app_module
        from okul_zili.alerts import AlertLedger

        class _Refusing:
            last_error = "Ses dosyası çok uzun (75 dk 0 sn); en çok 60 dakika olabilir."

            def start(self, *args) -> bool:
                return False

        for reason, expected in ((_Refusing.last_error, 1), ("", 0)):
            refusing = _Refusing()
            refusing.last_error = reason
            alerts = AlertLedger()
            tray = mock.Mock()
            banner = mock.Mock()
            next_event = SimpleNamespace(scheduled_at=datetime.now() + timedelta(seconds=40))
            fake = SimpleNamespace(
                config=SimpleNamespace(
                    recess_music_enabled=True,
                    recess_music_track="muzik_bach_prelud",
                    recess_music_volume=20,
                    selected_device="varsayilan",
                    sounds={"muzik_bach_prelud": "sesler/muzik_bach_prelud.wav"},
                ),
                scheduler=SimpleNamespace(next_event=lambda now: next_event),
                data_dir=Path("."),
                recess_music=refusing,
                logger=mock.Mock(),
                alerts=alerts,
                tray=tray,
                _render_critical_banner=banner,
            )
            with mock.patch.object(app_module, "log_event") as log_event:
                app_module.OkulZiliApp._start_recess_music(fake)
            self.assertEqual(expected, log_event.call_count)
            self.assertEqual(expected, tray.notify.call_count)
            self.assertEqual(bool(expected), alerts.has_warning)
            if expected:
                self.assertEqual("teneffus_muzigi_baslatilamadi", log_event.call_args.args[1])
                self.assertIn("çok uzun", log_event.call_args.kwargs["neden"])
                self.assertIn("Teneffüs müziği başlatılamadı", tray.notify.call_args.args[0])
                banner.assert_called_once()

    def test_stop_between_cancel_check_and_prepare_is_not_lost(self) -> None:
        # U14: iptal denetimi ile prepare_playback arasına düşen stop(), eski
        # kodda bayrağın temizlenmesiyle kayboluyor ve parça baştan çalıyordu.
        with tempfile.TemporaryDirectory() as directory:
            manager, backend, source = self._manager(Path(directory))
            stopper = threading.Thread(target=manager.stop)

            def hook() -> None:
                backend.on_prepare = None
                stopper.start()
                # Yeni kodda stop() yönetici kilidinde bekler; eski kodda burada biterdi.
                stopper.join(timeout=0.3)

            backend.on_prepare = hook
            started = time.monotonic()
            self.assertTrue(manager.start(source, "varsayilan", 20, datetime.now() + timedelta(minutes=5)))
            self._wait_inactive(manager, backend)
            stopper.join(timeout=3)
            self.assertLess(time.monotonic() - started, 2.5)
            self.assertEqual(0, backend.completed, "durdurma kayboldu; müzik çalmaya devam etti")
            self.assertLessEqual(backend.play_calls, 1)
            self.assertFalse(manager.active)


class RecessCacheTests(unittest.TestCase):
    def test_replaced_track_with_older_date_gets_its_own_copy(self) -> None:
        # Yedekten dönen dosyanın tarihi eskidir; yalnız tarihe bakılsa önceki müzik çalardı.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "muzik.wav"
            write_wave(source)
            manager = RecessMusicManager(root / "onbellek")
            first = manager._cache_path(source, 20)
            self.assertEqual(first, manager._cache_path(source, 20))
            self.assertNotEqual(first, manager._cache_path(source, 30))
            os.utime(source, (1_000_000_000, 1_000_000_000))
            self.assertNotEqual(first, manager._cache_path(source, 20))

    def test_old_copies_of_the_same_track_are_removed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = RecessMusicManager(root)
            for name in ("muzik-yuzde-20-eski.wav", "muzik-yuzde-20-yeni.wav", "baska-yuzde-20-x.wav"):
                (root / name).write_bytes(b"x")
            manager._drop_old_copies(Path("muzik.wav"), root / "muzik-yuzde-20-yeni.wav")
            self.assertEqual({"muzik-yuzde-20-yeni.wav", "baska-yuzde-20-x.wav"}, {item.name for item in root.iterdir()})


if __name__ == "__main__":
    unittest.main()
