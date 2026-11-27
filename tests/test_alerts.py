from __future__ import annotations

from dataclasses import dataclass
import ast
from datetime import datetime
from pathlib import Path
import threading
import unittest

from okul_zili.alerts import READY_TEXT, STATUS_CRITICAL, STATUS_READY, STATUS_WARNING, AlertLedger


@dataclass(frozen=True)
class Check:
    level: str
    title: str
    detail: str


class AlertLedgerTests(unittest.TestCase):
    """D6: kaçırılan zil uyarıları panelde görünür ve 'Sistem hazır' demez."""

    def test_warning_changes_status_even_without_critical(self) -> None:
        ledger = AlertLedger()
        self.assertEqual(STATUS_READY, ledger.status([]))
        self.assertTrue(ledger.add("uyarı", "Kaçırılan zil topluca çalınmadı (120 sn gecikme): 1. ders", datetime(2026, 9, 7, 9, 5)))
        self.assertEqual(STATUS_WARNING, ledger.status([]))
        self.assertFalse(ledger.has_critical)
        lines = ledger.lines([])
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("UYARI · 07.09 09:05 — Kaçırılan zil"))

    def test_critical_outranks_warning_and_preflight(self) -> None:
        ledger = AlertLedger()
        ledger.add("uyarı", "Uyku algılandı")
        ledger.add("kritik", "Ses cihazı yok")
        self.assertEqual(STATUS_CRITICAL, ledger.status([Check("uyarı", "Disk", "az yer")]))
        lines = ledger.lines([Check("uyarı", "Disk", "az yer")])
        self.assertTrue(lines[0].startswith("KRİTİK ·"))
        self.assertTrue(lines[1].startswith("UYARI ·"))
        self.assertEqual("Disk: az yer", lines[2])

    def test_preflight_levels_count_without_ledger_entries(self) -> None:
        ledger = AlertLedger()
        self.assertEqual(STATUS_WARNING, ledger.status([Check("uyarı", "Sonraki zil", "yok")]))
        self.assertEqual(STATUS_CRITICAL, ledger.status([Check("kritik", "Ses cihazı", "yok")]))

    def test_consecutive_duplicate_messages_are_recorded_once(self) -> None:
        ledger = AlertLedger()
        self.assertTrue(ledger.add("uyarı", "aynı"))
        self.assertFalse(ledger.add("uyarı", "aynı"))
        self.assertTrue(ledger.add("uyarı", "farklı"))
        self.assertTrue(ledger.add("uyarı", "aynı"))
        # U14: yinelenen ileti yeni satır açmaz; sayaçla tek satırda toplanır
        # ve en yeni kayıt olarak öne geçer (eskiden üç satır olurdu).
        self.assertEqual(2, len(ledger.warnings))
        self.assertEqual(["farklı", "aynı"], [item.split(" — ", 1)[-1] for item in ledger.warnings])
        self.assertIn("(3 kez)", ledger.warnings[-1])

    def test_info_level_is_ignored_and_clear_resets_both(self) -> None:
        ledger = AlertLedger()
        self.assertFalse(ledger.add("bilgi", "Ses çalındı"))
        ledger.add("uyarı", "a")
        ledger.add("kritik", "b")
        self.assertEqual(2, ledger.clear())
        self.assertEqual([READY_TEXT], ledger.lines([]))
        self.assertEqual(STATUS_READY, ledger.status([]))

    def test_limits_keep_most_recent_entries(self) -> None:
        ledger = AlertLedger(critical_limit=2, warning_limit=2)
        for index in range(4):
            ledger.add("uyarı", f"u{index}")
            ledger.add("kritik", f"k{index}")
        self.assertEqual(["u2", "u3"], [item.split(" — ", 1)[-1] for item in ledger.warnings])
        self.assertEqual(["k2", "k3"], [item.split(" — ", 1)[-1] for item in ledger.criticals])


    # --- U14: tekilleştirme ve iş parçacığı güvenliği -----------------------

    def test_repeated_identical_warnings_do_not_evict_a_missed_bell(self) -> None:
        ledger = AlertLedger(warning_limit=3)
        missed = "Kaçırılan zil topluca çalınmadı (120 sn gecikme): 1. ders"
        ledger.add("uyarı", missed, datetime(2026, 9, 7, 9, 5))
        for index in range(20):
            ledger.add("uyarı", "Başka bir ses çaldığı için zil bekletildi" if index % 2 else "Uyku algılandı")
        messages = [item.split(" — ", 1)[-1] for item in ledger.warnings]
        self.assertIn(missed, messages)
        self.assertEqual(3, len(messages))
        self.assertTrue(any("(10 kez)" in line for line in ledger.lines([])))
        self.assertTrue(any(line.startswith("UYARI · 07.09 09:05 — Kaçırılan zil") for line in ledger.lines([])))

    def test_repeat_updates_stamp_and_count_on_a_single_line(self) -> None:
        ledger = AlertLedger()
        ledger.add("kritik", "Ses cihazı yok", datetime(2026, 9, 7, 9, 0))
        self.assertFalse(ledger.add("kritik", "Ses cihazı yok", datetime(2026, 9, 7, 9, 30)))
        self.assertEqual(("07.09 09:30 (2 kez) — Ses cihazı yok",), ledger.criticals)
        self.assertEqual(1, ledger.clear())
        self.assertFalse(ledger.has_critical)

    def test_concurrent_adds_and_reads_are_safe(self) -> None:
        ledger = AlertLedger()
        errors: list[BaseException] = []
        stop = threading.Event()

        def writer(worker: int) -> None:
            try:
                for index in range(400):
                    ledger.add("uyarı", f"uyarı {worker}-{index % 7}")
                    ledger.add("kritik", f"kritik {index % 3}")
            except BaseException as exc:  # pragma: no cover - hata olursa test düşer
                errors.append(exc)

        def reader() -> None:
            try:
                while not stop.is_set():
                    for line in ledger.lines([]):
                        self.assertTrue(line)
                    for entry in ledger.warnings:
                        self.assertIn(" — ", entry)
                    ledger.status([])
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        readers = [threading.Thread(target=reader) for _ in range(2)]
        writers = [threading.Thread(target=writer, args=(index,)) for index in range(6)]
        for item in readers + writers:
            item.start()
        for item in writers:
            item.join(timeout=20)
        stop.set()
        for item in readers:
            item.join(timeout=5)
        self.assertEqual([], errors)
        self.assertEqual(8, len(ledger.warnings))
        # Üç farklı kritik ileti 6 × 400 kez geldi: üç satır, toplam sayaç tam.
        self.assertEqual(3, len(ledger.criticals))
        total = sum(int(item.split("(")[1].split(" kez")[0]) for item in ledger.criticals)
        self.assertEqual(6 * 400, total)


