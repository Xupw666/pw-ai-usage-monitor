import concurrent.futures
import copy
import json
import plistlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from pw_usage_monitor.core import Store, write_work, light, markdown, clock_labels, encoded, RECIPIENT
from pw_usage_monitor.collectors import normalize, collect, add_source, effective_usage, coverage
from pw_usage_monitor.secrets import MemoryVault
from pw_usage_monitor.transport import enroll, import_enrollment, configure_mail, queue_incremental, receive, packet, peers, save_peer, send_pending, mail_message
from pw_usage_monitor.runtime import tick, due_slot, change_schedule
from pw_usage_monitor.integration import integrate, check_log
from pw_usage_monitor.scheduler import specification

class MonitorTests(unittest.TestCase):
    def setUp(self):
        import ssl
        tls = patch("pw_usage_monitor.transport.tls_context", side_effect=ssl.create_default_context)
        tls.start(); self.addCleanup(tls.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.hub = Store(self.root / "hub"); self.hub.init("测试主机", "hub")
        self.agent = Store(self.root / "agent"); self.agent.init("测试设备")
        self.hv, self.av = MemoryVault(), MemoryVault()
        e = enroll(self.hub, self.hv, self.agent.config()["device_id"], "agent@example.test", "测试设备")
        import_enrollment(self.agent, self.av, e)

    def tearDown(self): self.tmp.cleanup()

    def work(self, ident="w1", **updates):
        v = {"id": ident, "work_id": "task1", "tool": "codex", "project": "测试项目", "title": "核对增量归集", "stage": "finish", "category": "软件开发", "goal": "验证记录", "summary": "已完成隔离测试", "actions": ["修改解析", "运行测试"], "result": "候选完成", "verification": "本机测试通过；业务未验收", "risks": "Windows待验", "next_action": "实机检查", "session_id": "s1"}
        v.update(updates); return write_work(self.agent, v)

    def queued(self, store=None):
        with (store or self.agent).connect() as c:
            return [json.loads(r[0]) for r in c.execute("SELECT body FROM batches ORDER BY rowid")]

    def mail_config(self, store=None, vault=None):
        store, vault = store or self.agent, vault or self.av
        address = RECIPIENT if store.config()["role"] == "hub" else "agent@example.test"
        configure_mail(store, vault, {"address": address, "smtp_host": "smtp.example.test", "imap_host": "imap.example.test"}, "fixture-password")

    def test_work_idempotency_correction_and_no_token_estimates(self):
        a, b = self.work(), self.work()
        self.assertEqual(a, b); self.assertEqual(len(self.agent.facts("work")), 1)
        with self.assertRaises(ValueError): self.work(result="changed")
        with self.assertRaises(ValueError): self.work("bad", tokens=100)
        c = self.work("w2", stage="correction", revision_of="w1", result="修正结论")
        self.assertEqual(c["revision_of"], "w1")
        self.assertEqual(len(self.agent.facts("work")), 2)

    def test_archive_preserves_exact_entries_and_unsent_queue(self):
        records = [self.work("w" + str(i), title="任务" + str(i)) for i in range(30)]
        from pw_usage_monitor.core import export_legacy_journals
        export_legacy_journals(self.agent)
        folders = [p for p in (self.agent.root / "journals").iterdir() if (p / "AI-作业日志.md").is_file()]
        self.assertEqual(len(folders), 1)
        folder = folders[0]
        active = (folder / "AI-作业日志.md").read_text(encoding="utf-8")
        archive = (folder / "AI-作业日志存档.md").read_text(encoding="utf-8")
        self.assertTrue(archive.count("### ") > 0)
        self.assertLessEqual(len(active.splitlines()), 350)
        for r in records:
            self.assertEqual((active + archive).count(markdown(r)), 1)
        queue_incremental(self.agent, self.av)
        self.assertEqual(sum(sum(e["kind"] == "work" for e in p["payload"]["events"]) for p in self.queued()), 30)
        self.assertEqual(queue_incremental(self.agent, self.av), 0)

    def test_concurrent_writers_export_all_records(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: self.work("parallel-" + str(i)), range(12)))
        from pw_usage_monitor.core import export_legacy_journals
        export_legacy_journals(self.agent)
        folders = [p for p in (self.agent.root / "journals").iterdir() if (p / "AI-作业日志.md").is_file()]
        self.assertEqual(len(folders), 1)
        folder = folders[0]
        self.assertEqual((self.agent.root / "作业日志/AI-作业日志.md").read_text(encoding="utf-8").count("- 记录ID："), 12)
        text = (folder / "AI-作业日志.md").read_text(encoding="utf-8") + (folder / "AI-作业日志存档.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("### "), 12)

    def test_light_never_includes_actions_files_or_submission_hash(self):
        raw = self.work(actions=["FULL DETAIL ONLY"], files=["source-code.py"], result="api_key=secret123 done")
        v = light("work", raw)
        self.assertNotIn("actions", v); self.assertNotIn("files", v)
        self.assertNotIn("submission_hash", v)
        self.assertNotIn("secret123", encoded(v)); self.assertIn("FULL DETAIL ONLY", markdown(raw))

    def test_dual_time_and_daylight_saving(self):
        self.assertEqual(clock_labels("2026-12-08T09:00:00+08:00")["los_angeles"], "2026-12-07T17:00:00-08:00")
        self.assertEqual(clock_labels("2026-07-08T16:30:00+08:00")["los_angeles"], "2026-07-08T01:30:00-07:00")
        with self.assertRaises(ValueError): clock_labels("2026-12-08T09:00:00")

    def test_provider_accounting_no_double_cache_or_reasoning(self):
        cx = normalize("codex", {"input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 20, "reasoning_output_tokens": 10, "total_tokens": 120})
        cl = normalize("claude", {"input_tokens": 10, "cache_read_input_tokens": 80, "cache_creation_input_tokens": 10, "output_tokens": 20, "output_tokens_details": {"thinking_tokens": 10}})
        self.assertEqual(cx["total_tokens"], cl["total_tokens"])
        self.assertEqual(cl["input_total_tokens"], 100)
        self.assertIsNone(normalize("codex", {})["total_tokens"])

    def codex_file(self, path):
        usage = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 20, "total_tokens": 120}
        objects = [{"type": "session_meta", "payload": {"id": "s1"}}, {"type": "turn_context", "payload": {"model": "fixture-model", "effort": "high", "turn_id": "t1"}}, {"type": "event_msg", "timestamp": "2026-12-08T01:00:00Z", "payload": {"type": "token_count", "info": {"total_token_usage": usage, "last_token_usage": usage}}}, {"type": "token_usage_record", "timestamp": "2026-12-08T01:00:00Z", "payload": {"response_id": "r1", "session_id": "s1", "turn_id": "t1", "model": "fixture-model", "usage": usage}}]
        path.write_text("\n".join(encoded(o) for o in objects) + "\n", encoding="utf-8")
        return objects

    def test_codex_detail_preferred_and_duplicate_copy(self):
        folder = self.root / "logs"; folder.mkdir(); p = folder / "one.jsonl"
        self.codex_file(p); (folder / "copy.jsonl").write_bytes(p.read_bytes())
        add_source(self.agent, "codex", folder)
        self.assertEqual(collect(self.agent)[0]["added"], 1)
        self.assertEqual(collect(self.agent)[0]["added"], 0)
        self.assertEqual(sum(r["usage"]["total_tokens"] for r in effective_usage(self.agent)), 120)
        self.assertEqual(len(coverage(self.agent)["missing_worklogs"]), 1)
        self.work(); self.assertEqual(coverage(self.agent)["missing_worklogs"], [])

    def test_codex_fallback_deltas_and_repeated_totals(self):
        p = self.root / "old.jsonl"; rows = self.codex_file(p)[:-1]
        rows.append(copy.deepcopy(rows[-1])); last = copy.deepcopy(rows[-1]); last["payload"]["info"]["total_token_usage"] = {"input_tokens": 200, "cached_input_tokens": 100, "output_tokens": 40, "total_tokens": 240}; rows.append(last)
        p.write_text("\n".join(encoded(r) for r in rows) + "\n", encoding="utf-8")
        add_source(self.agent, "codex", p); collect(self.agent)
        self.assertEqual(sum(r["usage"]["total_tokens"] for r in effective_usage(self.agent)), 240)

    def test_partial_tail_retried_without_loss(self):
        p = self.root / "partial.jsonl"; rows = self.codex_file(p)
        p.write_text("\n".join(encoded(r) for r in rows), encoding="utf-8")
        add_source(self.agent, "codex", p); collect(self.agent)
        with p.open("a") as f: f.write("\n")
        collect(self.agent)
        self.assertEqual(sum(r["usage"]["total_tokens"] for r in effective_usage(self.agent)), 120)

    def test_claude_streaming_final_snapshot_does_not_double_count(self):
        p = self.root / "claude.jsonl"
        def row(out): return {"type": "assistant", "timestamp": "2026-12-08T01:00:00Z", "sessionId": "s2", "message": {"id": "response2", "model": "fixture-claude", "usage": {"input_tokens": 5, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 15, "output_tokens": out}}}
        p.write_text(encoded(row(1)) + "\n", encoding="utf-8")
        add_source(self.agent, "claude", p); collect(self.agent)
        with p.open("a") as f: f.write(encoded(row(12)) + "\n")
        collect(self.agent)
        effective = effective_usage(self.agent)
        self.assertEqual(len(effective), 1); self.assertEqual(effective[0]["usage"]["total_tokens"], 42)

    def test_corrupt_source_reports_unknown_not_zero(self):
        p = self.root / "bad.jsonl"; p.write_text("{broken}\n", encoding="utf-8")
        add_source(self.agent, "codex", p)
        self.assertEqual(collect(self.agent)[0]["status"], "error")
        self.assertEqual(effective_usage(self.agent), [])

    def test_antigravity_reports_unavailable(self):
        add_source(self.agent, "antigravity", self.root)
        self.assertEqual(collect(self.agent)[0]["status"], "usage_unavailable")

    def test_mail_roundtrip_duplicate_receipt_and_light_only(self):
        self.work(); queue_incremental(self.agent, self.av)
        p = self.queued()[0]
        self.assertEqual(receive(self.hub, self.hv, p, "agent@example.test")["added"], 2)
        self.assertTrue(receive(self.hub, self.hv, p, "agent@example.test")["duplicate"])
        self.assertEqual(len(self.hub.facts("work")), 1)
        ack = self.queued(self.hub)[0]
        receive(self.agent, self.av, ack, RECIPIENT)
        with self.agent.connect() as c: self.assertEqual(c.execute("SELECT status FROM batches").fetchone()[0], "verified")
        self.assertEqual(len(self.queued()), 1)  # no ACK of ACK

    def test_bad_signature_wrong_sender_and_revocation(self):
        self.work(); queue_incremental(self.agent, self.av); p = self.queued()[0]
        bad = copy.deepcopy(p); bad["payload"]["events"][0]["body"]["result"] = "forged"
        with self.assertRaises(ValueError): receive(self.hub, self.hv, bad, "agent@example.test")
        with self.assertRaises(ValueError): receive(self.hub, self.hv, p, "other@example.test")
        remote = peers(self.hub)[0]; remote["enabled"] = False; save_peer(self.hub, remote)
        with self.assertRaises(ValueError): receive(self.hub, self.hv, p, "agent@example.test")
        self.assertEqual(self.hub.facts(), [])

    def test_multiple_devices_separate_keys(self):
        other = Store(self.root / "other"); other.init("第二设备"); ov = MemoryVault()
        e = enroll(self.hub, self.hv, other.config()["device_id"], "other@example.test", "第二设备"); import_enrollment(other, ov, e)
        self.assertEqual(len(peers(self.hub)), 2)
        p = packet(other, ov, self.hub.config()["device_id"], "registration")
        receive(self.hub, self.hv, p, "other@example.test")
        with self.assertRaises(ValueError): receive(self.hub, self.hv, p, "agent@example.test")

    def test_mail_contains_no_detailed_actions_or_credentials(self):
        self.mail_config(); self.work(actions=["PRIVATE-FULL-DETAIL"])
        queue_incremental(self.agent, self.av)
        msg = mail_message(self.agent, self.queued()[0])
        decoded = b"".join(p.get_payload(decode=True) or b"" for p in msg.walk())
        self.assertNotIn(b"PRIVATE-FULL-DETAIL", decoded); self.assertNotIn(b"fixture-password", decoded)
        self.assertEqual(msg["To"], RECIPIENT)
        self.assertEqual({p.get_filename() for p in msg.iter_attachments()}, {"pw-ai-usage.signed.json", "records.jsonl", "worklog-light.md"})

    def test_smtp_failure_retry_and_application_ack_state(self):
        self.mail_config(); self.work(); queue_incremental(self.agent, self.av)
        at = datetime(2026, 12, 8, tzinfo=timezone.utc)
        def fail(*args, **kwargs): raise OSError("offline secret should not leak")
        self.assertEqual(send_pending(self.agent, self.av, smtp_factory=fail, at=at), 0)
        class SMTP:
            calls = 0
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def login(self, *a): pass
            def send_message(self, msg): SMTP.calls += 1
        send_pending(self.agent, self.av, smtp_factory=SMTP, at=at + timedelta(minutes=29)); self.assertEqual(SMTP.calls, 0)
        send_pending(self.agent, self.av, smtp_factory=SMTP, at=at + timedelta(minutes=30)); self.assertEqual(SMTP.calls, 1)
        with self.agent.connect() as c:
            r = c.execute("SELECT status,error FROM batches").fetchone(); self.assertEqual(r[0], "sent"); self.assertEqual(r[1], "")

    def test_schedule_slots_no_double_timezone_trigger_and_catchup(self):
        cfg = self.agent.config()
        self.assertEqual(due_slot(cfg, datetime.fromisoformat("2026-12-08T16:29:00+08:00")).astimezone(timezone.utc).hour, 1)
        self.assertEqual(due_slot(cfg, datetime.fromisoformat("2026-12-08T16:30:00+08:00")).isoformat(), "2026-12-08T08:30:00+00:00")
        self.mail_config(); self.work()
        args = {"collect_fn": lambda s: [], "fetch_fn": lambda *a: {}, "send_fn": lambda *a, **kw: 0}
        t = datetime.fromisoformat("2026-12-08T09:01:00+08:00")
        a = tick(self.agent, self.av, t, **args); b = tick(self.agent, self.av, t.astimezone(timezone.utc), **args)
        self.assertEqual(a["queued"], 1); self.assertEqual(b["queued"], 0)
        self.work("late"); later = tick(self.agent, self.av, t + timedelta(days=7), **args)
        self.assertEqual(later["queued"], 1)
        self.assertEqual(sum(sum(e["kind"] == "work" for e in v["payload"]["events"]) for v in self.queued()), 2)

    def test_pause_no_collection_or_email(self):
        cfg = self.agent.config(); cfg["enabled"] = False; self.agent.set("config", cfg)
        with patch("pw_usage_monitor.runtime.collect", side_effect=AssertionError):
            self.assertEqual(tick(self.agent, self.av), {"status": "paused"})

    def test_skill_preview_preserves_original_rules_and_backup(self):
        home = self.root / "user"; original = home / ".codex/AGENTS.md"; original.parent.mkdir(parents=True); original.write_text("原规则\n", encoding="utf-8")
        preview = integrate(self.agent, "codex", user_home=home, with_rules=True)
        self.assertFalse(preview["applied"]); self.assertEqual(original.read_text(encoding="utf-8"), "原规则\n")
        integrate(self.agent, "codex", apply=True, user_home=home, with_rules=True)
        text = original.read_text(encoding="utf-8"); self.assertTrue(text.startswith("原规则\n"))
        integrate(self.agent, "codex", apply=True, user_home=home, with_rules=True)
        self.assertEqual(original.read_text(encoding="utf-8").count("<!-- pw-ai-usage-monitor:start -->"), 1)
        self.assertTrue(list((self.agent.root / "integration-backups").rglob("manifest.json")))

    def test_scheduler_paths_with_spaces_and_login_scope(self):
        label, content = specification(self.root / "space folder", "darwin")
        spec = plistlib.loads(content.encode()); self.assertEqual(spec["StartInterval"], 300)
        self.assertIn(str(self.root / "space folder"), spec["ProgramArguments"])
        _, windows = specification(self.root / "space folder", "win32")
        self.assertIn("InteractiveToken", windows); self.assertIn("PT5M", windows)
        self.assertNotIn("HighestAvailable", windows)

    def test_invalid_schedule_and_recipient_rejected(self):
        with self.assertRaises(ValueError): change_schedule(self.agent, ["09:00", "09:00"])
        with self.assertRaises(ValueError): configure_mail(self.hub, self.hv, {"address": "wrong@example.test", "smtp_host": "smtp.example.test", "imap_host": "imap.example.test"}, "test")

if __name__ == "__main__": unittest.main()
