import imaplib
import json
import unittest
from unittest.mock import patch
import test_monitor as fixtures
from pw_usage_monitor.core import write_work, encoded
from pw_usage_monitor.collectors import add_source, collect, coverage
from pw_usage_monitor.transport import fetch_mail, queue_incremental, mail_message, receive
from pw_usage_monitor.runtime import tick
from pw_usage_monitor.secrets import CredentialError
from pw_usage_monitor.integration import check_log, integrate

class SharedFixture(unittest.TestCase):
    setUp = fixtures.MonitorTests.setUp
    tearDown = fixtures.MonitorTests.tearDown
    work = fixtures.MonitorTests.work
    queued = fixtures.MonitorTests.queued
    mail_config = fixtures.MonitorTests.mail_config

def imap_for(blob, failure=None, validity=b"v1"):
    class Inbox:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, *a): pass
        def select(self, *a, **kw): return "OK", []
        def response(self, *a): return "OK", [validity]
        def uid(self, cmd, *args):
            if cmd == "search": return "OK", [b"7"]
            if args[1] == "(RFC822.SIZE)":
                return "OK", [b"bad metadata"] if failure == "metadata" else [b"7 (RFC822.SIZE " + str(len(blob)).encode() + b")"]
            if failure == "body": return "NO", []
            return "OK", [(b"7 BODY[]", blob)]
    return Inbox

class BoundaryTests(SharedFixture):
    def test_export_failure_retry_recovers_md_without_duplicate(self):
        with patch("pw_usage_monitor.core.export_journals", side_effect=OSError("fixture")):
            with self.assertRaises(OSError): self.work()
        self.assertEqual(len(self.agent.facts("work")), 1)
        self.work()
        self.assertTrue(list((self.agent.root / "journals").rglob("AI-作业日志.md")))
        self.assertEqual(len(self.agent.facts("work")), 1)

    def test_imap_cursor_retry_duplicate_and_uidvalidity_reset(self):
        self.mail_config(); self.mail_config(self.hub, self.hv)
        self.work(); queue_incremental(self.agent, self.av)
        blob = mail_message(self.agent, self.queued()[0]).as_bytes()
        for failure in ("metadata", "body"):
            fetch_mail(self.hub, self.hv, imap_factory=imap_for(blob, failure))
            self.assertIsNone(self.hub.get("imap_cursor"))
        self.assertEqual(fetch_mail(self.hub, self.hv, imap_factory=imap_for(blob))["added"], 2)
        self.assertEqual(self.hub.get("imap_cursor")["uid"], 7)
        self.assertEqual(fetch_mail(self.hub, self.hv, imap_factory=imap_for(blob, validity=b"v2"))["added"], 0)
        self.assertEqual(len(self.hub.facts("work")), 1)
        with self.hub.connect() as c: self.assertEqual(c.execute("SELECT count(*) FROM received_payloads").fetchone()[0], 1)

    def test_unavailable_keyring_does_not_skip_incoming_uid(self):
        self.mail_config(); self.mail_config(self.hub, self.hv)
        self.work(); queue_incremental(self.agent, self.av)
        blob = mail_message(self.agent, self.queued()[0]).as_bytes()
        original = self.hv.get
        def unavailable(key):
            if key.startswith("peer:"): raise CredentialError("fixture")
            return original(key)
        with patch.object(self.hv, "get", side_effect=unavailable):
            with self.assertRaises(CredentialError): fetch_mail(self.hub, self.hv, imap_factory=imap_for(blob))
        self.assertIsNone(self.hub.get("imap_cursor"))

    def test_imap_auth_failure_is_persisted_and_recoverable(self):
        self.mail_config()
        def failed(*a): raise imaplib.IMAP4.error("fixture-password")
        result = tick(self.agent, self.av, collect_fn=lambda s: [], fetch_fn=failed, send_fn=lambda *a, **kw: 0)
        self.assertIn("收件检查未成功", encoded(result))
        self.assertNotIn("fixture-password", encoded(self.agent.get("last_tick")))

    def test_invalid_attachment_rejected_then_cursor_advances(self):
        self.mail_config(self.hub, self.hv)
        result = fetch_mail(self.hub, self.hv, imap_factory=imap_for(b"From: nobody@example.test\n\ninvalid"))
        self.assertEqual(result["rejected"], 1)
        self.assertTrue(self.hub.get("mail_rejected:7"))
        self.assertEqual(self.hub.get("imap_cursor")["uid"], 7)

    def test_health_detects_unfinished_work_and_is_sent_without_transcript(self):
        source = self.root / "source.jsonl"
        source.write_text(json.dumps({"type": "session_meta", "payload": {"id": "s1"}}) + "\n", encoding="utf-8")
        add_source(self.agent, "codex", source); collect(self.agent)
        self.work(stage="begin")
        self.assertEqual(len(coverage(self.agent)["missing_worklogs"]), 1)
        queue_incremental(self.agent, self.av)
        health = self.queued()[0]["payload"]["events"][0]
        self.assertEqual(health["kind"], "source")
        self.assertEqual(health["body"]["missing_worklog_count"], 1)
        self.assertNotIn(str(source), encoded(health))

    def test_stop_check_detects_unrecorded_next_round(self):
        self.work()
        self.assertEqual(check_log(self.agent, "codex", {"session_id": "s1"})["status"], "recorded")
        self.assertEqual(check_log(self.agent, "codex", {"session_id": "s1"})["status"], "待补")
        self.work("w2")
        self.assertEqual(check_log(self.agent, "codex", {"session_id": "s1"})["status"], "recorded")

    def test_claude_hook_update_preserves_other_hooks(self):
        home = self.root / "user"; path = home / ".claude/settings.json"; path.parent.mkdir(parents=True)
        other = {"hooks": [{"type": "command", "command": "my-existing-check"}]}
        path.write_text(json.dumps({"hooks": {"Stop": [other]}, "theme": "dark"}), encoding="utf-8")
        for _ in range(2): integrate(self.agent, "claude", True, True, home)
        config = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(config["hooks"]["Stop"]), 2)
        self.assertIn(other, config["hooks"]["Stop"])
        self.assertEqual(config["theme"], "dark")

if __name__ == "__main__": unittest.main()
