from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta
import json
import logging
from pathlib import Path
import tempfile
import threading
import unittest

from okul_zili import __version__
from okul_zili.audio import PlaybackManager
from okul_zili.auth import ROLES
from okul_zili.calendar_engine import CalendarEngine
from okul_zili.defaults import DEFAULT_SOUNDS, default_config
from okul_zili.domain import DateRule, EventSpec, EventType, ExceptionKind
from okul_zili.scheduler import BellScheduler, FakeClock, RunState, SchedulerNotice
from okul_zili import services
from okul_zili.services import (
    CONFIRM_SOUNDS,
    GATE_MESSAGES,
    DRILL_SOUNDS,
    LOCAL_ORIGIN,
    SAFE_SOUNDS,
    SOUND_POLICY,
    Actor,
    BellService,
    ServiceResult,
    SoundClass,
    classify_sound,
    safe_sound_ids,
)
from okul_zili.sound_catalog import SOUND_BY_ID
from tests.helpers import MockAudioBackend, write_wave


WAIT = 5.0
MONDAY_MORNING = datetime(2026, 9, 7, 8, 0)


class GateBackend(MockAudioBackend):
    """İstenince ``play_file`` içinde bekleyen sahte arka uç; gerçek ses çalmaz."""

    def __init__(self) -> None:
        super().__init__()
        self.gated = False
        self.started = threading.Event()
        self.release = threading.Event()

    def hold(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.gated = True

    def play_file(self, path: Path, device_id: str) -> None:
        self.calls.append(("file", path.name))
        if self.gated:
            self.started.set()
            self.release.wait(timeout=WAIT)

    def stop_playback(self) -> None:
        super().stop_playback()
        self.release.set()

    def played(self) -> list[str]:
        return [name for kind, name in list(self.calls) if kind == "file"]


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def local(role: str = "yonetici") -> Actor:
    return Actor(role=role, label="Yerel", origin=LOCAL_ORIGIN)


def remote(role: str = "nobetci") -> Actor:
    return Actor(role=role, label="panel", origin="127.0.0.1")


class ServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = default_config()
        for relative in self.config.sounds.values():
            write_wave(self.root / relative)
        self.backend = GateBackend()
        # Bekleyen sahte çalma her koşulda serbest bırakılır.
        self.addCleanup(lambda: self.backend.release.set())
        self.playback = PlaybackManager(self.backend, cache_dir=self.root / "onbellek")
        self.clock = FakeClock(MONDAY_MORNING)
        self.scheduler = BellScheduler(
            self.config,
            CalendarEngine(self.config),
            self.playback,
            self.root,
            RunState(),
            self.clock,
        )
        self.notices: list[SchedulerNotice] = []
        self.music_playing = False
        self.music_stops = 0
        self.wakes = 0
        self.handler = _ListHandler()
        self.logger = logging.Logger(f"okul-zili-test-{id(self)}")
        self.logger.addHandler(self.handler)
        self.service = BellService(
            self.scheduler,
            self.playback,
            lambda: self.config,
            self.root,
            self.logger,
            self._stop_music,
            self.notices.append,
            wake=self._wake,
        )
        self.addCleanup(self._drain)

    def _drain(self) -> None:
        self.backend.release.set()
        self.service.wait_idle(WAIT)

    def _stop_music(self) -> bool:
        self.music_stops += 1
        was_playing, self.music_playing = self.music_playing, False
        return was_playing

    def _wake(self) -> None:
        self.wakes += 1

    def records(self, event: str | None = None) -> list[dict[str, object]]:
        parsed = [json.loads(line) for line in list(self.handler.lines)]
        return [item for item in parsed if event is None or item["olay"] == event]

    def ring_and_wait(self, actor: Actor, sound_id: str, **kwargs: bool) -> ServiceResult:
        result = self.service.ring(actor, sound_id, **kwargs)
        self.assertTrue(self.service.wait_idle(WAIT))
        return result

    def start_held(self, actor: Actor, sound_id: str, **kwargs: bool) -> ServiceResult:
        self.backend.hold()
        result = self.service.ring(actor, sound_id, **kwargs)
        self.assertEqual("tamam", result.code, result.message)
        self.assertTrue(self.backend.started.wait(WAIT))
        return result


class SoundPolicyTableTests(unittest.TestCase):
    def test_every_catalog_sound_is_classified_exactly_once(self) -> None:
        self.assertEqual(set(SOUND_BY_ID), set(SOUND_POLICY))
        self.assertEqual(
            len(SOUND_BY_ID), len(SAFE_SOUNDS) + len(CONFIRM_SOUNDS) + len(DRILL_SOUNDS)
        )
        self.assertLessEqual(set(DEFAULT_SOUNDS), set(SOUND_POLICY))

    def test_alarm_and_ceremony_sounds_are_never_safe(self) -> None:
        for sound_id, definition in SOUND_BY_ID.items():
            with self.subTest(sound=sound_id):
                if definition.category in ("Tatbikat", "Sivil savunma"):
                    self.assertIs(SoundClass.DRILL, classify_sound(sound_id))
                if definition.category == "Tören":
                    self.assertIs(SoundClass.CONFIRM, classify_sound(sound_id))
        self.assertEqual(
            ("ogrenci", "ogretmen", "teneffus", "blok_gecis", "anons"), safe_sound_ids()
        )

    def test_unknown_values_have_no_class(self) -> None:
        for value in ("yok", "", "../ogretmen", None, 7, ("ogretmen",)):
            with self.subTest(value=value):
                self.assertIsNone(classify_sound(value))


class PermissionMatrixTests(ServiceTestCase):
    def _actions(self):
        return {
            "ring": lambda actor: self.service.ring(actor, "ogretmen"),
            "ring_sequence": lambda actor: self.service.ring_sequence(
                actor, ("ogretmen",), "Deneme akışı"
            ),
            "stop_audio": lambda actor: self.service.stop_audio(actor, confirmed=True),
            "set_muted_today": lambda actor: self.service.set_muted_today(actor, True),
            "set_paused": lambda actor: self.service.set_paused(actor, True),
            "defer_next": lambda actor: self.service.defer_next(actor, 5),
        }

    def test_roles_without_daily_permission_are_refused_without_side_effects(self) -> None:
        before = self.scheduler.next_event()
        for role in ("goruntuleme", "", "bilinmeyen", "YONETICI"):
            for origin in (LOCAL_ORIGIN, "127.0.0.1"):
                for name, action in self._actions().items():
                    with self.subTest(role=role, origin=origin, action=name):
                        result = action(Actor(role, "deneme", origin))
                        self.assertFalse(result.ok)
                        self.assertEqual("yetki_yok", result.code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual([], self.backend.played())
        self.assertEqual(0, self.music_stops)
        self.assertFalse(self.scheduler.is_muted())
        self.assertFalse(self.scheduler.paused)
        self.assertEqual(before, self.scheduler.next_event())
        self.assertEqual([], self.notices)
        refusals = self.records("eylem")
        self.assertEqual(4 * 2 * 6, len(refusals))
        self.assertEqual({"yetki_yok"}, {item["sonuc"] for item in refusals})

    def test_roles_with_daily_permission_pass_authorisation(self) -> None:
        self.assertEqual({"yonetici", "nobetci", "goruntuleme"}, set(ROLES))
        for role in ("yonetici", "nobetci"):
            for name, action in self._actions().items():
                with self.subTest(role=role, action=name):
                    result = action(local(role))
                    self.assertTrue(self.service.wait_idle(WAIT))
                    self.assertNotEqual("yetki_yok", result.code)

    def test_non_actor_caller_is_refused(self) -> None:
        for bogus in (None, "yonetici", {"role": "yonetici"}):
            with self.subTest(actor=bogus):
                result = self.service.ring(bogus, "ogretmen")  # type: ignore[arg-type]
                self.assertEqual("yetki_yok", result.code)
        self.assertEqual([], self.backend.played())


class SoundPolicyTests(ServiceTestCase):
    def test_safe_sound_rings_from_any_origin_without_confirmation(self) -> None:
        for actor in (local("nobetci"), remote("nobetci")):
            with self.subTest(origin=actor.origin):
                result = self.ring_and_wait(actor, "ogretmen")
                self.assertTrue(result.ok)
                self.assertEqual("tamam", result.code)
        self.assertEqual(["ogretmen.wav", "ogretmen.wav"], self.backend.played())
        self.assertEqual(["bilgi", "bilgi"], [notice.level for notice in self.notices])
        self.assertTrue(all(notice.result is not None for notice in self.notices))

    def test_unknown_sound_is_refused_and_nothing_is_played(self) -> None:
        for value in ("yok", "", "../ogretmen", None, 7):
            for actor in (local(), remote()):
                with self.subTest(value=value, origin=actor.origin):
                    result = self.service.ring(actor, value)  # type: ignore[arg-type]
                    self.assertFalse(result.ok)
                    self.assertEqual("bilinmeyen_ses", result.code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual([], [call for call in self.backend.calls if call[0] in ("file", "beep")])

    def test_catalog_sound_without_configured_file_is_refused(self) -> None:
        sounds = dict(self.config.sounds)
        del sounds["blok_gecis"]
        self.config = replace(self.config, sounds=sounds)
        result = self.service.ring(local(), "blok_gecis")
        self.assertEqual("bilinmeyen_ses", result.code)
        self.assertEqual([], self.backend.calls)

    def test_ceremony_and_drill_sounds_are_refused_from_non_local_origin(self) -> None:
        for sound_id in sorted(CONFIRM_SOUNDS | DRILL_SOUNDS):
            for role in ("nobetci", "yonetici"):
                for confirmed in (False, True):
                    with self.subTest(sound=sound_id, role=role, confirmed=confirmed):
                        result = self.service.ring(remote(role), sound_id, confirmed=confirmed)
                        self.assertFalse(result.ok)
                        self.assertEqual("reddedildi", result.code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual([], self.backend.calls)
        self.assertEqual(0, self.music_stops)

    def test_ceremony_and_drill_sounds_need_confirmation_locally(self) -> None:
        for sound_id in sorted(CONFIRM_SOUNDS | DRILL_SOUNDS):
            with self.subTest(sound=sound_id):
                refused = self.service.ring(local("nobetci"), sound_id)
                self.assertEqual("onay_gerekli", refused.code)
                # Yalnız gerçek True onaydır; doğru sayılabilen başka değer değil.
                loose = self.service.ring(local("nobetci"), sound_id, confirmed="evet")  # type: ignore[arg-type]
                self.assertEqual("onay_gerekli", loose.code)
                self.assertEqual([], self.backend.played())
                allowed = self.ring_and_wait(local("nobetci"), sound_id, confirmed=True)
                self.assertEqual("tamam", allowed.code)
                self.assertEqual([Path(self.config.sounds[sound_id]).name], self.backend.played())
                self.backend.calls.clear()

    def test_sequence_is_local_only_and_checked_as_a_whole(self) -> None:
        label = "10 Kasım tören provası"
        self.assertEqual(
            "reddedildi",
            self.service.ring_sequence(remote("yonetici"), ("ogretmen",), label, confirmed=True).code,
        )
        self.assertEqual(
            "onay_gerekli", self.service.ring_sequence(local(), ("on_kasim_butun",), label).code
        )
        self.assertEqual(
            "bilinmeyen_ses",
            self.service.ring_sequence(local(), ("ogretmen", "yok"), label, confirmed=True).code,
        )
        self.assertEqual("gecersiz", self.service.ring_sequence(local(), (), label).code)
        self.assertEqual([], self.backend.played())
        started = self.service.ring_sequence(
            local(), ("on_kasim_butun", "ogretmen"), label, confirmed=True
        )
        self.assertEqual("tamam", started.code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual(["on_kasim_butun.wav", "ogretmen.wav"], self.backend.played())
        results = [notice for notice in self.notices if notice.result is not None]
        self.assertEqual(2, len(results))
        self.assertTrue(all(notice.message.startswith(label + ": ") for notice in results))

    def test_announcement_sound_uses_announcement_device(self) -> None:
        self.config = replace(self.config, announcement_device="anons-karti")
        self.ring_and_wait(local(), "anons")
        self.ring_and_wait(local(), "ogretmen")
        devices = [device for kind, device in self.backend.calls if kind == "device"]
        self.assertEqual(["anons-karti", self.config.selected_device], devices)

    def test_recess_music_is_stopped_before_manual_bell(self) -> None:
        self.music_playing = True
        self.ring_and_wait(local(), "teneffus")
        self.assertEqual(1, self.music_stops)
        self.assertFalse(self.music_playing)


class BusyTests(ServiceTestCase):
    def test_second_ring_is_refused_synchronously_while_first_plays(self) -> None:
        self.start_held(local(), "ogretmen")
        self.assertTrue(self.playback.busy)
        second = self.service.ring(local(), "teneffus")
        self.assertFalse(second.ok)
        self.assertEqual("mesgul", second.code)
        self.assertIn("çift çalma", second.message)
        # Yerel kullanıcı uyarıyı panelinde görür; uzak istek yerel paneli doldurmaz.
        self.assertEqual(["uyarı"], [notice.level for notice in self.notices])
        third = self.service.ring(remote(), "teneffus")
        self.assertEqual("mesgul", third.code)
        self.assertEqual(1, len(self.notices))
        self.backend.release.set()
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual(["ogretmen.wav"], self.backend.played())
        self.assertEqual("bilgi", self.notices[-1].level)
        self.assertFalse(self.playback.busy)
        self.assertEqual("tamam", self.ring_and_wait(local(), "teneffus").code)

    def test_pending_worker_slot_refuses_a_second_request(self) -> None:
        # Çalma kilidi henüz alınmamış olsa da bekleyen işçi varken ikinci
        # istek yeni iş parçacığı açmaz.
        self.assertTrue(self.service._ring_slot.acquire(blocking=False))
        try:
            result = self.service.ring(remote(), "ogretmen")
        finally:
            self.service._ring_slot.release()
        self.assertEqual("mesgul", result.code)
        self.assertEqual([], self.backend.played())

    def test_busy_playback_started_elsewhere_is_reported(self) -> None:
        self.backend.hold()
        outcome: list[object] = []
        path = self.root / self.config.sounds["teneffus"]
        worker = threading.Thread(
            target=lambda: outcome.append(
                self.playback.play(path, "varsayilan", label="Ders bitişi", source="zamanli")
            )
        )
        worker.start()
        self.addCleanup(worker.join, WAIT)
        self.assertTrue(self.backend.started.wait(WAIT))
        # Kimliği bilinmeyen yayın ihtiyaten korunur: panel "korunan yayın" gerekçesini,
        # zil bilgisayarı olağan "meşgul" yanıtını alır (K10).
        self.assertEqual("kapi_korunan_yayin", self.service.ring(remote(), "ogretmen").code)
        self.assertEqual("mesgul", self.service.ring(local(), "ogretmen").code)
        self.assertEqual(0, self.music_stops)
        self.backend.release.set()
        worker.join(WAIT)
        self.assertEqual(1, len(outcome))


class StopAudioTests(ServiceTestCase):
    def test_nothing_playing_is_reported_without_error(self) -> None:
        result = self.service.stop_audio(remote())
        self.assertTrue(result.ok)
        self.assertEqual("calan_yok", result.code)
        self.assertNotIn(("stop", ""), self.backend.calls)

    def test_ordinary_bell_is_stopped_without_confirmation(self) -> None:
        self.start_held(local(), "ogretmen")
        result = self.service.stop_audio(remote("nobetci"))
        self.assertEqual("tamam", result.code)
        self.assertEqual("Öğretmen zili", result.detail["stopped_label"])  # type: ignore[index]
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertFalse(self.playback.busy)
        stopped = self.records("ses_durduruldu")
        self.assertEqual(1, len(stopped))
        self.assertEqual("panel", stopped[0]["kaynak"])

    def test_recess_music_alone_counts_as_stopped(self) -> None:
        self.music_playing = True
        result = self.service.stop_audio(local("nobetci"))
        self.assertEqual("tamam", result.code)
        self.assertTrue(result.detail["stopped_music"])  # type: ignore[index]

    def test_manual_ceremony_needs_confirmation_and_admin_when_remote(self) -> None:
        self.start_held(local(), "istiklal_sozlu", confirmed=True)
        self.assertEqual("onay_gerekli", self.service.stop_audio(local()).code)
        self.assertEqual("onay_gerekli", self.service.stop_audio(remote("nobetci")).code)
        self.assertEqual("onay_gerekli", self.service.stop_audio(remote("yonetici")).code)
        self.assertEqual(
            "reddedildi", self.service.stop_audio(remote("nobetci"), confirmed=True).code
        )
        self.assertTrue(self.playback.busy)
        self.assertNotIn(("stop", ""), self.backend.calls)
        self.assertTrue(self.service.status().playing_protected)
        self.assertEqual("tamam", self.service.stop_audio(remote("yonetici"), confirmed=True).code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertFalse(self.playback.busy)

    def test_local_confirmed_stop_cuts_a_drill_alarm(self) -> None:
        self.start_held(local(), "tatbikat_yangin", confirmed=True)
        self.assertEqual("tamam", self.service.stop_audio(local("nobetci"), confirmed=True).code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertFalse(self.playback.busy)

    def _tick_in_thread(self) -> threading.Thread:
        worker = threading.Thread(target=self.scheduler.tick, name="test-tur")
        worker.start()
        self.addCleanup(worker.join, WAIT)
        return worker

    def test_scheduled_ceremony_is_guarded(self) -> None:
        day = MONDAY_MORNING.date()
        rule = DateRule(
            "Bayrak töreni",
            ExceptionKind.CEREMONY,
            day,
            day,
            (EventSpec(time(10, 3), EventType.CEREMONY, "Bayrak töreni", "istiklal_sozlu"),),
        )
        self.config = replace(self.config, date_rules=[rule])
        self.scheduler.update_config(self.config, CalendarEngine(self.config))
        self.clock.set(datetime.combine(day, time(10, 2, 30)))
        self.scheduler.tick()  # ilk tur: geçmiş olaylar eşitlenir, bir şey çalmaz
        self.assertEqual([], self.backend.played())
        self.clock.set(datetime.combine(day, time(10, 3)))
        self.backend.hold()
        worker = self._tick_in_thread()
        self.assertTrue(self.backend.started.wait(WAIT))
        snapshot = self.service.status()
        self.assertEqual("Bayrak töreni", snapshot.playing_label)
        self.assertEqual("zamanli", snapshot.playing_source)
        self.assertTrue(snapshot.playing_protected)
        self.assertEqual("onay_gerekli", self.service.stop_audio(remote("nobetci")).code)
        self.assertEqual(
            "reddedildi", self.service.stop_audio(remote("nobetci"), confirmed=True).code
        )
        self.assertEqual("onay_gerekli", self.service.stop_audio(local("nobetci")).code)
        self.assertTrue(self.playback.busy)
        self.assertEqual("tamam", self.service.stop_audio(local("nobetci"), confirmed=True).code)
        worker.join(WAIT)
        self.assertFalse(worker.is_alive())

    def test_scheduled_ordinary_bell_is_not_guarded(self) -> None:
        self.scheduler.tick()  # eşitleme turu
        upcoming = self.scheduler.next_event()
        assert upcoming is not None
        self.clock.set(upcoming.scheduled_at)
        self.backend.hold()
        worker = self._tick_in_thread()
        self.assertTrue(self.backend.started.wait(WAIT))
        self.assertFalse(self.service.status().playing_protected)
        self.assertEqual("tamam", self.service.stop_audio(remote("nobetci")).code)
        worker.join(WAIT)
        self.assertFalse(worker.is_alive())

    def test_unidentified_playback_is_guarded(self) -> None:
        self.backend.hold()
        path = self.root / self.config.sounds["ogretmen"]
        worker = threading.Thread(
            target=lambda: self.playback.play(path, "varsayilan", label="Bilinmeyen", source="elle")
        )
        worker.start()
        self.addCleanup(worker.join, WAIT)
        self.assertTrue(self.backend.started.wait(WAIT))
        self.assertEqual("onay_gerekli", self.service.stop_audio(remote("nobetci")).code)
        self.assertEqual("tamam", self.service.stop_audio(local(), confirmed=True).code)
        worker.join(WAIT)


class StateActionTests(ServiceTestCase):
    def test_mute_is_idempotent_and_target_state_based(self) -> None:
        first = self.service.set_muted_today(remote(), True)
        second = self.service.set_muted_today(local(), True)
        self.assertEqual(("tamam", True), (first.code, first.detail["changed"]))  # type: ignore[index]
        self.assertEqual(("tamam", False), (second.code, second.detail["changed"]))  # type: ignore[index]
        self.assertTrue(second.ok)
        self.assertTrue(self.scheduler.is_muted())
        self.assertTrue(self.service.status().muted_today)
        third = self.service.set_muted_today(remote(), False)
        fourth = self.service.set_muted_today(remote(), False)
        self.assertTrue(third.detail["changed"])  # type: ignore[index]
        self.assertFalse(fourth.detail["changed"])  # type: ignore[index]
        self.assertFalse(self.scheduler.is_muted())
        self.assertEqual(
            [True, False], [item["etkin"] for item in self.records("gunluk_sessize_alma")]
        )
        self.assertEqual(2, self.wakes)

    def test_mute_rejects_non_boolean_target(self) -> None:
        for value in (None, 1, "true"):
            with self.subTest(value=value):
                result = self.service.set_muted_today(local(), value)  # type: ignore[arg-type]
                self.assertEqual("gecersiz", result.code)
        self.assertFalse(self.scheduler.is_muted())

    def test_pause_is_local_only_but_resume_is_allowed_remotely(self) -> None:
        refused = self.service.set_paused(remote("yonetici"), True)
        self.assertEqual("reddedildi", refused.code)
        self.assertFalse(self.scheduler.paused)
        paused = self.service.set_paused(local("nobetci"), True)
        again = self.service.set_paused(local("nobetci"), True)
        self.assertTrue(paused.detail["changed"])  # type: ignore[index]
        self.assertFalse(again.detail["changed"])  # type: ignore[index]
        self.assertTrue(self.scheduler.paused)
        self.assertTrue(self.service.status().paused)
        resumed = self.service.set_paused(remote("nobetci"), False)
        self.assertEqual("tamam", resumed.code)
        self.assertFalse(self.scheduler.paused)
        self.assertEqual(
            [False, True], [item["etkin"] for item in self.records("zamanlayici_durumu")]
        )

    def test_deferral_success_and_refusal_message_passthrough(self) -> None:
        before = self.scheduler.next_event()
        assert before is not None
        first = self.service.defer_next(remote(), 5)
        self.assertEqual("tamam", first.code)
        self.assertIn(before.label, first.message)
        self.assertEqual(
            (before.scheduled_at + timedelta(minutes=5)).isoformat(timespec="seconds"),
            first.detail["scheduled_at"],  # type: ignore[index]
        )
        self.assertIn((before.scheduled_at + timedelta(minutes=5)).strftime("%H:%M"), first.message)
        # Sıradaki olay her ertelemede değişebilir; sınır dolana kadar sürdürülür.
        accepted = 1
        refused = None
        for _ in range(20):
            outcome = self.service.defer_next(remote(), 5)
            if outcome.code != "tamam":
                refused = outcome
                break
            accepted += 1
        assert refused is not None
        self.assertFalse(refused.ok)
        self.assertEqual("reddedildi", refused.code)
        with self.assertRaises(ValueError) as caught:
            self.scheduler.defer_next(5)
        self.assertEqual(str(caught.exception), refused.message)
        self.assertEqual(0, self.service.status().deferral_remaining_count)
        self.assertEqual(1, len(self.records("zil_erteleme_reddedildi")))
        self.assertEqual(accepted, len(self.records("zil_ertelendi")))

    def test_deferral_rejects_invalid_minutes(self) -> None:
        for value in (0, 121, -5, True, "5", 2.5, None):
            with self.subTest(value=value):
                result = self.service.defer_next(local(), value)  # type: ignore[arg-type]
                self.assertEqual("gecersiz", result.code)
        self.assertEqual(3, self.service.status().deferral_remaining_count)

    def test_deferral_without_upcoming_event(self) -> None:
        self.config = replace(self.config, weekly_schedule={}, extra_events={})
        self.scheduler.update_config(self.config, CalendarEngine(self.config))
        result = self.service.defer_next(local(), 5)
        self.assertEqual("olay_yok", result.code)
        self.assertIsNone(self.service.status().next_event_time)

    def test_unexpected_failure_becomes_error_result(self) -> None:
        def boom(*args: object, **kwargs: object) -> bool:
            raise OSError("gizli ayrıntı C:\\Users\\biri")

        self.scheduler.set_muted_today = boom  # type: ignore[method-assign]
        result = self.service.set_muted_today(local(), True)
        self.assertFalse(result.ok)
        self.assertEqual("hata", result.code)
        self.assertNotIn("gizli", result.message)
        self.assertNotIn("gizli", "\n".join(self.handler.lines))
        self.assertEqual("OSError", self.records("eylem_hatasi")[0]["hata"])


class AuditTests(ServiceTestCase):
    def test_every_action_writes_one_audit_record(self) -> None:
        actor = Actor("nobetci", "panel", "127.0.0.1")
        self.ring_and_wait(actor, "ogretmen")
        self.service.stop_audio(actor)
        self.service.set_muted_today(actor, True)
        self.service.set_paused(actor, True)
        self.service.defer_next(actor, 5)
        self.service.ring(actor, "tatbikat_deprem", confirmed=True)
        records = self.records("eylem")
        self.assertEqual(
            [
                ("zil_cal", "ogretmen", "tamam"),
                ("ses_durdur", None, "calan_yok"),
                ("bugun_sustur", None, "tamam"),
                ("duraklat", None, "reddedildi"),
                ("ertele", None, "tamam"),
                ("zil_cal", "tatbikat_deprem", "reddedildi"),
            ],
            [(item["eylem"], item["ses"], item["sonuc"]) for item in records],
        )
        for item in records:
            self.assertEqual(
                {"aktor", "rol", "kaynak", "eylem", "ses", "sonuc", "zaman", "seviye", "olay"},
                set(item),
            )
            self.assertEqual(("panel", "nobetci", "127.0.0.1"), (item["aktor"], item["rol"], item["kaynak"]))

    def test_local_manual_play_leaves_an_audit_record(self) -> None:
        self.ring_and_wait(Actor("yonetici", "Yönetici", LOCAL_ORIGIN), "teneffus")
        record = self.records("eylem")[0]
        self.assertEqual(
            ("Yönetici", "yonetici", "yerel", "zil_cal", "teneffus", "tamam"),
            tuple(record[key] for key in ("aktor", "rol", "kaynak", "eylem", "ses", "sonuc")),
        )

    def test_free_text_never_reaches_the_log(self) -> None:
        secret = "<script>Ayşe 9/B müdür odasına</script>"
        hostile = Actor("nobetci", "panel\n\"},{\"olay\":\"sahte", "10.0.0.5\r\nX: y")
        self.service.ring(hostile, secret, confirmed=True)
        self.service.ring_sequence(Actor("nobetci", "Yerel", LOCAL_ORIGIN), (secret,), secret)
        self.service.set_muted_today(hostile, secret)  # type: ignore[arg-type]
        self.service.defer_next(hostile, secret)  # type: ignore[arg-type]
        joined = "\n".join(self.handler.lines)
        for fragment in ("script", "Ayşe", "müdür", "\\r", "\\n", "\\\""):
            with self.subTest(fragment=fragment):
                self.assertNotIn(fragment, joined)
        for line in self.handler.lines:
            json.loads(line)
        # Etiket ve kaynak yalnız harf, rakam ve birkaç ayraçla günlüğe girer.
        forged = [item for item in self.records("eylem") if item["rol"] == "nobetci" and item["kaynak"] != "yerel"]
        self.assertEqual({"panelolay:sahte"}, {item["aktor"] for item in forged})
        self.assertEqual({"10.0.0.5X: y"}, {item["kaynak"] for item in forged})
        self.assertEqual(set(), {item["olay"] for item in self.records()} - {"eylem", "bilinmeyen_ses_reddedildi"})
        self.assertEqual({None}, {item["ses"] for item in self.records("eylem")})
        self.assertEqual({None}, {item["ses"] for item in self.records("bilinmeyen_ses_reddedildi")})

    def test_refused_remote_request_does_not_notify_local_panel(self) -> None:
        self.service.ring(remote(), "yok")
        self.service.ring(remote(), "afad_kirmizi_alarm", confirmed=True)
        self.assertEqual([], self.notices)
        self.service.ring(local(), "yok")
        self.assertEqual(["uyarı"], [notice.level for notice in self.notices])


class BroadcastGateTests(ServiceTestCase):
    """K10 yayın kapısı: yalnız yerel OLMAYAN kaynak için; yerel pencere etkilenmez."""

    def _today(self):
        events = sorted(
            self.scheduler.events_for(MONDAY_MORNING.date()), key=lambda item: item.scheduled_at
        )
        self.assertTrue(events)
        return events

    def assert_gated(self, code: str, *, idle: bool = True) -> None:
        before = list(self.backend.played())
        result = self.service.ring(remote(), "ogretmen")
        self.assertFalse(result.ok)
        self.assertEqual(code, result.code)
        self.assertEqual(GATE_MESSAGES[code], result.message)
        if idle:
            self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual(before, self.backend.played())
        snapshot = self.service.status()
        self.assertFalse(snapshot.ring_allowed)
        self.assertEqual(code, snapshot.ring_blocked_code)
        self.assertEqual(
            {"allowed": False, "code": code, "reason": GATE_MESSAGES[code]},
            snapshot.to_dict()["ring"],
        )

    def assert_open(self) -> None:
        self.assertTrue(self.service.status().ring_allowed)
        self.assertIsNone(self.service.status().ring_blocked_code)
        result = self.ring_and_wait(remote(), "ogretmen")
        self.assertEqual("tamam", result.code, result.message)

    def test_messages_are_turkish_and_cover_every_gate_code(self) -> None:
        codes = {
            value for name, value in vars(services).items() if name.startswith("CODE_GATE_")
        }
        self.assertEqual(4, len(codes))
        self.assertEqual(codes, set(GATE_MESSAGES))
        for message in GATE_MESSAGES.values():
            self.assertIn("panelden zil çalınamaz", message)

    def test_school_hours_window_is_sixty_minutes_around_todays_events(self) -> None:
        events = self._today()
        first, last = events[0].scheduled_at, events[-1].scheduled_at
        self.assertEqual(60, services.SCHOOL_HOURS_MARGIN_MINUTES)
        table = (
            (first - timedelta(minutes=61), False),
            (first - timedelta(minutes=60), True),
            (first + timedelta(minutes=5, seconds=30), True),
            (last + timedelta(minutes=60), True),
            (last + timedelta(minutes=60, seconds=1), False),
            (datetime.combine(first.date(), time(3, 0)), False),
            (datetime.combine(first.date(), time(23, 30)), False),
        )
        for moment, allowed in table:
            with self.subTest(saat=moment.isoformat()):
                self.clock.set(moment)
                if allowed:
                    self.assert_open()
                else:
                    self.assert_gated("kapi_saat_disi")
                    # Zil bilgisayarının kendisi her saatte çalabilir.
                    self.assertEqual("tamam", self.ring_and_wait(local("nobetci"), "ogretmen").code)

    def test_day_without_events_is_outside_school_hours_all_day(self) -> None:
        sunday = MONDAY_MORNING.date() - timedelta(days=1)
        self.assertEqual((), tuple(self.scheduler.events_for(sunday)))
        for hour in (0, 9, 12, 23):
            with self.subTest(saat=hour):
                self.clock.set(datetime.combine(sunday, time(hour, 15)))
                self.assert_gated("kapi_saat_disi")
        self.assertEqual("tamam", self.ring_and_wait(local(), "ogretmen").code)

    def test_muted_day_blocks_panel_ring_and_panel_cannot_lift_a_local_mute(self) -> None:
        self.assertEqual("tamam", self.service.set_muted_today(local(), True).code)
        self.assert_gated("kapi_sessiz")
        # Durum ve "sesi durdur" panelden açık kalır.
        snapshot = self.service.status()
        self.assertTrue(snapshot.muted_today)
        self.assertFalse(snapshot.unmute_allowed)
        self.assertFalse(snapshot.to_dict()["unmute_allowed"])
        self.assertEqual("calan_yok", self.service.stop_audio(remote()).code)
        self.assertEqual("tamam", self.ring_and_wait(local("nobetci"), "ogretmen").code)
        # Kapı iki istekle aşılamaz: zil bilgisayarının açtığı sessize almayı panel kaldıramaz.
        before = list(self.backend.played())
        refused = self.service.set_muted_today(remote(), False)
        self.assertEqual(("reddedildi", False), (refused.code, refused.ok))
        self.assertEqual(services.UNMUTE_REFUSED_MESSAGE, refused.message)
        self.assertIn("zil bilgisayarı", refused.message)
        self.assertTrue(self.scheduler.is_muted())
        self.assert_gated("kapi_sessiz")
        self.assertEqual(before, self.backend.played())
        # Panelin yinelenen "aç" isteği sahipliği değiştirmez.
        self.assertEqual("tamam", self.service.set_muted_today(remote(), True).code)
        self.assertEqual("reddedildi", self.service.set_muted_today(remote(), False).code)
        # Zil bilgisayarı kaldırınca panel yeniden çalabilir.
        self.assertEqual("tamam", self.service.set_muted_today(local(), False).code)
        self.assertTrue(self.service.status().unmute_allowed)
        self.assert_open()

    def test_panel_can_undo_only_its_own_mute(self) -> None:
        self.assertEqual("tamam", self.service.set_muted_today(remote(), True).code)
        self.assertTrue(self.service.status().unmute_allowed)
        self.assert_gated("kapi_sessiz")
        self.assertEqual("tamam", self.service.set_muted_today(remote(), False).code)
        self.assert_open()
        # Panel açtı, zil bilgisayarı kaldırıp yeniden açtı: artık zil bilgisayarınındır.
        self.assertEqual("tamam", self.service.set_muted_today(remote(), True).code)
        self.assertEqual("tamam", self.service.set_muted_today(local(), False).code)
        self.assertEqual("tamam", self.service.set_muted_today(local(), True).code)
        self.assertFalse(self.service.status().unmute_allowed)
        self.assertEqual("reddedildi", self.service.set_muted_today(remote(), False).code)
        # Sessiz değilken panelin "kaldır" isteği zararsızdır (hedef durumlu).
        self.assertEqual("tamam", self.service.set_muted_today(local(), False).code)
        self.assertEqual("tamam", self.service.set_muted_today(remote(), False).code)

    def test_local_mute_racing_a_remote_unmute_is_never_lifted(self) -> None:
        """Uzak "kaldır" denetimi geçtikten sonra araya giren yerel sessize alma silinmez."""
        original = self.scheduler.set_muted_today
        local_results: list[ServiceResult] = []
        racer: list[threading.Thread] = []

        def hooked(muted: bool, now: datetime | None = None) -> bool:
            if not racer and muted is False:
                # Uzak istek denetimi geçti; tam bu anda zil bilgisayarındaki
                # yönetici "Bugün zil çalma"ya basar.
                thread = threading.Thread(
                    target=lambda: local_results.append(self.service.set_muted_today(local(), True)),
                    daemon=True,
                )
                racer.append(thread)
                thread.start()
                thread.join(0.2)
                # Yerel istek, uzak işlem bitene kadar bekler (aynı kilit).
                self.assertTrue(thread.is_alive())
            return original(muted, now)

        self.scheduler.set_muted_today = hooked  # type: ignore[method-assign]
        result = self.service.set_muted_today(remote(), False)
        racer[0].join(WAIT)
        self.assertFalse(racer[0].is_alive())
        self.assertEqual("tamam", result.code)
        self.assertIn("zaten sessize alınmamış", result.message)
        self.assertEqual(["tamam"], [item.code for item in local_results])
        self.assertTrue(self.scheduler.is_muted())
        snapshot = self.service.status()
        self.assertFalse(snapshot.unmute_allowed)
        self.assertEqual("kapi_sessiz", snapshot.ring_blocked_code)
        self.assertEqual("reddedildi", self.service.set_muted_today(remote(), False).code)

    def _plan_exam(self, start: time, end: time) -> None:
        day = MONDAY_MORNING.date()
        rule = DateRule(
            "Ortak sınav",
            ExceptionKind.EXAM,
            day,
            day,
            (
                EventSpec(time(9, 55), EventType.ANNOUNCEMENT, "Sınav — yerlerinizi alınız", "sinav_hazirlik"),
                EventSpec(start, EventType.ANNOUNCEMENT, "Sınav başladı", "sinav_basladi"),
                EventSpec(end, EventType.ANNOUNCEMENT, "Sınav süresi bitti", "sinav_bitti"),
            ),
        )
        self.config = replace(self.config, date_rules=[rule])
        self.scheduler.update_config(self.config, CalendarEngine(self.config))

    def test_exam_window_blocks_panel_ring_until_the_end_announcement(self) -> None:
        self._plan_exam(time(10, 0), time(10, 40))
        day = MONDAY_MORNING.date()
        table = (
            (time(9, 54, 59), None),
            (time(9, 55), "kapi_sinav"),
            (time(10, 20), "kapi_sinav"),
            (time(10, 40), "kapi_sinav"),
            (time(10, 40, 1), None),
        )
        for moment, code in table:
            with self.subTest(saat=moment.isoformat()):
                self.clock.set(datetime.combine(day, moment))
                if code is None:
                    self.assert_open()
                else:
                    self.assert_gated(code)
                    self.assertEqual("tamam", self.ring_and_wait(local(), "ogretmen").code)

    def test_deferred_end_announcement_keeps_the_exam_window_closed(self) -> None:
        self._plan_exam(time(10, 0), time(10, 40))
        day = MONDAY_MORNING.date()
        self.clock.set(datetime.combine(day, time(10, 35)))
        # Bitiş anonsu panelden iki kez (toplam 10 dk) ertelenir: yeni saat 10:50.
        for expected in ("10:45", "10:50"):
            result = self.service.defer_next(remote(), 5)
            self.assertEqual("tamam", result.code, result.message)
            self.assertIn(expected, result.message)
        for moment, code in (
            (time(10, 44), "kapi_sinav"),
            (time(10, 50), "kapi_sinav"),
            (time(10, 50, 1), None),
        ):
            with self.subTest(saat=moment.isoformat()):
                self.clock.set(datetime.combine(day, moment))
                if code is None:
                    self.assert_open()
                else:
                    self.assert_gated(code)

    def test_protected_broadcast_blocks_panel_ring_with_its_own_reason(self) -> None:
        self.start_held(local(), "saygi_ti", confirmed=True)
        self.assert_gated("kapi_korunan_yayin", idle=False)
        # "Sesi durdur" mevcut koruma kurallarıyla çalışır: panelden onay ister.
        self.assertEqual("onay_gerekli", self.service.stop_audio(remote()).code)
        self.assertEqual("tamam", self.service.stop_audio(local(), confirmed=True).code)
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assert_open()

    def test_ordinary_bell_playing_is_busy_not_gated(self) -> None:
        self.start_held(local(), "ogretmen")
        self.assertTrue(self.service.status().ring_allowed)
        self.assertEqual("mesgul", self.service.ring(remote(), "teneffus").code)

    def test_sound_policy_refusals_take_precedence_over_the_gate(self) -> None:
        self.assertEqual("tamam", self.service.set_muted_today(local(), True).code)
        self.assertEqual("reddedildi", self.service.ring(remote(), "tatbikat_deprem").code)
        self.assertEqual("bilinmeyen_ses", self.service.ring(remote(), "yok").code)
        self.assertEqual("yetki_yok", self.service.ring(remote("goruntuleme"), "ogretmen").code)

    def test_gated_request_is_audited_and_does_not_disturb_the_local_window(self) -> None:
        self.clock.set(datetime.combine(MONDAY_MORNING.date(), time(23, 30)))
        self.assert_gated("kapi_saat_disi")
        self.assertEqual([], self.notices)
        self.assertEqual(0, self.music_stops)
        record = self.records("eylem")[-1]
        self.assertEqual(
            ("zil_cal", "kapi_saat_disi", "127.0.0.1", "uyarı"),
            (record["eylem"], record["sonuc"], record["kaynak"], record["seviye"]),
        )

    def test_network_origin_is_gated_like_the_loopback_panel(self) -> None:
        self.clock.set(datetime.combine(MONDAY_MORNING.date(), time(23, 30)))
        actor = Actor(role="nobetci", label="panel", origin="192.168.1.25")
        self.assertEqual("kapi_saat_disi", self.service.ring(actor, "ogretmen").code)

    def test_unreadable_schedule_keeps_the_gate_closed(self) -> None:
        def broken(day):
            raise RuntimeError("takvim okunamadı")

        self.scheduler.events_for = broken  # type: ignore[method-assign]
        result = self.service.ring(remote(), "ogretmen")
        self.assertEqual("kapi_saat_disi", result.code)
        self.assertEqual("kapi_saat_disi", self.service._ring_gate()[0])  # type: ignore[index]
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertEqual([], self.backend.played())


class StatusTests(ServiceTestCase):
    def test_snapshot_is_json_serialisable_and_complete(self) -> None:
        snapshot = self.service.status()
        payload = json.loads(json.dumps(snapshot.to_dict(), ensure_ascii=False))
        upcoming = self.scheduler.next_event()
        assert upcoming is not None
        self.assertEqual(self.config.school_name, payload["school_name"])
        self.assertEqual("2026-09-07T08:00:00", payload["server_time"])
        self.assertEqual(__version__, payload["version"])
        self.assertEqual(
            {"label": upcoming.label, "time": upcoming.scheduled_at.isoformat(timespec="seconds")},
            payload["next_event"],
        )
        self.assertIsNone(payload["playing"])
        self.assertFalse(payload["muted_today"])
        self.assertFalse(payload["paused"])
        self.assertEqual({"remaining_count": 3, "remaining_minutes": 30}, payload["deferral"])
        self.assertEqual([], payload["notices"])
        self.assertEqual({"allowed": True, "code": None, "reason": None}, payload["ring"])

    def test_snapshot_shows_what_is_playing_and_recent_notices(self) -> None:
        self.start_held(remote(), "ogretmen")
        playing = self.service.status().to_dict()["playing"]
        self.assertEqual("Öğretmen zili", playing["label"])
        self.assertEqual("panel", playing["source"])
        self.assertFalse(playing["protected"])
        self.assertTrue(playing["since"].startswith("2026-09-07T0"))
        self.backend.release.set()
        self.assertTrue(self.service.wait_idle(WAIT))
        self.assertIsNone(self.service.status().playing_label)
        for index in range(7):
            self.service.observe_notice(SchedulerNotice("uyarı", f"Kaçırılan zil {index}"))
        notices = self.service.status().notices
        self.assertEqual(5, len(notices))
        self.assertEqual("Kaçırılan zil 6", notices[-1]["message"])
        self.assertEqual({"level", "message", "time"}, set(notices[0]))

    def test_status_is_safe_from_eight_threads_while_actions_run(self) -> None:
        done = threading.Event()
        errors: list[BaseException] = []
        counts: list[int] = []

        def reader() -> None:
            seen = 0
            try:
                while True:
                    json.dumps(self.service.status().to_dict())
                    seen += 1
                    if done.is_set():
                        break
            except BaseException as exc:  # test iş parçacığı: hata ana teste taşınır
                errors.append(exc)
            counts.append(seen)

        readers = [threading.Thread(target=reader, name=f"durum-{index}") for index in range(8)]
        for thread in readers:
            thread.start()
        try:
            actors = (local("yonetici"), remote("nobetci"), local("nobetci"))
            for round_index in range(12):
                actor = actors[round_index % len(actors)]
                self.service.ring(actor, "ogretmen")
                self.service.set_muted_today(actor, round_index % 2 == 0)
                self.service.stop_audio(actor)
                self.service.defer_next(actor, 5)
                self.service.set_paused(actor, False)
                self.service.observe_notice(SchedulerNotice("bilgi", f"tur {round_index}"))
                self.assertTrue(self.service.wait_idle(WAIT))
            self.start_held(local(), "saygi_ti", confirmed=True)
            self.assertTrue(self.service.status().playing_protected)
            self.service.stop_audio(local(), confirmed=True)
            self.assertTrue(self.service.wait_idle(WAIT))
        finally:
            done.set()
            for thread in readers:
                thread.join(WAIT)
        self.assertEqual([], errors)
        self.assertEqual(8, len(counts))
        self.assertTrue(all(count >= 1 for count in counts))
        self.assertFalse(any(thread.is_alive() for thread in readers))
        self.assertFalse(self.playback.busy)


class TwoExamDayGateTests(ServiceTestCase):
    """Aynı güne düşen, pencereleri çakışmayan iki planlı sınav (bulgu 3).

    İkinci sınavın ``keep_lesson_bells`` kapalı olsa bile birincinin anonsları
    korunur; yayın kapısı (``_ring_gate``) iki pencereyi ayrı ayrı kapatır,
    aradaki boşlukta panelden zil çalınabilir.
    """

    # Kapı doğrulayıcıları BroadcastGateTests'ten ödünç alınır; alt sınıf
    # yapılmaz ki o sınıfın testleri ikinci kez koşmasın.
    assert_gated = BroadcastGateTests.assert_gated
    assert_open = BroadcastGateTests.assert_open

    def _plan_two_exams(self, order: str) -> None:
        from okul_zili.domain import ExamPlan, ExamSlot
        from okul_zili.exams import exam_events

        day = MONDAY_MORNING.date()
        first_plan = ExamPlan((ExamSlot(time(10, 0), 40),))
        second_plan = ExamPlan((ExamSlot(time(11, 0), 40),), keep_lesson_bells=False)
        first = DateRule("Birinci sınav", ExceptionKind.EXAM, day, day, exam_events(first_plan), exam_plan=first_plan)
        second = DateRule("İkinci sınav", ExceptionKind.EXAM, day, day, exam_events(second_plan), exam_plan=second_plan)
        rules = [first, second] if order == "ileri" else [second, first]
        self.config = replace(self.config, date_rules=rules)
        self.scheduler.update_config(self.config, CalendarEngine(self.config))

    def test_gate_closes_each_window_and_opens_between_them(self) -> None:
        day = MONDAY_MORNING.date()
        table = (
            (time(9, 54, 59), None),
            (time(9, 55), "kapi_sinav"),
            (time(10, 20), "kapi_sinav"),
            (time(10, 40), "kapi_sinav"),
            (time(10, 40, 1), None),
            (time(10, 54, 59), None),
            (time(10, 55), "kapi_sinav"),
            (time(11, 20), "kapi_sinav"),
            (time(11, 40), "kapi_sinav"),
            (time(11, 40, 1), None),
        )
        for order in ("ileri", "geri"):
            self._plan_two_exams(order)
            sounds = [event.sound_id for event in self.scheduler.events_for(day)]
            self.assertEqual(2, sounds.count("sinav_basladi"), order)
            self.assertEqual(2, sounds.count("sinav_bitti"), order)
            for moment, code in table:
                with self.subTest(sira=order, saat=moment.isoformat()):
                    self.clock.set(datetime.combine(day, moment))
                    if code is None:
                        self.assert_open()
                    else:
                        self.assert_gated(code)

    def test_overlapping_exams_keep_the_gate_closed_until_the_last_end(self) -> None:
        # Çakışan pencereler kaydetmede engellenir (exam_window_conflicts), ama
        # eski bir ayar dosyası ya da yedekten gelen çakışan çift kapıyı
        # ikinci sınav sürerken açmamalıdır: eşleştirme kural (kaynak) başınadır.
        from okul_zili.domain import ExamPlan, ExamSlot
        from okul_zili.exams import exam_events

        day = MONDAY_MORNING.date()
        first_plan = ExamPlan((ExamSlot(time(10, 0), 40),), lead_minutes=10)
        second_plan = ExamPlan((ExamSlot(time(10, 20), 60),), lead_minutes=10)
        first = DateRule("Birinci sınav", ExceptionKind.EXAM, day, day, exam_events(first_plan), exam_plan=first_plan)
        second = DateRule("İkinci sınav", ExceptionKind.EXAM, day, day, exam_events(second_plan), exam_plan=second_plan)
        table = (
            (time(9, 49, 59), None),
            (time(9, 50), "kapi_sinav"),
            (time(10, 40, 1), "kapi_sinav"),
            (time(11, 0), "kapi_sinav"),
            (time(11, 20), "kapi_sinav"),
            (time(11, 20, 1), None),
        )
        for rules in ([first, second], [second, first]):
            self.config = replace(self.config, date_rules=rules)
            self.scheduler.update_config(self.config, CalendarEngine(self.config))
            for moment, code in table:
                with self.subTest(ilk=rules[0].name, saat=moment.isoformat()):
                    self.clock.set(datetime.combine(day, moment))
                    if code is None:
                        self.assert_open()
                    else:
                        self.assert_gated(code)


if __name__ == "__main__":
    unittest.main()