class UiCallQueueTests(unittest.TestCase):
    """9.7 (U9): işçi iş parçacıkları Tk'ye dokunmadan arayüze çağrı bırakır."""

    def test_posts_from_worker_threads_are_kept_until_drained(self) -> None:
        from okul_zili.app import UiCallQueue

        calls = UiCallQueue()
        ran: list[tuple[int, int]] = []

        def worker(index: int) -> None:
            for step in range(50):
                calls.post(lambda index=index, step=step: ran.append((index, step)))

        workers = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for item in workers:
            item.start()
        for item in workers:
            item.join(timeout=10)
        # Ana döngü henüz dönmüyor: hiçbir çağrı çalışmadı, hiçbiri kaybolmadı.
        self.assertEqual([], ran)
        self.assertEqual(400, calls.pending())
        self.assertEqual(400, calls.drain(lambda callback: callback()))
        self.assertEqual(400, len(ran))
        for index in range(8):
            self.assertEqual(list(range(50)), [step for owner, step in ran if owner == index])
        self.assertEqual(0, calls.drain(lambda callback: callback()))

    def test_dispatch_failure_drops_only_that_call(self) -> None:
        from okul_zili.app import UiCallQueue

        calls = UiCallQueue()
        ran: list[str] = []
        calls.post(lambda: ran.append("bir"))
        calls.post(lambda: ran.append("iki"))
        calls.post(lambda: ran.append("üç"))

        def dispatch(callback) -> None:
            if len(ran) == 1:
                ran.append("hata")
                raise RuntimeError("main thread is not in main loop")
            callback()

        self.assertEqual(2, calls.drain(dispatch))
        self.assertEqual(["bir", "hata", "üç"], ran)

    def test_app_never_calls_root_after_zero_outside_the_ui_pump(self) -> None:
        # İşçi/tepsi iş parçacıklarının arayüze aktarımı hep sıfır gecikmeli
        # root.after(0, …) idi; hepsi _post_to_ui'ye taşındı. Tek istisna,
        # arayüz iş parçacığında çalışan pompa (_drain_ui_calls).
        source = Path(__file__).resolve().parents[1] / "src" / "okul_zili" / "app.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        app_class = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == "OkulZiliApp"
        )
        offenders: list[str] = []
        posts = 0
        for method in app_class.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            for node in ast.walk(method):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                if node.func.attr == "_post_to_ui":
                    posts += 1
                if (
                    node.func.attr == "after"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == 0
                    and method.name != "_drain_ui_calls"
                ):
                    offenders.append(f"{method.name}:{node.lineno}")
        self.assertEqual([], offenders)
        self.assertGreaterEqual(posts, 12)
        post = next(
            item for item in app_class.body
            if isinstance(item, ast.FunctionDef) and item.name == "_post_to_ui"
        )
        # _post_to_ui Tk'ye dokunmaz: gövdesinde root erişimi yoktur.
        self.assertFalse(
            any(isinstance(node, ast.Attribute) and node.attr == "root" for node in ast.walk(post))
        )


if __name__ == "__main__":
    unittest.main()
