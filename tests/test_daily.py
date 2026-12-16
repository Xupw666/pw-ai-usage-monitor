import json
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pw_usage_monitor import daily, scheduler
from pw_usage_monitor.collectors import event
from pw_usage_monitor.core import Store, digest, export_journals, export_legacy_journals, write_work
from pw_usage_monitor.runtime import record_tick


LAST = "2026-12-31T15:59:59Z"
NEW = "2026-12-31T16:00:00Z"
NEXT = "2027-01-01T16:00:00Z"


class JournalTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name)
        self.store = Store(self.path / "data")
        self.device = self.store.init("本机")["device_id"]
        self.store.set("record_only", True)
        self.root = self.store.root / daily.FOLDER
        self.current = self.root / daily.TODAY
        self.dec = self.root / daily.HISTORY / "AI-202612-作业日志存档.md"
        self.jan = self.root / daily.HISTORY / "AI-202701-作业日志存档.md"

    def work(self, rid, at=LAST, **fields):
        raw = dict(id=rid, work_id="job", title="测试", tool="codex", project="项目",
                   stage="finish", summary="多行\n保留原文", result="完成", session_id="s", turn_id="t")
        raw.update(fields)
        return write_work(self.store, raw, observed_at=at, context={}, export=False)

    def usage(self, rid, at=LAST, turn="t", total=110):
        body = event("codex", {"id": "src"}, "s", rid, at,
                     {"input_tokens": total-10, "output_tokens": 10, "cached_input_tokens": 2, "total_tokens": total},
                     "model", None, turn, self.device, "request")
        return self.store.insert("usage", body)

    def render(self, when=LAST):
        with patch.object(daily, "now", return_value=when):
            return export_journals(self.store)

    def test_many_projects_no_line_limit_one_file(self):
        for i in range(30):
            self.work(f"r{i}", project=f"P/{i}:题")
        self.render()
        self.assertGreater(len(self.current.read_text().splitlines()), 350)
        self.assertEqual(len(list(self.store.root.rglob("*.md"))), 1)
        self.assertEqual(self.current.read_text().count("- 记录ID："), 30)
        self.assertFalse((self.store.root / "journals").exists())
        self.assertFalse((self.store.root / "记录查看").exists())
        self.assertIn("待采集", self.current.read_text())

    def test_midnight_year_and_exact_bytes(self):
        self.work("last")
        self.render()
        first = self.current.read_bytes()
        self.work("new", NEW)
        self.render(NEW)
        self.assertEqual(self.dec.read_bytes(), first)
        second = self.current.read_bytes()
        self.assertIn("2027-01-01", second.decode().splitlines()[0])
        self.assertNotIn("- 记录ID：last", second.decode())
        self.render(NEXT)
        self.assertEqual(self.jan.read_bytes(), second)
        self.assertEqual(self.dec.read_bytes(), first)
        self.assertNotIn("- 记录ID：", self.current.read_text())
        self.assertEqual(len(list((self.root / daily.HISTORY).glob("*.md"))), 2)

    def test_same_month_is_strict_concatenation_and_replay(self):
        self.work("one", NEW)
        self.render(NEW)
        first = self.current.read_bytes()
        self.work("two", NEXT)
        self.render(NEXT)
        second = self.current.read_bytes()
        when = "2027-01-02T16:03:00Z"
        self.render(when)
        self.assertEqual(self.jan.read_bytes(), first + second)
        mtime = self.jan.stat().st_mtime_ns
        self.render(when)
        self.assertEqual(self.jan.stat().st_mtime_ns, mtime)
        self.assertEqual(self.jan.read_bytes(), first + second)

    def test_sleep_recovery_no_observer_or_email(self):
        self.work("last")
        self.render()
        original = self.current.read_bytes()
        self.work("new", NEW)
        with patch.object(daily, "now", return_value="2027-02-03T00:00:00Z"):
            r = record_tick(self.store)
        self.assertFalse(r["mail_attempted"])
        self.assertEqual(self.dec.read_bytes(), original)
        self.assertIn("记录ID：new", self.jan.read_text())
        self.assertIn("2027-02-03", self.current.read_text())

    def test_late_record_after_active_day_then_next_rollover(self):
        self.work("first", NEW)
        self.render(NEW)
        self.work("today", NEXT)
        self.render(NEXT)
        closed = self.jan.read_bytes()
        self.work("late", NEW, stage="correction", revision_of="first")
        self.render(NEXT)
        with_late = self.jan.read_bytes()
        self.assertTrue(with_late.startswith(closed))
        self.assertEqual(with_late.decode().count("- 记录ID：late"), 1)
        current = self.current.read_bytes()
        self.render("2027-01-02T16:01:00Z")
        self.assertEqual(self.jan.read_bytes(), with_late + current)

    def test_day_scoped_usage_no_duplicate_and_late_update(self):
        self.work("start", stage="begin")
        self.work("end")
        self.usage("a")
        self.usage("b", turn="missing", total=330)
        self.render()
        view = self.current.read_text()
        self.assertEqual(view.count("| 110 | 25% |"), 1)
        self.assertIn("本轮 Token（限当日）　110", view)
        self.work("next", NEW)
        self.usage("c", NEW, total=220)
        self.render(NEW)
        self.assertEqual(self.dec.read_text(), view)
        self.assertIn("| 220 | 100% |", self.current.read_text())
        self.usage("late")
        self.render(NEW)
        self.assertTrue(self.dec.read_text().startswith(view))
        self.assertEqual(self.dec.read_text().count("- 记录ID："), 2)
        self.assertIn("| 220 | 40% |", self.dec.read_text())
        self.render(NEW)
        self.assertEqual(self.dec.read_text().count("· 补记"), 1)

    def test_legacy_entries_kept_verbatim_including_old_snapshots(self):
        for n in range(25):
            self.work("r"+str(n), stage="progress")
        export_legacy_journals(self.store)
        folder = self.store.root / "journals" / digest("项目")[:16]
        original = {p:p.read_bytes() for p in folder.glob("*.md")}
        with self.store.connect() as c:
            pre = c.execute("SELECT count(*) FROM archive_entries").fetchone()[0]
        self.assertGreater(pre, 0)
        facts = self.store.facts()
        self.render(NEW)
        for p, content in original.items():
            self.assertEqual(p.read_bytes(), content)
            if p.name.startswith("AI-"):
                self.assertIn(content.split(b"\n\n",1)[1], self.dec.read_bytes())
        self.assertEqual(self.dec.read_text().count("- 记录ID："), 25)
        self.assertEqual(self.store.facts(), facts)
        self.assertEqual(self.render(NEW), 25)

    def test_error_before_archive_keeps_live_and_retry_recovers(self):
        self.work("f")
        self.render()
        before = self.current.read_bytes()
        with patch.object(daily, "atomic", side_effect=OSError("full disk")):
            with self.assertRaises(OSError):
                self.render(NEW)
        self.assertEqual(self.current.read_bytes(), before)
        self.render(NEW)
        self.assertEqual(self.dec.read_bytes(), before)

    def test_interruption_after_archive_before_replacing_live(self):
        self.work("f")
        self.render()
        before = self.current.read_bytes()
        original = daily.atomic
        def broken(p, text):
            if p == self.current:
                raise OSError("partial")
            original(p, text)
        with patch.object(daily, "atomic", side_effect=broken):
            with self.assertRaises(OSError):
                self.render(NEW)
        self.assertEqual(self.current.read_bytes(), before)
        self.assertEqual(self.dec.read_bytes(), before)
        self.render(NEW)
        self.assertEqual(self.dec.read_bytes(), before)

    def test_crash_after_replace_and_next_append(self):
        self.work("a")
        self.render()
        self.work("b")
        original = daily.atomic
        def broken(p, text):
            original(p, text)
            raise OSError("interrupted")
        with patch.object(daily, "atomic", side_effect=broken):
            with self.assertRaises(OSError):
                self.render()
        self.work("c")
        self.render()
        self.assertEqual(self.current.read_text().count("- 记录ID："), 3)

    def test_modified_archive_is_protected_and_missing_can_be_rebuilt(self):
        self.work("old")
        self.render(NEW)
        original = self.dec.read_bytes()
        self.dec.write_bytes(b"private notes")
        with self.assertRaises(ValueError):
            self.render(NEW)
        self.assertEqual(self.dec.read_bytes(), b"private notes")
        self.dec.rename(self.path / "external.md")
        self.render(NEW)
        self.assertEqual(self.dec.read_bytes(), original)

    def test_external_live_not_overwritten_and_clock_regression_blocked(self):
        self.work("old")
        self.render(NEW)
        with self.assertRaises(ValueError):
            self.render(LAST)
        self.current.write_text("manual")
        self.work("now", NEW)
        with self.assertRaises(ValueError):
            self.render(NEW)
        self.assertEqual(self.current.read_text(), "manual")

    @unittest.skipIf(os.name == "nt", "POSIX symlink fixture")
    def test_refuse_output_link_outside_store(self):
        self.root.symlink_to(self.path, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.render()
        self.assertFalse((self.path / daily.TODAY).exists())

    def test_darwin_boundary_and_periodic_timer(self):
        with patch.object(scheduler.sys, "platform", "darwin"), patch.object(Path, "home", return_value=self.path), \
                patch.object(scheduler.os, "getuid", return_value=501, create=True), patch.object(scheduler.subprocess, "run"):
            result = scheduler.install(self.store)
        spec = plistlib.loads((self.path / "Library/LaunchAgents" / (result["label"] + ".plist")).read_bytes())
        self.assertEqual(spec["ProgramArguments"][-1], "record-tick")
        self.assertEqual(spec["StartCalendarInterval"], {"Minute": 0})
        self.assertEqual(spec["StartInterval"], 300)

    def test_windows_record_only_xml_install_simulated(self):
        with patch.object(scheduler.sys, "platform", "win32"), patch.object(scheduler.subprocess, "run"), \
                patch.object(scheduler.subprocess, "check_output", return_value="TEST\\local"):
            scheduler.install(self.store)
        self.assertIn("record-tick</", (self.store.root/"scheduler.xml").read_text())
