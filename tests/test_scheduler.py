from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
import tempfile
import threading
import unittest

import json
from unittest import mock

from okul_zili.audio import PlaybackManager
from okul_zili.calendar_engine import CalendarEngine
from okul_zili.defaults import default_config
from okul_zili.domain import DateRule, EventSpec, EventType, ExceptionKind
from okul_zili.scheduler import (
    BUSY_WINDOW_MAX_SECONDS,
    DEFER_MAX_COUNT,
    DEFER_MAX_TOTAL_MINUTES,
    STATE_IDENTITY_VERSION,
    BellScheduler,
    DeferralRefused,
    FakeClock,
    RunState,
)
from tests.helpers import MockAudioBackend, write_wave


class SchedulerTests(unittest.TestCase):
    def test_run_state_serializes_concurrent_updates_safely(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "calisma-durumu.json"
            state = RunState(path)
            workers = [threading.Thread(target=state.mark, args=(f"olay-{index}",)) for index in range(30)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=2)
            restored = RunState(path)
            self.assertEqual({f"olay-{index}" for index in range(30)}, set(restored.completed))

    def _scheduler(self, directory: str, current: datetime, grace: int = 90):
        root = Path(directory)
        config = replace(default_config(), grace_seconds=grace)
        for relative in config.sounds.values():
            write_wave(root / relative)
        backend = MockAudioBackend()
        clock = FakeClock(current)
        state = RunState()
        scheduler = BellScheduler(config, CalendarEngine(config), PlaybackManager(backend), root, state, clock)
        return scheduler, clock, backend, state

    def test_due_event_plays_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 18))
            first = scheduler.tick()
            second = scheduler.tick()
            self.assertEqual(1, len(first))
            self.assertEqual([], second)
            self.assertEqual(1, sum(call[0] == "file" for call in backend.calls))

    def test_low_priority_audio_is_stopped_before_due_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / relative)
            order: list[str] = []
            backend = MockAudioBackend()
            original_play = backend.play_file

            def play(path: Path, device: str) -> None:
                order.append("zil")
                original_play(path, device)

            backend.play_file = play  # type: ignore[method-assign]
            scheduler = BellScheduler(
                config,
                CalendarEngine(config),
                PlaybackManager(backend),
                root,
                RunState(),
                FakeClock(datetime(2026, 9, 7, 8, 18)),
                before_play=lambda: order.append("muzigi-durdur"),
            )
            scheduler.tick()
            self.assertEqual(["muzigi-durdur", "zil"], order)

    def test_busy_playback_defers_event_until_lock_is_free(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, backend, state = self._scheduler(directory, datetime(2026, 9, 7, 8, 18))
            playback = scheduler.playback
            # Manuel bir ses çalıyormuş gibi kilidi dışarıdan tut.
            self.assertTrue(playback._lock.acquire(blocking=False))
            try:
                first = scheduler.tick()
            finally:
                playback._lock.release()
            self.assertEqual(1, len(first))
            self.assertEqual("uyarı", first[0].level)
            self.assertIn("bekletildi", first[0].message)
            # Pilot günlüğü sözleşmesi: bekletilen olay çalma sonucu taşımaz.
            self.assertIsNone(first[0].result)
            # Olay tamamlanmış sayılmadı; kilit boşalınca zil gerçekten çalar.
            self.assertEqual(0, sum(call[0] == "file" for call in backend.calls))
            second = scheduler.tick()
            self.assertEqual(1, len(second))
            self.assertTrue(second[0].result is not None and second[0].result.success)
            self.assertEqual(1, sum(call[0] == "file" for call in backend.calls))
            # Aynı olay için ikinci kez "bekletildi" uyarısı üretilmez.
            self.assertEqual([], scheduler.tick())

    def test_missed_events_are_logged_not_burst_played(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 12, 0))
            notices = scheduler.tick()
            self.assertTrue(any("topluca çalınmadı" in item.message for item in notices))
            self.assertEqual(0, sum(call[0] == "file" for call in backend.calls))

    def test_event_inside_grace_window_plays(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 21), grace=90)
            scheduler.tick()
            self.assertEqual(1, sum(call[0] == "file" for call in backend.calls))

    def test_event_type_specific_grace_overrides_global_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = replace(
                default_config(),
                grace_seconds=30,
                grace_seconds_by_type={EventType.LESSON_START.value: 120},
            )
            for relative in config.sounds.values():
                write_wave(root / relative)
            backend = MockAudioBackend()
            scheduler = BellScheduler(
                config,
                CalendarEngine(config),
                PlaybackManager(backend),
                root,
                RunState(),
                FakeClock(datetime(2026, 9, 7, 8, 21)),
            )
            scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))

    def test_backward_clock_jump_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, _, _ = self._scheduler(directory, datetime(2026, 9, 7, 7, 0))
            scheduler.tick()
            clock.set(clock.now() - timedelta(minutes=10))
            notices = scheduler.tick()
            self.assertTrue(any("sıçrama" in item.message and item.level == "kritik" for item in notices))

    def test_small_clock_jump_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, _, _ = self._scheduler(directory, datetime(2026, 9, 7, 7, 0))
            scheduler.tick()
            clock.set(clock.now() + timedelta(seconds=10))
            notices = scheduler.tick()
            self.assertTrue(any("sıçrama" in item.message and item.level == "kritik" for item in notices))

    def test_wakeup_without_suspend_aware_monotonic_is_warning_not_critical(self) -> None:
        # O4: Linux'ta CLOCK_MONOTONIC askıyı saymaz; uyanma duvar saatinde
        # büyük pozitif kayma gibi görünür. Bu kritik sıçrama değil uyarıdır.
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, _, _ = self._scheduler(directory, datetime(2026, 9, 7, 7, 0))
            scheduler.tick()
            clock.set(clock.now() + timedelta(hours=2))
            notices = scheduler.tick()
            self.assertTrue(any("ileri alınması" in item.message and item.level == "uyarı" for item in notices))
            self.assertFalse(any("sıçrama" in item.message for item in notices))

    def test_sleep_is_distinguished_from_wall_clock_jump(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, _, _ = self._scheduler(
                directory, datetime(2026, 9, 7, 7, 0)
            )
            scheduler.tick()
            clock.advance(timedelta(minutes=10))
            notices = scheduler.tick()
            self.assertTrue(any("Uyku" in item.message for item in notices))
            self.assertFalse(any("sıçrama" in item.message for item in notices))

    def test_midnight_transition_uses_new_date_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, _, _ = self._scheduler(directory, datetime(2026, 9, 6, 23, 59, 59))
            before = scheduler.next_event()
            clock.advance(timedelta(seconds=2))
            after = scheduler.next_event()
            self.assertEqual(date(2026, 9, 7), before.scheduled_at.date())
            self.assertEqual(before.event_id, after.event_id)

    def test_same_time_events_play_in_sequence_and_validate_device_each_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = EventSpec(time(8, 20), EventType.CEREMONY, "Saygı duruşu", "bir", sequence=0)
            second = EventSpec(time(8, 20), EventType.ANNOUNCEMENT, "İstiklâl Marşı", "iki", sequence=1)
            config = replace(
                default_config(),
                sounds={"bir": "sesler/bir.wav", "iki": "sesler/iki.wav"},
                weekly_schedule={0: (first, second)},
            )
            write_wave(root / "sesler" / "bir.wav")
            write_wave(root / "sesler" / "iki.wav")
            backend = MockAudioBackend()
            scheduler = BellScheduler(
                config,
                CalendarEngine(config),
                PlaybackManager(backend),
                root,
                RunState(),
                FakeClock(datetime(2026, 9, 7, 8, 20)),
            )
            scheduler.tick()
            files = [value for kind, value in backend.calls if kind == "file"]
            checks = [value for kind, value in backend.calls if kind == "device"]
            self.assertEqual(["bir.wav", "iki.wav"], files)
            self.assertEqual(["varsayilan", "varsayilan"], checks)

    def test_announcement_uses_separate_configured_device(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event = EventSpec(time(8, 20), EventType.ANNOUNCEMENT, "Anons", "anons")
            config = replace(
                default_config(),
                announcement_device="anons-karti",
                weekly_schedule={0: (event,)},
            )
            write_wave(root / config.sounds["anons"])
            backend = MockAudioBackend(available_devices={"varsayilan", "anons-karti"})
            scheduler = BellScheduler(
                config,
                CalendarEngine(config),
                PlaybackManager(backend),
                root,
                RunState(),
                FakeClock(datetime(2026, 9, 7, 8, 20)),
            )
            scheduler.tick()
            self.assertIn(("device", "anons-karti"), backend.calls)

    def test_deferred_event_does_not_play_at_original_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(
                directory, datetime(2026, 9, 7, 8, 17)
            )
            deferred = scheduler.defer_next(5)
            self.assertEqual(datetime(2026, 9, 7, 8, 23), deferred.scheduled_at)
            clock.advance(timedelta(minutes=1))
            self.assertEqual([], scheduler.tick())
            clock.advance(timedelta(minutes=5))
            scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, value in backend.calls))

    def test_mute_marks_due_event_without_playing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(
                directory, datetime(2026, 9, 7, 8, 20)
            )
            scheduler.mute_until(datetime(2026, 9, 7, 23, 59, 59))
            notices = scheduler.tick()
            self.assertTrue(any("Sessize alma" in item.message for item in notices))
            self.assertEqual(0, sum(kind == "file" for kind, value in backend.calls))

    def test_defer_and_mute_state_survive_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            first = RunState(path)
            # Budama durumun saatine göredir; test duvar saatine bağlı kalmasın.
            first.now = lambda: datetime(2026, 9, 7, 8, 0)
            deferred_at = datetime(2026, 9, 7, 8, 25)
            muted_until = datetime(2026, 9, 7, 23, 59, 59)
            first.defer("olay", deferred_at)
            first.set_muted_until(muted_until)
            restored = RunState(path)
            self.assertEqual(deferred_at, restored.deferred["olay"])
            self.assertEqual(muted_until, restored.muted_until)

    # --- D1: kimlik kural adından bağımsız -------------------------------

    def _add_today_ceremony(self, scheduler: BellScheduler, day: date) -> None:
        rule = DateRule(
            "Bayrak töreni", ExceptionKind.CEREMONY, day, day,
            (EventSpec(time(10, 0), EventType.CEREMONY, "Bayrak töreni", "anons"),),
        )
        config = replace(scheduler.config, date_rules=[rule])
        scheduler.update_config(config, CalendarEngine(config))

    def test_adding_a_rule_mid_day_does_not_replay_bells_within_grace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 20))
            scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))
            self._add_today_ceremony(scheduler, date(2026, 9, 7))
            clock.advance(timedelta(seconds=30))
            notices = scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))

    def test_deferral_survives_mid_day_rule_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 17))
            deferred = scheduler.defer_next(5)
            self.assertEqual(datetime(2026, 9, 7, 8, 23), deferred.scheduled_at)
            self._add_today_ceremony(scheduler, date(2026, 9, 7))
            clock.advance(timedelta(minutes=2))  # 08:19: özgün saat geçti
            scheduler.tick()
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            clock.advance(timedelta(minutes=4))  # 08:23: ertelenen saat
            scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))

    # --- D3: durum dosyası dayanıklılığı -----------------------------------

    def test_state_save_failure_keeps_ticking_and_reports_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = default_config()
            for relative in config.sounds.values():
                write_wave(root / relative)
            backend = MockAudioBackend()
            state = RunState(root / "durum.json")
            state.needs_resync = False
            state.recovery_note = None
            scheduler = BellScheduler(
                config, CalendarEngine(config), PlaybackManager(backend), root, state,
                FakeClock(datetime(2026, 9, 7, 8, 20)),
            )
            with mock.patch("okul_zili.scheduler.os.replace", side_effect=OSError("disk dolu")):
                notices = scheduler.tick()
                # 08:18 öğrenci zili toleransı aştı (uyarı), 08:20 çaldı; ikisi
                # de işlendi, yazma hatası tek kritik uyarı olarak eklendi.
                self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))
                self.assertTrue(any("Kaçırılan" in item.message for item in notices))
                critical = [item for item in notices if item.level == "kritik"]
                self.assertEqual(1, len(critical))
                self.assertIn("yazılamadı", critical[0].message)
                self.assertEqual([], scheduler.tick())
            # Yazma yeniden mümkün olunca sonraki işaretleme diske ulaşır.
            state.mark("sonra")
            self.assertIsNone(state.save_error)
            self.assertIn("sonra", json.loads((root / "durum.json").read_text(encoding="utf-8"))["completed"])

    def test_completed_entries_expire_by_age_not_lexicographically(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            state = RunState(path)
            now = datetime.now()
            state.mark("aaa-eski", now - timedelta(days=10))
            state.mark("zzz-yeni", now)
            state.mark("mmm-dun", now - timedelta(days=1))
            restored = RunState(path)
            self.assertEqual({"zzz-yeni", "mmm-dun"}, set(restored.completed))
            self.assertEqual(STATE_IDENTITY_VERSION, json.loads(path.read_text(encoding="utf-8"))["identity_version"])

    def _resync_scheduler(self, directory: str, state: RunState):
        root = Path(directory)
        config = default_config()
        for relative in config.sounds.values():
            write_wave(root / relative)
        backend = MockAudioBackend()
        scheduler = BellScheduler(
            config, CalendarEngine(config), PlaybackManager(backend), root, state,
            FakeClock(datetime(2026, 9, 7, 12, 0)),
        )
        return scheduler, backend

    def test_legacy_state_file_resyncs_without_replaying_or_warning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            path.write_text(json.dumps({"completed": ["eski-kimlik"], "deferred": {}, "muted_until": None}), encoding="utf-8")
            state = RunState(path)
            self.assertTrue(state.needs_resync)
            scheduler, backend = self._resync_scheduler(directory, state)
            notices = scheduler.tick()
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))
            self.assertTrue(any("eşitlendi" in item.message for item in notices))
            self.assertEqual([], scheduler.tick())
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(STATE_IDENTITY_VERSION, raw["identity_version"])
            self.assertIn("eski-kimlik", raw["completed"])

    def test_unreadable_state_file_is_quarantined_and_resynced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            path.write_text("{bozuk", encoding="utf-8")
            state = RunState(path)
            self.assertTrue(state.needs_resync)
            self.assertIn("okunamadı", state.recovery_note or "")
            self.assertTrue(any("bozuk-" in item.name for item in path.parent.iterdir()))
            scheduler, backend = self._resync_scheduler(directory, state)
            notices = scheduler.tick()
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            self.assertTrue(any(item.level == "uyarı" and "okunamadı" in item.message for item in notices))
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))

    def test_fresh_state_file_resyncs_past_events_silently(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = RunState(Path(directory) / "durum.json")
            scheduler, backend = self._resync_scheduler(directory, state)
            notices = scheduler.tick()
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))
            self.assertFalse(any(item.level in ("uyarı", "kritik") for item in notices))
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))

    def test_identical_events_play_once_per_tick(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = EventSpec(time(9, 45), EventType.ANNOUNCEMENT, "Anons", "anons")
            config = replace(default_config(), weekly_schedule={}, extra_events={0: (spec, spec)})
            write_wave(root / config.sounds["anons"])
            backend = MockAudioBackend()
            scheduler = BellScheduler(
                config, CalendarEngine(config), PlaybackManager(backend), root, RunState(),
                FakeClock(datetime(2026, 9, 7, 9, 45)),
            )
            notices = scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))
            self.assertEqual(1, len([item for item in notices if item.result is not None]))

    # --- D4: meşgul penceresi ---------------------------------------------

    def test_bell_due_during_long_scheduled_playback_plays_afterwards(self) -> None:
        class LongPlaybackBackend(MockAudioBackend):
            def __init__(self, clock: FakeClock, seconds: int) -> None:
                super().__init__()
                self.clock = clock
                self.seconds = seconds

            def play_file(self, path: Path, device_id: str) -> None:
                super().play_file(path, device_id)
                # Uzun tören kaydı: çalma boyunca duvar saati ilerler.
                self.clock.advance(timedelta(seconds=self.seconds))
                self.seconds = 0

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ceremony = EventSpec(time(9, 5), EventType.CEREMONY, "10 Kasım", "on_kasim_butun")
            announcement = EventSpec(time(9, 6), EventType.ANNOUNCEMENT, "Anons", "anons")
            config = replace(default_config(), weekly_schedule={}, extra_events={0: (ceremony, announcement)})
            for relative in config.sounds.values():
                write_wave(root / relative)
            clock = FakeClock(datetime(2026, 9, 7, 9, 5))
            backend = LongPlaybackBackend(clock, 182)
            scheduler = BellScheduler(config, CalendarEngine(config), PlaybackManager(backend), root, RunState(), clock)
            scheduler.tick()
            self.assertEqual(datetime(2026, 9, 7, 9, 8, 2), clock.now())
            notices = scheduler.tick()
            self.assertEqual(2, sum(kind == "file" for kind, _ in backend.calls))
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))

    def test_bell_due_during_manual_playback_plays_after_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Anons", "anons")
            config = replace(default_config(), weekly_schedule={}, extra_events={0: (spec,)})
            write_wave(root / config.sounds["anons"])
            backend = MockAudioBackend()
            clock = FakeClock(datetime(2026, 9, 7, 8, 59))
            scheduler = BellScheduler(config, CalendarEngine(config), PlaybackManager(backend), root, RunState(), clock)
            scheduler.tick()
            playback = scheduler.playback
            self.assertTrue(playback._lock.acquire(blocking=False))
            try:
                clock.advance(timedelta(minutes=1))  # 09:00: elle yayın sürüyor
                first = scheduler.tick()
                self.assertTrue(any("bekletildi" in item.message for item in first))
                clock.advance(timedelta(minutes=3))  # 09:03: hâlâ sürüyor
                scheduler.tick()
            finally:
                playback._lock.release()
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))

    # --- 6.5: duraklatma --------------------------------------------------

    def test_paused_scheduler_marks_due_events_with_reason(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 20))
            notices = scheduler.tick(paused=True)
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            self.assertTrue(any("duraklatıldığı için" in item.message and item.level == "uyarı" for item in notices))
            self.assertTrue(all(item.result is None for item in notices))
            clock.advance(timedelta(seconds=10))
            # Sürdürünce eski ziller topluca çalmaz, sahte uyku uyarısı üretilmez.
            resumed = scheduler.tick()
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            self.assertFalse(any("Uyku" in item.message for item in resumed))


