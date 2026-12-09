import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from pw_usage_monitor.core import Store
from pw_usage_monitor.secrets import MemoryVault
from pw_usage_monitor.setup import make_server

@unittest.skipUnless(os.environ.get("PW_RUN_HTTP_TESTS") == "1", "显式开启回环HTTP测试")
class SetupHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name))
        self.server, self.token = make_server(self.store, MemoryVault(), 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.temp.cleanup()

    def request(self, action, data, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        conn.request("POST", "/api/" + action, json.dumps(data), headers or {"Content-Type": "application/json", "X-Setup-Token": self.token})
        response = conn.getresponse(); result = response.status, json.loads(response.read()); conn.close(); return result

    def test_missing_token_and_foreign_origin_denied(self):
        payload = {"name": "HTTP测试", "role": "collector"}
        self.assertEqual(self.request("init", payload, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.request("init", payload, {"Content-Type": "application/json", "X-Setup-Token": self.token, "Origin": "https://attacker.invalid"})[0], 403)
        self.assertIsNone(self.store.get("config"))
        self.assertEqual(self.request("init", payload)[0], 200)

    def test_apply_requires_matching_server_side_preview(self):
        self.request("init", {"name": "HTTP测试", "role": "collector"})
        status, result = self.request("integrate", {"tool": "codex", "apply": True})
        self.assertEqual(status, 422); self.assertIn("预览", result["error"])
        self.assertFalse((self.store.root / "integration-backups").exists())

if __name__ == "__main__": unittest.main()
