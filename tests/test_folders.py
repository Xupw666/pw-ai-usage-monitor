import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pw_usage_monitor.core import Store, encoded, write_work, light, export_legacy_journals as export_journals, digest
from pw_usage_monitor.activity import configure, observe, entries, export_activity, current_context
from pw_usage_monitor.folders import context_fields, project_record


class FolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name); self.home = self.root / 'codex'
        (self.home / 'sessions').mkdir(parents=True)
        self.store = Store(self.root / 'monitor'); self.store.init('fixture')
        configure(self.store, self.home, '2026-12-09T00:00:00Z')

    def session(self, sid='s1', folder='/Users/example/项目甲', cwd='/tmp/worktrees/项目甲', turns=('t1',)):
        rows = [{'type': 'session_meta', 'payload': {'id': sid, 'cwd': folder}, 'timestamp': '2026-12-09T00:00:00Z'}]
        for n, tid in enumerate(turns):
            at = f'2026-12-09T0{n+1}:00:00Z'
            rows += [{'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': tid}, 'timestamp': at},
                     {'type': 'turn_context', 'payload': {'turn_id': tid, 'cwd': cwd}, 'timestamp': at},
                     {'type': 'event_msg', 'payload': {'type': 'task_complete', 'turn_id': tid}, 'timestamp': at}]
        path = self.home / 'sessions' / ('rollout-' + sid + '.jsonl')
        path.write_text(''.join(encoded(r) + '\n' for r in rows), encoding='utf-8')
        return path

    def raw(self, **updates):
        value = {'id': 'r1', 'work_id': 'w1', 'tool': 'codex', 'project': '业务标签', 'title': '核对目录',
                 'stage': 'finish', 'summary': '核对', 'result': '通过', 'verification': '软件通过', 'next_action': '无'}
        value.update(updates); return value

    def test_real_metadata_preserves_business_name_and_worktree_separately(self):
        self.session()
        with patch.dict(os.environ, {'CODEX_THREAD_ID': 's1'}):
            body = write_work(self.store, self.raw())
        self.assertEqual(body['project'], '业务标签')
        self.assertEqual(body['project_folder_name'], '项目甲')
        self.assertEqual(body['project_folder_path'], '/Users/example/项目甲')
        self.assertEqual(body['working_directory'], '/tmp/worktrees/项目甲')
        observe(self.store); export_activity(self.store); export_journals(self.store)
        item = entries(self.store)[0]
        self.assertEqual(item['working_directory'], body['working_directory'])
        self.assertEqual(item['project_folder_path'], body['project_folder_path'])
        directory = self.store.root / 'journals' / digest('业务标签')[:16]
        self.assertIn('项目文件夹：项目甲', (directory / 'AI-作业日志.md').read_text())
        self.assertIn('~/项目甲', (directory / '轻量日志.md').read_text())
        self.assertNotIn('/Users/example', (directory / '轻量日志.md').read_text())

    def test_explicit_session_and_turn_do_not_borrow_callers_folder(self):
        self.session('caller', '/one/Caller')
        path = self.session('other', '/two/Other', '/two/old', ('a', 'b'))
        data = path.read_text().replace('"cwd":"/two/old","turn_id":"b"', '"cwd":"/two/new","turn_id":"b"')
        path.write_text(data)
        with patch.dict(os.environ, {'CODEX_THREAD_ID': 'caller'}):
            body = write_work(self.store, self.raw(session_id='other', turn_id='a'))
            unknown = write_work(self.store, self.raw(id='missing', session_id='missing', turn_id='t1'))
        self.assertEqual(body['project_folder_path'], '/two/Other')
        self.assertEqual(body['working_directory'], '/two/old')
        self.assertFalse(unknown['project_folder_path'])

    def test_retry_keeps_original_directory_and_hash(self):
        self.session()
        with patch.dict(os.environ, {'CODEX_THREAD_ID': 's1'}):
            a = write_work(self.store, self.raw())
            self.session(folder='/new/Renamed', turns=('t2',))
            b = write_work(self.store, self.raw())
            c = write_work(self.store, self.raw(id='r2'))
        self.assertEqual(a, b)
        self.assertEqual(c['project_folder_name'], 'Renamed')
        self.assertEqual(self.store.facts('work')[0]['hash'], digest(a))

    def test_historical_export_keeps_original_facts_and_queue(self):
        self.session()
        old = write_work(self.store, self.raw(session_id='s1', turn_id='t1'), context={})
        with self.store.connect() as c:
            c.execute("INSERT INTO batches(id,body,status) VALUES('queued','{}','pending')")
        before = self.store.facts()
        observe(self.store); export_journals(self.store)
        self.assertEqual(before, self.store.facts())
        self.assertNotIn('project_folder_path', old)
        derived = json.loads((self.store.root / 'journals/作业记录.jsonl').read_text())
        self.assertEqual(derived['project_folder_name'], '项目甲')
        self.assertTrue(derived['project_folder_source'].startswith('historical_activity:'))
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT status FROM batches').fetchone()[0], 'pending')

    def test_same_basename_different_roots_and_unlogged_activity_are_indexed(self):
        self.session('s1', '/one/同名'); self.session('s2', '/two/同名')
        observe(self.store); export_activity(self.store); export_journals(self.store)
        index = (self.store.root / 'journals/01_项目文件夹索引.md').read_text()
        self.assertIn('/one/同名', index); self.assertIn('/two/同名', index)
        self.assertEqual(index.count('## 同名'), 2)
        self.assertEqual(index.count('详细记录：0 条'), 2)

    def test_windows_paths_and_home_redaction(self):
        fields = context_fields('C:\\Users\\Alice\\研发项目\\', 'D:\\worktrees\\研发项目')
        self.assertEqual(fields['project_folder_name'], '研发项目')
        self.assertEqual(fields['project_folder_path'], 'C:\\Users\\Alice\\研发项目')
        self.assertEqual(light('work', {**self.raw(), **fields})['project_folder_path'], '~\\研发项目')
        self.assertEqual(context_fields('\\\\server\\share\\项目')['project_folder_name'], '项目')

    def test_missing_metadata_never_uses_recorder_cwd_or_business_label(self):
        self.session(folder=None, cwd=None)
        with patch.dict(os.environ, {'CODEX_THREAD_ID': 's1'}):
            body = write_work(self.store, self.raw())
        self.assertEqual(body['project_folder_source'], 'unavailable')
        self.assertFalse(body['project_folder_name'])
        self.assertFalse(context_fields('relative/project')['project_folder_path'])
        unknown = project_record({**body, 'tool': 'claude'}, [])
        self.assertFalse(unknown['project_folder_path'])

    def test_long_round_and_partial_tail_do_not_lose_folder(self):
        path = self.session()
        with path.open('a') as f:
            f.write(encoded({'type': 'response_item', 'payload': {'output': 'x' * (2 * 1024 * 1024)}}) + '\n')
            f.write('{"type":"turn_context","payload":{"turn_id":"partial"}}')
        with patch.dict(os.environ, {'CODEX_THREAD_ID': 's1'}):
            ctx = current_context(self.store)
        self.assertEqual(ctx['turn_id'], 't1')
        self.assertEqual(ctx['project_folder_name'], '项目甲')

    def test_new_turn_without_cwd_does_not_copy_previous_worktree(self):
        path = self.session()
        with path.open('a') as f:
            f.write(encoded({'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': 't2'}, 'timestamp': '2026-12-09T03:00:00Z'}) + '\n')
        observe(self.store)
        last = entries(self.store)[-1]
        self.assertEqual(last['project_folder_name'], '项目甲')
        self.assertFalse(last['working_directory'])

    def test_agent_cannot_supply_invented_folder_metadata(self):
        with self.assertRaises(ValueError):
            write_work(self.store, self.raw(project_folder_path='/invented'))


if __name__ == '__main__':
    unittest.main()