class _BlockingBackend(MockAudioBackend):
    """İstenince ``play_file`` içinde bekleyen sahte arka uç (gerçek ses çalmaz)."""

    def __init__(self) -> None:
        super().__init__()
        self.blocking = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def play_file(self, path: Path, device_id: str) -> None:
        super().play_file(path, device_id)
        if self.blocking:
            self.entered.set()
            self.release.wait(10)


class Faz9SchedulerTests(unittest.TestCase):
    """Faz 9: meşgul penceresi (U5, U6), erteleme sınırı ve hedef durum (U10), yazım kilidi (U14)."""

    def _custom(self, directory: str, current: datetime, specs, backend=None, state=None):
        root = Path(directory)
        config = replace(default_config(), weekly_schedule={}, extra_events={0: tuple(specs)})
        for relative in config.sounds.values():
            write_wave(root / relative)
        backend = backend or MockAudioBackend()
        clock = FakeClock(current)
        # Çalma yöneticisi zamanlayıcıyla aynı sahte tekdüze saati kullanır.
        playback = PlaybackManager(backend, monotonic=clock.monotonic)
        scheduler = BellScheduler(
            config, CalendarEngine(config), playback, root, state or RunState(), clock
        )
        return scheduler, clock, backend, root

    @staticmethod
    def _files(backend: MockAudioBackend) -> list[str]:
        return [value for kind, value in backend.calls if kind == "file"]

    # --- 9.5a: pencere kilidin alındığı andan başlar (U5) ------------------

    def test_broadcast_started_between_last_tick_and_due_time_does_not_miss_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            backend = _BlockingBackend()
            scheduler, clock, _, root = self._custom(
                directory, datetime(2026, 9, 7, 8, 59, 59), [spec], backend
            )
            self.assertEqual([], scheduler.tick())  # 08:59:59 — kilit boş görüldü
            clock.advance(timedelta(milliseconds=500))  # 08:59:59.5: elle yayın başlar
            backend.blocking = True
            manual = threading.Thread(
                target=scheduler.playback.play,
                args=(root / scheduler.config.sounds["on_kasim_butun"], "varsayilan"),
                kwargs={"label": "Elle yayın", "source": "elle"},
            )
            manual.start()
            try:
                self.assertTrue(backend.entered.wait(5))
                clock.advance(timedelta(seconds=1))  # 09:00:00.5 — zilin vadesi geldi
                self.assertAlmostEqual(1.0, scheduler.playback.busy_seconds())
                first = scheduler.tick()
                self.assertTrue(any("bekletildi" in item.message for item in first))
                collected = list(first)
                for _ in range(4):  # yayın dört dakika sürer
                    clock.advance(timedelta(minutes=1))
                    collected += scheduler.tick()
                self.assertFalse(any("Kaçırılan" in item.message for item in collected))
            finally:
                backend.blocking = False
                backend.release.set()
                manual.join(timeout=5)
            self.assertFalse(manual.is_alive())
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))
            self.assertEqual(["on_kasim_butun.wav", "anons.wav"], self._files(backend))
            self.assertTrue(notices[-1].result is not None and notices[-1].result.success)

    def test_playback_without_busy_seconds_falls_back_to_observed_time(self) -> None:
        # Kilit play() dışında tutulursa yönetici "ne zamandır meşgul" bilgisi
        # veremez; pencere eskisi gibi turun gördüğü andan başlar.
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 59), [spec])
            self.assertTrue(scheduler.playback._lock.acquire(blocking=False))
            try:
                self.assertIsNone(scheduler.playback.busy_seconds())
                scheduler.tick()
                self.assertEqual(datetime(2026, 9, 7, 8, 59), scheduler._busy_since)
            finally:
                scheduler.playback._lock.release()

    def test_broadcast_grabbing_lock_between_observation_and_play_does_not_miss_bell(self) -> None:
        # D3 yarışı: tur kilidi boş gördü, play() anında başka yayın araya girdi.
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            scheduler, clock, backend, _ = self._custom(
                directory, datetime(2026, 9, 7, 9, 0, 0, 500000), [spec]
            )
            playback = scheduler.playback
            original_play = playback.play

            def racing_play(*args, **kwargs):
                playback.play = original_play  # type: ignore[method-assign]
                self.assertTrue(playback._lock.acquire(blocking=False))  # araya giren yayın
                return original_play(*args, **kwargs)

            playback.play = racing_play  # type: ignore[method-assign]
            first = scheduler.tick()
            try:
                self.assertTrue(any("bekletildi" in item.message for item in first))
                self.assertEqual([], self._files(backend))
                clock.advance(timedelta(minutes=3))  # tolerans (90 sn) çoktan doldu
                self.assertFalse(any("Kaçırılan" in item.message for item in scheduler.tick()))
            finally:
                playback._lock.release()
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            self.assertFalse(any("Kaçırılan" in item.message for item in notices))
            self.assertEqual(["anons.wav"], self._files(backend))

    # --- 9.5b: pencerenin üst sınırı ve "topluca çalmaz" (U6) --------------

    def test_chain_of_broadcasts_releases_exactly_one_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Z1", "anons"),
                EventSpec(time(9, 10), EventType.ANNOUNCEMENT, "Z2", "anons"),
                EventSpec(time(9, 40), EventType.ANNOUNCEMENT, "Z3", "anons"),
                EventSpec(time(9, 45), EventType.ANNOUNCEMENT, "Z4", "anons"),
                EventSpec(time(9, 48), EventType.ANNOUNCEMENT, "Z5", "anons"),
            ]
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 59, 30), specs)
            playback = scheduler.playback
            collected = []
            self.assertTrue(playback._lock.acquire(blocking=False))
            try:
                step = 0
                while clock.now() < datetime(2026, 9, 7, 9, 50):
                    collected += scheduler.tick()
                    clock.advance(timedelta(seconds=30))
                    step += 1
                    if step % 14 == 0:
                        # Yedi dakikada bir yayın biter, hemen yenisi başlar.
                        playback._lock.release()
                        self.assertTrue(playback._lock.acquire(blocking=False))
                collected += scheduler.tick()
                # Yayın sürerken hiçbir zil çalmadı.
                self.assertEqual([], self._files(backend))
            finally:
                playback._lock.release()
            clock.advance(timedelta(seconds=1))  # 09:50:01 — zincir bitti
            collected += scheduler.tick()
            self.assertEqual(["anons.wav"], self._files(backend))
            played = [item for item in collected if item.result is not None]
            self.assertEqual(["Z5"], [item.event.label for item in played])
            skipped = {
                item.event.label: item
                for item in collected
                if "Yayın sürdüğü için çalınmadı" in item.message
            }
            self.assertEqual({"Z1", "Z2", "Z3", "Z4"}, set(skipped))
            for item in skipped.values():
                self.assertEqual("uyarı", item.level)
                self.assertIsNone(item.result)
            # Z1–Z3 üst sınırı aştı; Z4 sınır içindeydi ama topluca çalınmadı.
            self.assertIn("dk bekledi", skipped["Z1"].message)
            self.assertIn("topluca", skipped["Z4"].message)
            self.assertIn("Z5", skipped["Z4"].message)
            self.assertFalse(any("Kaçırılan" in item.message for item in collected))
            self.assertEqual([], scheduler.tick())

    def test_event_older_than_window_limit_is_recorded_not_played_late(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 59, 59), [spec])
            self.assertTrue(scheduler.playback._lock.acquire(blocking=False))
            try:
                scheduler.tick()
                clock.advance(timedelta(seconds=BUSY_WINDOW_MAX_SECONDS))  # 09:09:59 — sınırın içinde
                self.assertFalse(any("çalınmadı" in item.message for item in scheduler.tick()))
                clock.advance(timedelta(seconds=2))  # 09:10:01 — sınır aşıldı
                notices = scheduler.tick()
            finally:
                scheduler.playback._lock.release()
            self.assertEqual(1, len(notices))
            self.assertEqual("uyarı", notices[0].level)
            self.assertIn("Yayın sürdüğü için çalınmadı", notices[0].message)
            clock.advance(timedelta(seconds=1))
            self.assertEqual([], scheduler.tick())
            self.assertEqual([], self._files(backend))

    def test_pending_ceremony_is_preferred_over_later_plain_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.CEREMONY, "Saygı duruşu", "anons", sequence=0),
                EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "İstiklâl Marşı", "on_kasim_butun", sequence=1),
                EventSpec(time(9, 2), EventType.ANNOUNCEMENT, "Zil", "ogretmen"),
            ]
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 59, 30), specs)
            self.assertTrue(scheduler.playback._lock.acquire(blocking=False))
            try:
                scheduler.tick()
                clock.advance(timedelta(minutes=3, seconds=30))  # 09:03
                scheduler.tick()
            finally:
                scheduler.playback._lock.release()
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            # Tören dizisi (aynı saatteki iki olay) sırayla çalar, sonraki zil atlanır.
            self.assertEqual(["anons.wav", "on_kasim_butun.wav"], self._files(backend))
            skipped = [item for item in notices if "topluca" in item.message]
            self.assertEqual(["Zil"], [item.event.label for item in skipped])

    def test_without_ceremony_most_recent_pending_bell_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Eski", "anons"),
                EventSpec(time(9, 2), EventType.ANNOUNCEMENT, "Yeni", "ogretmen"),
            ]
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 59, 30), specs)
            self.assertTrue(scheduler.playback._lock.acquire(blocking=False))
            try:
                scheduler.tick()
                clock.advance(timedelta(minutes=3, seconds=30))
                scheduler.tick()
            finally:
                scheduler.playback._lock.release()
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            self.assertEqual([Path(scheduler.config.sounds["ogretmen"]).name], self._files(backend))
            self.assertEqual(["Eski"], [item.event.label for item in notices if "topluca" in item.message])

    def test_bells_due_during_schedulers_own_long_sound_all_play(self) -> None:
        # "Topluca çalmaz" yalnız DIŞ yayın pencerelerine uygulanır: zamanlayıcının
        # kendi çaldığı uzun tören kaydı sırasında vadesi gelen iki zil, kayıt
        # bitince eskisi gibi sırayla çalar.
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.CEREMONY, "İstiklâl Marşı", "istiklal_sozlu"),
                EventSpec(time(9, 1), EventType.ANNOUNCEMENT, "Öğrenci zili", "ogrenci"),
                EventSpec(time(9, 2), EventType.ANNOUNCEMENT, "Öğretmen zili", "ogretmen"),
            ]
            holder: dict[str, FakeClock] = {}

            class LongAnthemBackend(MockAudioBackend):
                def play_file(self, path: Path, device_id: str) -> None:
                    super().play_file(path, device_id)
                    if path.name.startswith("istiklal"):
                        holder["clock"].advance(timedelta(seconds=150))

            backend = LongAnthemBackend()
            scheduler, clock, _, _ = self._custom(
                directory, datetime(2026, 9, 7, 9, 0), specs, backend
            )
            holder["clock"] = clock
            collected = list(scheduler.tick())  # marş 09:00–09:02:30 çalar
            self.assertFalse(scheduler._busy_window_external)
            clock.advance(timedelta(seconds=1))
            collected += scheduler.tick()
            names = [Path(scheduler.config.sounds[key]).name for key in ("istiklal_sozlu", "ogrenci", "ogretmen")]
            self.assertEqual(names, self._files(backend))
            self.assertFalse(any("çalınmadı" in item.message for item in collected))
            self.assertFalse(any("Kaçırılan" in item.message for item in collected))

    def test_external_broadcast_after_own_sound_still_collapses_pending_bells(self) -> None:
        # Kendi çalmasına bitişik bir dış yayın araya girerse pencere dış yayın
        # penceresi sayılır ve bekleyenlerden yalnız sonuncusu çalar.
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Uzun", "on_kasim_butun"),
                EventSpec(time(9, 1), EventType.ANNOUNCEMENT, "Eski", "anons"),
                EventSpec(time(9, 2), EventType.ANNOUNCEMENT, "Yeni", "ogretmen"),
            ]
            holder: dict[str, FakeClock] = {}

            class LongBackend(MockAudioBackend):
                def play_file(self, path: Path, device_id: str) -> None:
                    super().play_file(path, device_id)
                    if path.name.startswith("on_kasim"):
                        holder["clock"].advance(timedelta(seconds=150))

            backend = LongBackend()
            scheduler, clock, _, _ = self._custom(
                directory, datetime(2026, 9, 7, 9, 0), specs, backend
            )
            holder["clock"] = clock
            scheduler.tick()  # 09:00–09:02:30 kendi çalması
            self.assertTrue(scheduler.playback._lock.acquire(blocking=False))  # elle yayın
            try:
                clock.advance(timedelta(seconds=1))
                scheduler.tick()
                clock.advance(timedelta(seconds=30))
                scheduler.tick()
            finally:
                scheduler.playback._lock.release()
            clock.advance(timedelta(seconds=1))
            notices = scheduler.tick()
            self.assertTrue(scheduler._busy_window_external)
            self.assertEqual(
                ["on_kasim_butun.wav", Path(scheduler.config.sounds["ogretmen"]).name],
                self._files(backend),
            )
            self.assertEqual(
                ["Eski"], [item.event.label for item in notices if "topluca" in item.message]
            )

    def test_events_outside_busy_window_still_play_in_order(self) -> None:
        # "Topluca çalmaz" kuralı yalnız meşgul penceresinde bekleyenlere uygulanır.
        with tempfile.TemporaryDirectory() as directory:
            specs = [
                EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Bir", "anons"),
                EventSpec(time(9, 1), EventType.ANNOUNCEMENT, "İki", "ogretmen"),
            ]
            scheduler, _, backend, _ = self._custom(directory, datetime(2026, 9, 7, 9, 1, 10), specs)
            scheduler.tick()
            self.assertEqual(2, len(self._files(backend)))

    # --- 9.6: erteleme sınırları (U10) -------------------------------------

    def _default(self, directory: str, current: datetime, state=None):
        root = Path(directory)
        config = default_config()
        for relative in config.sounds.values():
            write_wave(root / relative)
        backend = MockAudioBackend()
        clock = FakeClock(current)
        scheduler = BellScheduler(
            config, CalendarEngine(config), PlaybackManager(backend), root, state or RunState(), clock
        )
        return scheduler, clock, backend

    def test_deferral_count_is_limited_per_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            scheduler, clock, backend, _ = self._custom(directory, datetime(2026, 9, 7, 8, 50), [spec])
            allowance = scheduler.deferral_allowance()
            self.assertEqual(
                (DEFER_MAX_COUNT, DEFER_MAX_TOTAL_MINUTES),
                (allowance.remaining_count, allowance.remaining_minutes),
            )
            self.assertTrue(allowance.can_defer)
            target = scheduler.next_event().event_id
            for index in range(DEFER_MAX_COUNT):
                deferred = scheduler.defer_next(5)
                self.assertEqual(target, deferred.event_id)
                self.assertEqual(
                    datetime(2026, 9, 7, 9, 0) + timedelta(minutes=5 * (index + 1)),
                    deferred.scheduled_at,
                )
            spent = scheduler.deferral_allowance()
            self.assertEqual(
                (DEFER_MAX_COUNT, 15, 0, 0, False),
                (spent.used_count, spent.used_minutes, spent.remaining_count, spent.remaining_minutes, spent.can_defer),
            )
            with self.assertRaises(DeferralRefused) as caught:
                scheduler.defer_next(5)
            self.assertIn(f"en çok {DEFER_MAX_COUNT} kez", str(caught.exception))
            self.assertIsInstance(caught.exception, ValueError)
            # Ret durumu değiştirmedi; zil ertelenen saatte bir kez çalar.
            self.assertEqual(datetime(2026, 9, 7, 9, 15), scheduler.next_event().scheduled_at)
            clock.set(datetime(2026, 9, 7, 9, 15))
            scheduler.tick()
            self.assertEqual(["anons.wav"], self._files(backend))
            self.assertEqual(0, scheduler.state.defer_count(target))

    def test_each_upcoming_event_has_its_own_allowance(self) -> None:
        # Erteleme "sıradaki" olaya uygulanır: 08:18 ertelenince sıradaki olay
        # 08:20 olur; ardışık istekler tek bir zili gün sonuna itemez (U10).
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, _ = self._default(directory, datetime(2026, 9, 7, 8, 17))
            first = scheduler.defer_next(5)
            second = scheduler.defer_next(5)
            self.assertNotEqual(first.event_id, second.event_id)
            self.assertEqual(datetime(2026, 9, 7, 8, 23), first.scheduled_at)
            self.assertEqual(datetime(2026, 9, 7, 8, 25), second.scheduled_at)
            for _ in range(40):
                try:
                    scheduler.defer_next(5)
                except DeferralRefused:
                    break
            else:
                self.fail("Erteleme hiç reddedilmedi.")
            latest = max(scheduler.state.deferred.values())
            self.assertEqual(date(2026, 9, 7), latest.date())
            self.assertTrue(all(count <= DEFER_MAX_COUNT for count in scheduler.state.defer_counts.values()))

    def test_deferral_total_minutes_are_limited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            scheduler, _, _, _ = Faz9SchedulerTests._custom(self, directory, datetime(2026, 9, 7, 8, 50), [spec])
            scheduler.defer_next(20)
            with self.assertRaises(DeferralRefused) as caught:
                scheduler.defer_next(15)
            self.assertIn(f"toplamda en çok {DEFER_MAX_TOTAL_MINUTES} dakika", str(caught.exception))
            self.assertIn("kalan erteleme hakkı 10 dakika", str(caught.exception))
            self.assertEqual(10, scheduler.deferral_allowance().remaining_minutes)
            self.assertEqual(datetime(2026, 9, 7, 9, 30), scheduler.defer_next(10).scheduled_at)
            self.assertEqual(0, scheduler.deferral_allowance().remaining_minutes)
            with self.assertRaises(DeferralRefused):
                scheduler.defer_next(1)

    def test_event_cannot_be_deferred_past_its_own_day(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(23, 50), EventType.ANNOUNCEMENT, "Gece anonsu", "anons")
            scheduler, _, _, _ = self._custom(directory, datetime(2026, 9, 7, 23, 40), [spec])
            self.assertEqual(9, scheduler.deferral_allowance().remaining_minutes)
            with self.assertRaises(DeferralRefused) as caught:
                scheduler.defer_next(20)
            self.assertIn("kendi gününün dışına ertelenemez", str(caught.exception))
            self.assertEqual(datetime(2026, 9, 7, 23, 50), scheduler.next_event().scheduled_at)
            self.assertEqual(datetime(2026, 9, 7, 23, 55), scheduler.defer_next(5).scheduled_at)

    def test_concurrent_deferrals_respect_the_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = EventSpec(time(9, 0), EventType.ANNOUNCEMENT, "Zil", "anons")
            state = RunState(Path(directory) / "durum.json")
            scheduler, _, _, _ = self._custom(directory, datetime(2026, 9, 7, 8, 50), [spec], state=state)
            barrier = threading.Barrier(8)
            outcomes: list[str] = []
            guard = threading.Lock()

            def worker() -> None:
                barrier.wait(timeout=5)
                try:
                    scheduler.defer_next(5)
                    outcome = "ertelendi"
                except DeferralRefused:
                    outcome = "reddedildi"
                with guard:
                    outcomes.append(outcome)

            workers = [threading.Thread(target=worker) for _ in range(8)]
            for item in workers:
                item.start()
            for item in workers:
                item.join(timeout=10)
            self.assertEqual(DEFER_MAX_COUNT, outcomes.count("ertelendi"))
            self.assertEqual(8 - DEFER_MAX_COUNT, outcomes.count("reddedildi"))
            self.assertEqual(datetime(2026, 9, 7, 9, 15), scheduler.next_event().scheduled_at)
            restored = RunState(Path(directory) / "durum.json")
            self.assertEqual([DEFER_MAX_COUNT], list(restored.defer_counts.values()))

    def test_deferral_count_survives_restart_and_clears_when_event_completes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            first = RunState(path)
            first.now = lambda: datetime(2026, 9, 7, 8, 0)
            first.defer("olay", datetime(2026, 9, 7, 8, 25))
            first.defer("olay", datetime(2026, 9, 7, 8, 30))
            restored = RunState(path)
            restored.now = first.now
            self.assertEqual(2, restored.defer_count("olay"))
            restored.mark("olay", datetime(2026, 9, 7, 8, 30))
            self.assertEqual(0, restored.defer_count("olay"))
            self.assertNotIn("olay", json.loads(path.read_text(encoding="utf-8"))["defer_counts"])
            # Sayaçsız eski dosya: ertelenmiş olay bir kez ertelenmiş sayılır.
            path.write_text(
                json.dumps({
                    "identity_version": STATE_IDENTITY_VERSION,
                    "completed": {},
                    "deferred": {"eski": "2026-09-07T08:25:00"},
                    "muted_until": None,
                }),
                encoding="utf-8",
            )
            self.assertEqual(1, RunState(path).defer_count("eski"))

    # --- 9.6: hedef durumlu sessize alma / duraklatma ----------------------

    def test_set_muted_today_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, _, backend = self._default(directory, datetime(2026, 9, 7, 8, 20))
            self.assertFalse(scheduler.is_muted())
            self.assertTrue(scheduler.set_muted_today(True))
            self.assertFalse(scheduler.set_muted_today(True))
            self.assertTrue(scheduler.is_muted())
            self.assertEqual(datetime.combine(date(2026, 9, 7), time.max), scheduler.state.muted_until)
            notices = scheduler.tick()
            self.assertTrue(any("Sessize alma" in item.message for item in notices))
            self.assertTrue(scheduler.set_muted_today(False))
            self.assertFalse(scheduler.set_muted_today(False))
            self.assertFalse(scheduler.is_muted())
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))

    def test_concurrent_identical_mute_requests_do_not_cancel_each_other(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = RunState(Path(directory) / "durum.json")
            scheduler, _, _ = self._default(directory, datetime(2026, 9, 7, 8, 0), state)
            for target in (True, False, True):
                barrier = threading.Barrier(16)
                changed: list[bool] = []

                def worker() -> None:
                    barrier.wait(timeout=5)
                    changed.append(scheduler.set_muted_today(target))

                workers = [threading.Thread(target=worker) for _ in range(16)]
                for item in workers:
                    item.start()
                for item in workers:
                    item.join(timeout=10)
                self.assertEqual(target, scheduler.is_muted())
                self.assertEqual(1, changed.count(True))
            self.assertIsNotNone(RunState(Path(directory) / "durum.json").muted_until)

    def test_set_paused_is_idempotent_and_drives_tick(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend = self._default(directory, datetime(2026, 9, 7, 8, 20))
            self.assertFalse(scheduler.paused)
            self.assertTrue(scheduler.set_paused(True))
            self.assertFalse(scheduler.set_paused(True))
            self.assertTrue(scheduler.paused)
            notices = scheduler.tick()  # paused verilmedi: kendi durumu geçerli
            self.assertTrue(any("duraklatıldığı için" in item.message for item in notices))
            self.assertEqual(0, sum(kind == "file" for kind, _ in backend.calls))
            self.assertTrue(scheduler.set_paused(False))
            self.assertFalse(scheduler.set_paused(False))
            clock.set(datetime(2026, 9, 8, 8, 18))
            scheduler.tick()
            self.assertEqual(1, sum(kind == "file" for kind, _ in backend.calls))

    # --- U14: durum dosyası yazımı durum kilidini tutmaz --------------------

    def test_slow_state_write_does_not_block_readers_and_keeps_latest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "durum.json"
            state = RunState(path)
            entered = threading.Event()
            release = threading.Event()
            real_fsync = __import__("os").fsync

            def slow_fsync(descriptor: int) -> None:
                entered.set()
                release.wait(10)
                real_fsync(descriptor)

            with mock.patch("okul_zili.scheduler.os.fsync", side_effect=slow_fsync):
                writer = threading.Thread(target=state.mark, args=("ilk",))
                writer.start()
                try:
                    self.assertTrue(entered.wait(5))
                    # Disk beklerken okuma ve yeni kayıt kilide takılmaz.
                    seen: list[bool] = []
                    reader = threading.Thread(target=lambda: seen.append(state.contains("ilk")))
                    reader.start()
                    reader.join(timeout=2)
                    self.assertFalse(reader.is_alive())
                    self.assertEqual([True], seen)
                    second = threading.Thread(target=state.mark, args=("ikinci",))
                    second.start()
                finally:
                    release.set()
                writer.join(timeout=5)
                second.join(timeout=5)
            self.assertFalse(writer.is_alive() or second.is_alive())
            self.assertEqual({"ilk", "ikinci"}, set(RunState(path).completed))
            self.assertIsNone(state.save_error)


class ClockMovedBackTests(unittest.TestCase):
    """Saat ileri alınmışken tamamlanan ziller, saat düzelince o gün yine çalmalıdır."""

    _scheduler = SchedulerTests._scheduler

    def _played(self, backend: MockAudioBackend) -> int:
        return sum(call[0] == "file" for call in backend.calls)

    def test_bells_completed_on_a_wrong_future_clock_ring_again(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 18))
            scheduler.tick()
            self.assertEqual(1, self._played(backend))
            clock.current += timedelta(hours=3)
            scheduler.tick()
            clock.current -= timedelta(hours=3)
            notices = scheduler.tick()
            self.assertTrue(any("Saat geri alındığı için" in item.message for item in notices))
            clock.current = datetime(2026, 9, 7, 9, 0)
            scheduler.tick()
            self.assertEqual(2, self._played(backend))

    def test_small_time_server_correction_does_not_repeat_the_bell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scheduler, clock, backend, _ = self._scheduler(directory, datetime(2026, 9, 7, 8, 18))
            scheduler.tick()
            clock.current -= timedelta(seconds=5)
            scheduler.tick()
            clock.current += timedelta(seconds=6)
            scheduler.tick()
            self.assertEqual(1, self._played(backend))

    def test_repaired_state_is_written_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "calisma-durumu.json"
            state = RunState(path)
            state.now = lambda: datetime(2026, 9, 7, 8, 5)
            state.mark("gelecek", datetime(2026, 9, 7, 15, 0))
            state.mark("gecmis", datetime(2026, 9, 7, 8, 0))
            self.assertEqual(1, state.forget_future(datetime(2026, 9, 7, 8, 5), 300))
            self.assertEqual({"gecmis"}, set(json.loads(path.read_text(encoding="utf-8"))["completed"]))


if __name__ == "__main__":
    unittest.main()
