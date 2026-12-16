import re
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from pw_usage_monitor.collectors import event
from pw_usage_monitor.core import Store, digest, export_legacy_journals as export_journals, write_work
from pw_usage_monitor.date_view import DIRECTORY, INDEX, OVERVIEW, project_files


class DateViewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name))
        self.store.init("本机")
        self.journals = self.store.root / "journals"
        self.root = self.journals / DIRECTORY
        self.day = self.root / "2026-12-14"

    def add(self, record, at="2026-12-13T16:00:00Z", export=False, **kw):
        return write_work(self.store, dict(dict(id=record, tool="codex", title="测试", stage="finish",
            work_id="job-1", project="项目一", session_id="s1", turn_id="t1", result="已核对"), **kw),
            observed_at=at, context={}, export=export)

    def test_empty_and_live_append(self):
        export_journals(self.store)
        self.assertIn("暂无作业记录", (self.root / INDEX).read_text(encoding="utf8"))
        self.add("a", export=True)
        export_journals(self.store)
        self.assertIn("按日期查看", (self.journals / "00_项目日志索引.md").read_text(encoding="utf8"))
        self.assertIn("已核对", (self.day / "项目一.md").read_text(encoding="utf8"))
        self.assertIn("待采集", (self.day / OVERVIEW).read_text(encoding="utf8"))

    def test_beijing_midnight_dst_late_and_correction(self):
        self.add("a", stage="begin")
        self.add("b", "2026-12-13T15:59:59Z", stage="progress")
        self.add("c", "2026-07-03T16:00:00Z")
        self.add("d", stage="correction", revision_of="a")
        export_journals(self.store)
        index = (self.root / INDEX).read_text(encoding="utf8")
        self.assertLess(index.find("2026-12-14"), index.find("2026-12-13"))
        text = (self.day / "项目一.md").read_text(encoding="utf8")
        self.assertIn("2026-12-13 08:00:00 PST", text)
        self.assertIn("修正原记录", text)
        self.assertIn("修正", (self.day / OVERVIEW).read_text(encoding="utf8"))
        self.assertIn("23:59:59", (self.root / "2026-12-13/项目一.md").read_text(encoding="utf8"))
        self.assertIn("09:00:00 PDT", (self.root / "2026-07-04/项目一.md").read_text(encoding="utf8"))

    def test_safe_distinct_names_and_navigation(self):
        projects = ["../A", "A:B", "A/B", "a-b", "CON", "nul.txt", "X #1[2](3)%", "00_当天总览",
                    ".", "?", "ä", "a\u0308", "商品" * 80, "商品" * 81, "为|何", "ABC. "]
        names = list(project_files(projects).values())
        self.assertEqual(len(set(x.casefold() for x in names)), len(projects))
        for i, project in enumerate(projects):
            self.add(f"id{i}", project=project, title="a|b\n![请勿加载](xxx)<script>", result="secret=sensitive")
        export_journals(self.store)
        self.assertEqual(len(list(self.day.glob("*.md"))), len(projects) + 1)
        for path in self.root.rglob("*.md"):
            text = path.read_text(encoding="utf8")
            self.assertNotIn("<script>", text)
            self.assertNotIn("![", text)
            self.assertNotIn("sensitive", text)
            for target in re.findall(r"(?<!\\)\]\(([^)]+)\)", text):
                link = (path.parent / unquote(target)).resolve()
                self.assertTrue(link.is_relative_to(self.root.resolve()) and link.is_file(), target)

    def test_existing_archive_not_duplicated_or_rewritten(self):
        for n in range(30):
            self.add(f"old-{n}")
        before = self.store.facts("work")
        export_journals(self.store)
        legacy = self.journals / digest("项目一")[:16]
        self.assertIn("### ", (legacy / "AI-作业日志存档.md").read_text(encoding="utf8"))
        page = self.day / "项目一.md"
        stamp = page.stat().st_mtime_ns
        export_journals(self.store)
        self.assertEqual(page.stat().st_mtime_ns, stamp)
        self.assertEqual(page.read_text(encoding="utf8").count("- 记录 ID"), 30)
        self.assertEqual(self.store.facts("work"), before)

    def test_daily_share_not_cumulative_or_duplicated(self):
        self.add("start", stage="begin")
        self.add("done")
        self.add("next", "2026-12-14T16:00:00Z")
        for rid, at, turn, total in [("first","2026-12-13T16:00:00Z","t1",110),
                                      ("other","2026-12-13T16:00:00Z","t2",330),
                                      ("future","2026-12-14T16:00:00Z","t1",220)]:
            self.store.insert("usage", event("codex", {"id":"source"}, "s1", rid, at,
                {"input_tokens":total-10, "output_tokens":10, "total_tokens":total},
                "model", None, turn, self.store.config()["device_id"], "request"))
        export_journals(self.store)
        text = (self.day / OVERVIEW).read_text(encoding="utf8")
        self.assertEqual(text.count("| 110 | 25.00% |"), 1)
        self.assertNotIn("330", text)
        self.assertIn("| 220 | 100.00% |", (self.root / "2026-12-15" / OVERVIEW).read_text(encoding="utf8"))
