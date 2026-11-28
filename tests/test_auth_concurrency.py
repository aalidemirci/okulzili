"""Faz 9.1 (U1, U4, U14): giriş kısıtlamasının eşzamanlı ve iki örnekli
davranışı ile ``AuthRepository.verify`` uç durumları.

Sayaç testleri gerçek iş parçacığı kullanır; PBKDF2 yerine sayan sahte bir
doğrulayıcı verilir ki testler hızlı ve belirlenimci kalsın.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from okul_zili import auth as auth_module
from okul_zili.auth import (
    ITERATIONS,
    LOGIN_DELAY_CAP_SECONDS,
    LOGIN_FREE_ATTEMPTS,
    MAX_ITERATIONS,
    MAX_PIN_INPUT_LENGTH,
    AuthRepository,
    LoginThrottle,
)


class _CountingCheck:
    """Her çağrıyı sayan, her zaman reddeden sahte doğrulayıcı."""

    def __init__(self, result: bool = False, delay: float = 0.002) -> None:
        self.calls = 0
        self.result = result
        self.delay = delay
        self._lock = threading.Lock()

    def __call__(self) -> bool:
        with self._lock:
            self.calls += 1
        # Kilitsiz kodda yarış penceresini açık tutar (PBKDF2 süresinin vekili).
        time.sleep(self.delay)
        return self.result


def _run_concurrently(count: int, target) -> list[BaseException]:
    barrier = threading.Barrier(count)
    errors: list[BaseException] = []

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            target(index)
        except BaseException as exc:  # noqa: BLE001 - test iş parçacığı hatası toplanır
            errors.append(exc)

    threads = [threading.Thread(target=runner, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return errors


def _disk_state(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["profiles"]


class LoginThrottleConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)
        self.path = self.directory / "giris-denemeleri.json"

    def _leftover_temporaries(self) -> list[str]:
        return [item.name for item in self.directory.iterdir() if item.name.endswith(".tmp")]

    def test_concurrent_wrong_attempts_after_free_tries_verify_only_once(self) -> None:
        # U1: serbest haklar tükendikten sonra 50 eşzamanlı yanlış denemeden
        # yalnız biri gerçekten doğrulanır; kalanı bekleme süresine takılır.
        throttle = LoginThrottle(self.path)
        for _ in range(LOGIN_FREE_ATTEMPTS):
            throttle.register_failure("nobetci", now=1000.0)
        check = _CountingCheck()
        results: list[tuple[bool, int]] = []
        results_lock = threading.Lock()

        def attempt(_index: int) -> None:
            outcome = throttle.attempt("nobetci", check, now=1000.0)
            with results_lock:
                results.append(outcome)

        self.assertEqual([], _run_concurrently(50, attempt))
        self.assertEqual(1, check.calls)
        self.assertEqual(1, sum(1 for _ok, wait in results if wait == 0))
        self.assertEqual(49, sum(1 for ok, wait in results if not ok and wait > 0))
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, _disk_state(self.path)["nobetci"]["failures"])
        self.assertEqual([], self._leftover_temporaries())

    def test_concurrent_burst_from_clean_state_is_limited_to_free_tries(self) -> None:
        throttle = LoginThrottle(self.path)
        check = _CountingCheck()
        self.assertEqual(
            [],
            _run_concurrently(50, lambda _i: throttle.attempt("nobetci", check, now=1000.0)),
        )
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, check.calls)
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, _disk_state(self.path)["nobetci"]["failures"])

    def test_separate_instances_on_same_file_share_the_limit(self) -> None:
        # app.py her giriş penceresi için yeni örnek kurar; sınır örnek başına
        # değil dosya başına olmalıdır.
        check = _CountingCheck()

        def attempt(_index: int) -> None:
            LoginThrottle(self.path).attempt("nobetci", check, now=1000.0)

        self.assertEqual([], _run_concurrently(50, attempt))
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, check.calls)
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, _disk_state(self.path)["nobetci"]["failures"])

    def test_concurrent_register_failure_loses_no_update(self) -> None:
        # Eski sabit ".tmp" adı eşzamanlı yazımda çakışıyor, hata yutuluyordu.
        throttle = LoginThrottle(self.path)

        def spam(_index: int) -> None:
            for _ in range(5):
                throttle.register_failure("nobetci", now=1000.0)

        self.assertEqual([], _run_concurrently(20, spam))
        self.assertEqual(100, _disk_state(self.path)["nobetci"]["failures"])
        self.assertEqual([], self._leftover_temporaries())

    def test_attempt_contract(self) -> None:
        throttle = LoginThrottle(self.path)
        wrong = _CountingCheck(delay=0)
        for _ in range(LOGIN_FREE_ATTEMPTS + 1):
            self.assertEqual((False, 0), throttle.attempt("yonetici", wrong, now=1000.0))
        # Bekleme sürerken doğrulayıcı hiç çağrılmaz, sayaç da artmaz.
        right = _CountingCheck(result=True, delay=0)
        self.assertEqual((False, 2), throttle.attempt("yonetici", right, now=1000.0))
        self.assertEqual(0, right.calls)
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 1, _disk_state(self.path)["yonetici"]["failures"])
        # Süre dolunca doğru giriş sayacı sıfırlar.
        self.assertEqual((True, 0), throttle.attempt("yonetici", right, now=1002.0))
        self.assertEqual(1, right.calls)
        self.assertNotIn("yonetici", _disk_state(self.path))
        self.assertEqual(0, LoginThrottle(self.path).wait_seconds("yonetici", now=1002.0))

    def test_attempt_counts_raising_check_as_failure(self) -> None:
        throttle = LoginThrottle(self.path)

        def broken() -> bool:
            raise RuntimeError("doğrulayıcı çöktü")

        with self.assertRaises(RuntimeError):
            throttle.attempt("nobetci", broken, now=1000.0)
        self.assertEqual(1, _disk_state(self.path)["nobetci"]["failures"])
        # Kilit bırakılmış olmalı: sonraki çağrı takılmaz.
        self.assertEqual(0, throttle.wait_seconds("nobetci", now=1000.0))

    def test_attempt_with_real_repository(self) -> None:
        repository = AuthRepository(self.directory / "profiller.json")
        repository.set_pin("nobetci", "4826")
        throttle = LoginThrottle(self.path)
        self.assertEqual(
            (False, 0), throttle.attempt("nobetci", lambda: repository.verify("nobetci", "0000"))
        )
        self.assertEqual(1, _disk_state(self.path)["nobetci"]["failures"])
        self.assertEqual(
            (True, 0), throttle.attempt("nobetci", lambda: repository.verify("nobetci", "4826"))
        )
        self.assertNotIn("nobetci", _disk_state(self.path))


class LoginThrottleTwoInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)
        self.path = self.directory / "giris-denemeleri.json"

    def test_stale_instance_does_not_erase_other_roles_counter(self) -> None:
        # U4: uzun ömürlü (bayat) örnek başka bir rol için kayıt yazarken
        # diğer örneğin yönetici sayacını silmemelidir.
        long_lived = LoginThrottle(self.path)
        dialog_side = LoginThrottle(self.path)
        for _ in range(12):
            dialog_side.register_failure("yonetici", now=1000.0)
        expected_wait = LoginThrottle(self.path).wait_seconds("yonetici", now=1000.0)
        self.assertGreater(expected_wait, 0)
        long_lived.register_failure("nobetci", now=1000.0)
        self.assertEqual(expected_wait, LoginThrottle(self.path).wait_seconds("yonetici", now=1000.0))
        self.assertEqual(expected_wait, long_lived.wait_seconds("yonetici", now=1000.0))
        state = _disk_state(self.path)
        self.assertEqual(12, state["yonetici"]["failures"])
        self.assertEqual(1, state["nobetci"]["failures"])

    def test_stale_instance_does_not_resurrect_reset_counter(self) -> None:
        first = LoginThrottle(self.path)
        for _ in range(8):
            first.register_failure("yonetici", now=1000.0)
        stale = LoginThrottle(self.path)
        self.assertGreater(stale.wait_seconds("yonetici", now=1000.0), 0)
        first.register_success("yonetici")
        stale.register_failure("nobetci", now=1000.0)
        self.assertEqual(0, stale.wait_seconds("yonetici", now=1000.0))
        self.assertNotIn("yonetici", _disk_state(self.path))

    def test_failures_from_two_instances_accumulate(self) -> None:
        first = LoginThrottle(self.path)
        second = LoginThrottle(self.path)
        for _ in range(3):
            first.register_failure("nobetci", now=1000.0)
            second.register_failure("nobetci", now=1000.0)
        self.assertEqual(6, _disk_state(self.path)["nobetci"]["failures"])
        self.assertEqual(4, first.wait_seconds("nobetci", now=1000.0))

    def test_failed_write_keeps_state_in_memory_and_retries(self) -> None:
        throttle = LoginThrottle(self.path)
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            for _ in range(LOGIN_FREE_ATTEMPTS + 2):
                throttle.register_failure("yonetici", now=1000.0)  # arayüze istisna çıkmaz
            self.assertEqual(4, throttle.wait_seconds("yonetici", now=1000.0))
        self.assertFalse(self.path.exists())
        self.assertEqual([], [item.name for item in self.directory.iterdir()])
        # Yazım yeniden mümkün olunca bekleyen durum da diske iner.
        throttle.register_failure("nobetci", now=1000.0)
        state = _disk_state(self.path)
        self.assertEqual(LOGIN_FREE_ATTEMPTS + 2, state["yonetici"]["failures"])
        self.assertEqual(1, state["nobetci"]["failures"])
        self.assertEqual(4, LoginThrottle(self.path).wait_seconds("yonetici", now=1000.0))

    def test_failed_reset_is_retried_on_next_save(self) -> None:
        throttle = LoginThrottle(self.path)
        for _ in range(8):
            throttle.register_failure("yonetici", now=1000.0)
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            throttle.register_success("yonetici")
            self.assertEqual(0, throttle.wait_seconds("yonetici", now=1000.0))
        self.assertEqual(8, _disk_state(self.path)["yonetici"]["failures"])
        throttle.register_failure("nobetci", now=1000.0)
        self.assertNotIn("yonetici", _disk_state(self.path))

    def test_hostile_counter_file_is_tolerated(self) -> None:
        cases = {
            "dev sayaç": {"profiles": {"yonetici": {"failures": 10**9, "last_failure": 1000.0}}},
            "sonsuz zaman": {"profiles": {"yonetici": {"failures": 9, "last_failure": float("inf")}}},
            "nesne değil": {"profiles": {"yonetici": 7}},
            "liste": {"profiles": [1, 2]},
            "kök liste": [1],
        }
        for label, raw in cases.items():
            with self.subTest(label):
                self.path.write_text(json.dumps(raw), encoding="utf-8")
                throttle = LoginThrottle(self.path)
                wait = throttle.wait_seconds("yonetici", now=1000.0)
                self.assertTrue(0 <= wait <= LOGIN_DELAY_CAP_SECONDS)
                throttle.register_failure("nobetci", now=1000.0)
        self.path.write_text(json.dumps(cases["dev sayaç"]), encoding="utf-8")
        self.assertEqual(
            LOGIN_DELAY_CAP_SECONDS, LoginThrottle(self.path).wait_seconds("yonetici", now=1000.0)
        )

    def test_clock_set_back_does_not_extend_wait_beyond_delay(self) -> None:
        throttle = LoginThrottle(self.path)
        for _ in range(LOGIN_FREE_ATTEMPTS + 1):
            throttle.register_failure("yonetici", now=1_000_000.0)
        # Saat bir gün geri alındı: bekleme yine en çok 2 sn.
        back = 1_000_000.0 - 86400
        self.assertEqual(2, throttle.wait_seconds("yonetici", now=back))
        # ...ve gerçekten 2 sn sonra biter; eskiden saat farkı (bir gün) boyunca
        # hep 2 dönüyor, doğru PIN'le de girilemiyordu.
        self.assertEqual(1, throttle.wait_seconds("yonetici", now=back + 1))
        self.assertEqual(0, throttle.wait_seconds("yonetici", now=back + 2))
        right = _CountingCheck(result=True, delay=0)
        self.assertEqual((True, 0), throttle.attempt("yonetici", right, now=back + 2))
        self.assertEqual(1, right.calls)

    def test_clock_set_back_correction_is_persisted(self) -> None:
        first = LoginThrottle(self.path)
        for _ in range(14):
            first.register_failure("yonetici", now=1_000_000.0)
        back = 1_000_000.0 - 86400
        # Her giriş penceresi yeni örnek kurar; düzeltme diske inmeli ki
        # sonraki örnek beklemeyi baştan başlatmasın.
        blocked = _CountingCheck(result=True, delay=0)
        self.assertEqual(
            (False, LOGIN_DELAY_CAP_SECONDS),
            LoginThrottle(self.path).attempt("yonetici", blocked, now=back),
        )
        self.assertEqual(0, blocked.calls)
        state = _disk_state(self.path)["yonetici"]
        self.assertEqual(14, state["failures"])
        self.assertEqual(back, state["last_failure"])
        self.assertEqual(200, LoginThrottle(self.path).wait_seconds("yonetici", now=back + 100))
        self.assertEqual(
            0, LoginThrottle(self.path).wait_seconds("yonetici", now=back + LOGIN_DELAY_CAP_SECONDS)
        )

    def test_clock_set_back_wait_expires_even_if_file_is_not_writable(self) -> None:
        throttle = LoginThrottle(self.path)
        for _ in range(LOGIN_FREE_ATTEMPTS + 2):
            throttle.register_failure("yonetici", now=1_000_000.0)
        back = 1_000_000.0 - 86400
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            self.assertEqual(4, throttle.wait_seconds("yonetici", now=back))
            self.assertEqual(3, throttle.wait_seconds("yonetici", now=back + 1))
            self.assertEqual(0, throttle.wait_seconds("yonetici", now=back + 4))
        self.assertEqual(1_000_000.0, _disk_state(self.path)["yonetici"]["last_failure"])
        # Yazım yeniden mümkün olunca düzeltme de diske iner.
        throttle.register_failure("nobetci", now=back + 4)
        self.assertEqual(back, _disk_state(self.path)["yonetici"]["last_failure"])

    def test_unsaved_reset_does_not_erase_newer_failures_of_other_instance(self) -> None:
        first = LoginThrottle(self.path)
        for _ in range(8):
            first.register_failure("yonetici", now=1000.0)
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            first.register_success("yonetici")
        # Sıfırlama yazılamadı; bu arada başka örnek aynı role yeni hata yazdı.
        other = LoginThrottle(self.path)
        for _ in range(4):
            other.register_failure("yonetici", now=1000.0)
        expected_wait = LoginThrottle(self.path).wait_seconds("yonetici", now=1000.0)
        self.assertGreater(expected_wait, 0)
        first.register_failure("nobetci", now=1000.0)
        state = _disk_state(self.path)
        self.assertEqual(12, state["yonetici"]["failures"])
        self.assertEqual(1, state["nobetci"]["failures"])
        self.assertEqual(expected_wait, first.wait_seconds("yonetici", now=1000.0))
        # Bekleyen sıfırlama düşmüş olmalı: sonraki yazımlar da sayacı silmez.
        first.register_failure("nobetci", now=1000.0)
        self.assertEqual(12, _disk_state(self.path)["yonetici"]["failures"])

    def test_unsaved_failures_do_not_resurrect_counter_reset_by_other_instance(self) -> None:
        first = LoginThrottle(self.path)
        for _ in range(8):
            first.register_failure("yonetici", now=1000.0)
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            first.register_failure("yonetici", now=1000.0)
        self.assertEqual(8, _disk_state(self.path)["yonetici"]["failures"])
        LoginThrottle(self.path).register_success("yonetici")
        first.register_failure("nobetci", now=1000.0)
        self.assertNotIn("yonetici", _disk_state(self.path))
        self.assertEqual(0, first.wait_seconds("yonetici", now=1000.0))

    def test_unsaved_failures_are_added_on_top_of_other_instances_failures(self) -> None:
        first = LoginThrottle(self.path)
        for _ in range(3):
            first.register_failure("yonetici", now=1000.0)
        with mock.patch.object(auth_module.os, "replace", side_effect=PermissionError("kilitli")):
            first.register_failure("yonetici", now=1001.0)
            first.register_failure("yonetici", now=1002.0)
        other = LoginThrottle(self.path)
        for _ in range(4):
            other.register_failure("yonetici", now=1000.0)
        first.register_failure("nobetci", now=1002.0)
        state = _disk_state(self.path)["yonetici"]
        self.assertEqual(9, state["failures"])  # 3 ortak + 4 diğer örnek + 2 yazılamamış
        self.assertEqual(1002.0, state["last_failure"])
        # Fark yalnız bir kez eklenir.
        first.register_failure("nobetci", now=1002.0)
        self.assertEqual(9, _disk_state(self.path)["yonetici"]["failures"])


class TemporaryFileHygieneTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)

    def _names(self) -> set[str]:
        return {item.name for item in self.directory.iterdir()}

    def _make(self, name: str, age_seconds: float) -> None:
        target = self.directory / name
        target.write_text("artık", encoding="utf-8")
        stamp = time.time() - age_seconds
        os.utime(target, (stamp, stamp))

    def test_constructors_remove_only_stale_temporaries_of_their_own_file(self) -> None:
        # Yazım ortasında öldürülen süreçten kalan benzersiz adlı artıklar.
        self._make("giris-denemeleri.json.abc12345.tmp", 3600)
        self._make("giris-denemeleri.json.yeni0001.tmp", 0)  # süren bir yazım olabilir
        self._make("profiller.json.def67890.tmp", 3600)
        self._make("profiller.json.tmp", 3600)  # eski sürümün sabit adlı artığı
        self._make("profiller.json.gelecek1.tmp", -86400)  # saat geri alınmış
        self._make("ayarlar.json.xyz.tmp", 3600)  # başka modülün dosyası
        self._make("profiller.json.bozuk-20260101-000000", 3600)  # karantina kopyası
        LoginThrottle(self.directory / "giris-denemeleri.json")
        self.assertNotIn("giris-denemeleri.json.abc12345.tmp", self._names())
        self.assertIn("giris-denemeleri.json.yeni0001.tmp", self._names())
        self.assertIn("profiller.json.def67890.tmp", self._names())
        AuthRepository(self.directory / "profiller.json")
        self.assertEqual(
            {
                "giris-denemeleri.json.yeni0001.tmp",
                "ayarlar.json.xyz.tmp",
                "profiller.json.bozuk-20260101-000000",
            },
            self._names(),
        )

    def test_missing_directory_is_tolerated(self) -> None:
        missing = self.directory / "yok" / "giris-denemeleri.json"
        self.assertEqual(0, LoginThrottle(missing).wait_seconds("yonetici", now=1000.0))
        self.assertIsNone(AuthRepository(self.directory / "yok" / "profiller.json").recovery_note)

    def test_failed_fdopen_closes_descriptor_and_removes_temporary(self) -> None:
        target = self.directory / "profiller.json"
        closed: list[int] = []
        real_close = os.close

        def spy_close(descriptor: int) -> None:
            closed.append(descriptor)
            real_close(descriptor)

        with mock.patch.object(auth_module.os, "fdopen", side_effect=OSError("açılamadı")), \
                mock.patch.object(auth_module.os, "close", side_effect=spy_close):
            with self.assertRaises(OSError):
                auth_module._atomic_write_text(target, "{}")
        self.assertEqual(1, len(closed))
        # Tanıtıcı açık kalsaydı Windows'ta geçici dosya silinemezdi.
        self.assertEqual(set(), self._names())


class VerifyEdgeCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.path = Path(self._directory.name) / "profiller.json"
        repository = AuthRepository(self.path)
        repository.set_pin("nobetci", "4826")
        self.raw = json.loads(self.path.read_text(encoding="utf-8"))

    def _repository_with(self, **overrides) -> AuthRepository:
        raw = json.loads(json.dumps(self.raw))
        raw["profiles"]["nobetci"].update(overrides)
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        return AuthRepository(self.path)

    def _spy(self):
        return mock.patch.object(
            auth_module.hashlib, "pbkdf2_hmac", wraps=hashlib.pbkdf2_hmac
        )

    def test_unconfigured_and_unknown_roles_run_dummy_hash(self) -> None:
        repository = AuthRepository(self.path)
        for role in ("goruntuleme", "yok-boyle-rol"):
            with self.subTest(role), self._spy() as spy:
                self.assertFalse(repository.verify(role, "4826"))
                self.assertEqual(1, spy.call_count)
                self.assertEqual(ITERATIONS, spy.call_args.args[3])

    def test_non_ascii_hash_fails_closed_without_raising(self) -> None:
        repository = self._repository_with(pin_hash="ş" * 64)
        self.assertFalse(repository.verify("nobetci", "4826"))

    def test_non_ascii_salt_fails_closed_without_raising(self) -> None:
        repository = self._repository_with(salt="ğ" * 32)
        self.assertFalse(repository.verify("nobetci", "4826"))

    def test_absurd_iterations_are_never_executed(self) -> None:
        for iterations in (MAX_ITERATIONS + 1, 2_000_000_000, 0, -5):
            with self.subTest(iterations), self._spy() as spy:
                repository = self._repository_with(iterations=iterations)
                self.assertFalse(repository.verify("nobetci", "4826"))
                for call in spy.call_args_list:
                    self.assertEqual(ITERATIONS, call.args[3])

    def test_infinite_numbers_in_profile_file_are_quarantined_not_raised(self) -> None:
        # json modülü Infinity ve 1e999'u float('inf') okur; int(inf)
        # OverflowError verir ve eskiden kurucudan (uygulama açılışından) çıkardı.
        text = json.dumps(self.raw)
        cases = {
            "iterations Infinity": text.replace(f'"iterations": {ITERATIONS}', '"iterations": Infinity'),
            "iterations 1e999": text.replace(f'"iterations": {ITERATIONS}', '"iterations": 1e999'),
            "schema_version Infinity": text.replace('"schema_version": 1', '"schema_version": Infinity'),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                self.assertNotEqual(text, broken)
                self.path.write_text(broken, encoding="utf-8")
                repository = AuthRepository(self.path)  # istisna fırlatmamalı
                self.assertIsNotNone(repository.recovery_note)
                self.assertFalse(repository.profiles["nobetci"].configured)
                self.assertFalse(repository.verify("nobetci", "4826"))
                self.assertTrue(
                    any(".bozuk-" in item.name for item in self.path.parent.iterdir())
                )

    def test_overlong_pin_is_rejected_before_hashing(self) -> None:
        repository = AuthRepository(self.path)
        with self._spy() as spy:
            self.assertFalse(repository.verify("nobetci", "9" * (MAX_PIN_INPUT_LENGTH + 1)))
            self.assertFalse(repository.verify("nobetci", "9" * 2_000_000))
            self.assertFalse(repository.verify("goruntuleme", "9" * 2_000_000))
            self.assertEqual(0, spy.call_count)

    def test_non_string_inputs_are_rejected(self) -> None:
        repository = AuthRepository(self.path)
        self.assertFalse(repository.verify("nobetci", None))  # type: ignore[arg-type]
        self.assertFalse(repository.verify("nobetci", 4826))  # type: ignore[arg-type]
        self.assertFalse(repository.verify(["nobetci"], "4826"))  # type: ignore[arg-type]
        self.assertFalse(repository.verify("nobetci", "\ud800"))

    def test_valid_pin_still_verifies(self) -> None:
        repository = AuthRepository(self.path)
        self.assertTrue(repository.verify("nobetci", "4826"))
        self.assertFalse(repository.verify("nobetci", "4827"))
        self.assertFalse(repository.verify("nobetci", ""))

    def test_concurrent_set_pin_leaves_valid_file_and_no_temporaries(self) -> None:
        repository = AuthRepository(self.path)
        with mock.patch.object(auth_module, "ITERATIONS", 1000):
            errors = _run_concurrently(
                8, lambda index: repository.set_pin("goruntuleme", f"{1000 + index}")
            )
        self.assertEqual([], errors)
        self.assertTrue(AuthRepository(self.path).profiles["goruntuleme"].configured)
        self.assertIsNone(AuthRepository(self.path).recovery_note)
        self.assertEqual(
            [], [item.name for item in self.path.parent.iterdir() if item.name.endswith(".tmp")]
        )


if __name__ == "__main__":
    unittest.main()
