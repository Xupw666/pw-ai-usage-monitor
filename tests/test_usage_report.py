import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pw_usage_monitor.core import Store, write_work, export_journals, encoded, digest
from pw_usage_monitor.collectors import event
from pw_usage_monitor.usage_report import build, portable, summary_markdown
from pw_usage_monitor.activity import configure, current_context
from pw_usage_monitor.transport import enroll, import_enrollment, queue_incremental, receive, mail_message, configure_mail
from pw_usage_monitor.secrets import MemoryVault


class UsageReportTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root = Path(t.name)
        self.store = Store(self.root / 'agent'); self.store.init('fixture')

    def work(self, work='a', turn='t1', ident=None, stage='finish', at='2026-12-10T01:00:00Z'):
        return write_work(self.store, {'id': ident or work, 'work_id': work, 'tool': 'codex', 'project': '业务项目',
            'title': work, 'stage': stage, 'category': '软件开发', 'session_id': 's1', 'turn_id': turn,
            'summary': '可观察操作', 'result': '结果', 'verification': '软件测试', 'next_action': '无'},
            observed_at=at, context={'project_folder_path': '/Users/example/业务项目'}, export=False)

    def usage(self, rid='r1', turn='t1', at='2026-12-10T00:00:00Z', inp=100, out=10, total=110, accounting='request'):
        e = event('codex', {'id': 'source'}, 's1', rid, at, {'input_tokens': inp,
            'cached_input_tokens': 60 if inp is not None else None, 'output_tokens': out,
            'reasoning_output_tokens': 3, 'total_tokens': total}, 'fixture-model', None, turn,
            self.store.config()['device_id'], accounting)
        self.store.insert('usage', e); return e

    def test_begin_progress_finish_do_not_multiply_and_unknown_not_zero(self):
        self.work(stage='begin'); self.work(ident='a-finish'); self.work('b', 't2')
        self.usage(); self.usage(); report = build(self.store)
        a, b = report['tasks']; self.assertEqual(a['usage']['values']['total_tokens'], 110)
        self.assertEqual(a['usage']['values']['input_total_tokens'], 100)
        self.assertEqual(a['usage']['values']['cache_read_tokens'], 60)
        self.assertEqual(a['days'][0]['share_of_observed_known_tokens_pct'], 100)
        self.assertIsNone(b['usage']['values']['total_tokens'])
        self.assertEqual(report['records']['a']['turn']['values']['total_tokens'], 110)

    def test_multiple_tasks_in_turn_unassigned_and_denominator_preserved(self):
        self.work(); self.work('b'); self.usage()
        r = build(self.store)
        self.assertEqual(r['unassigned']['values']['total_tokens'], 110)
        self.assertEqual(r['allocations'][0]['status'], 'multiple_tasks_in_turn')
        self.assertTrue(all(t['usage']['requests'] == 0 for t in r['tasks']))

    def test_cross_turn_cumulative_and_beijing_cross_day(self):
        self.work(); self.work(ident='a2', turn='t2'); self.usage(at='2026-12-10T15:59:59Z')
        self.usage('r2', 't2', '2026-12-10T16:00:00Z'); self.usage('r3', 'unknown', '2026-12-10T16:00:01Z')
        r = build(self.store); t = r['tasks'][0]
        self.assertEqual(t['usage']['values']['total_tokens'], 220)
        self.assertEqual([d['date'] for d in t['days']], ['2026-12-10', '2026-12-11'])
        self.assertEqual([d['share_of_observed_known_tokens_pct'] for d in t['days']], [100, 50])
        self.assertEqual(r['unassigned']['values']['total_tokens'], 110)

    def test_missing_partial_and_cumulative_not_falsely_assigned(self):
        self.work(); self.usage(); self.usage('partial', inp=None, total=None)
        r = build(self.store); u = r['tasks'][0]['usage']
        self.assertIsNone(u['values']['total_tokens']); self.assertEqual(u['known']['total_tokens'], 110)
        self.assertEqual(u['missing']['total_tokens'], 1)
        self.usage('cumulative', accounting='cumulative_delta', total=999)
        self.assertEqual(build(self.store)['tasks'][0]['usage']['known']['total_tokens'], 110)

    def test_submission_evidence_repairs_stale_turn_without_changing_fact(self):
        r = self.work(turn='old', at='2026-12-10T01:01:00Z'); self.usage(turn='new')
        a = {'id':'activity', 'session_id':'s1', 'turn_id':'new', 'source_kind':'user',
             'started_at':'2026-12-10T01:00:00Z', 'ended_at':'2026-12-10T01:02:00Z', 'submitted_record_ids':[r['id']]}
        with self.store.connect() as c: c.execute('INSERT INTO activities VALUES(?,?)', (a['id'], encoded(a)))
        before = self.store.facts('work')
        self.assertEqual(build(self.store)['tasks'][0]['usage']['values']['total_tokens'], 110)
        self.assertEqual(before, self.store.facts('work'))

    def test_continuation_file_latest_metadata_and_explicit_old_turn(self):
        home = self.root/'codex'; (home/'sessions').mkdir(parents=True)
        configure(self.store, home, '2026-12-09T00:00:00Z')
        for suffix, turn, at in [('s1','old','2026-12-09T00:00:00Z'),('s1_continuation','new','2026-12-10T00:00:00Z')]:
            values = [{'type':'session_meta','timestamp':at,'payload':{'id':'s1','cwd':'/projects/One'}},
                      {'type':'turn_context','timestamp':at,'payload':{'turn_id':turn,'cwd':'/work/'+turn}}]
            (home/'sessions'/('rollout-'+suffix+'.jsonl')).write_text(''.join(encoded(v)+'\n' for v in values))
        self.assertEqual(current_context(self.store, 's1')['turn_id'], 'new')
        self.assertEqual(current_context(self.store, 's1', 'old')['working_directory'], '/work/old')

    def test_unique_observed_interval_repairs_stale_turn_without_guessing(self):
        self.work(turn='old', at='2026-12-10T01:01:00Z'); self.usage(turn='new')
        for tid, start, end in [('old','00:00:00','00:01:00'),('new','01:00:00','01:02:00')]:
            a={'id':tid,'session_id':'s1','turn_id':tid,'source_kind':'user','submitted_record_ids':[],
               'started_at':'2026-12-10T'+start+'Z','ended_at':'2026-12-10T'+end+'Z'}
            with self.store.connect() as c:c.execute('INSERT INTO activities VALUES(?,?)',(tid,encoded(a)))
        self.assertEqual(build(self.store)['tasks'][0]['usage']['values']['total_tokens'],110)

    def test_cumulative_only_remains_unassigned(self):
        self.work(); self.usage(accounting='cumulative_delta', total=999)
        r=build(self.store)
        self.assertEqual(r['unassigned']['values']['total_tokens'],999)
        self.assertEqual(r['tasks'][0]['usage']['requests'],0)
        self.assertEqual(r['allocations'][0]['status'],'cumulative_scope_unknown')

    def test_system_review_exclusion_and_latest_request_snapshot(self):
        self.work(); self.usage(); self.usage(total=130, out=30)
        self.assertEqual(build(self.store)['tasks'][0]['usage']['values']['total_tokens'],130)
        self.store.set('excluded_usage_sessions',['s1'])
        self.assertFalse(build(self.store)['allocations'])

    def test_md_and_jsonl_projection_keep_original_facts(self):
        self.work(); self.usage(); before = self.store.facts()
        export_journals(self.store)
        from pw_usage_monitor.core import export_legacy_journals
        export_legacy_journals(self.store)
        folder = self.store.root/'journals'/digest('业务项目')[:16]
        for name in ['AI-作业日志.md', '轻量日志.md']:
            text = (folder/name).read_text(); self.assertIn('本轮Token', text); self.assertIn('合计 110', text)
        self.assertNotIn('/Users/example', (folder/'轻量日志.md').read_text())
        self.assertEqual(before, self.store.facts())
        exported = json.loads((self.store.root/'journals/作业记录.jsonl').read_text().splitlines()[0])
        self.assertEqual(exported['usage_summary']['task']['usage']['values']['total_tokens'], 110)

    def test_signed_offline_packet_and_late_usage_snapshot_without_source_files(self):
        hub = Store(self.root/'hub'); hub.init('receiver', 'hub'); hv, av = MemoryVault(), MemoryVault()
        enrollment = enroll(hub, hv, self.store.config()['device_id'], 'agent@example.test', 'fixture')
        import_enrollment(self.store, av, enrollment)
        configure_mail(self.store, av, {'address':'agent@example.test','smtp_host':'smtp.example.test','imap_host':'imap.example.test'}, 'fixture-password')
        self.work(); self.usage(); queue_incremental(self.store, av)
        def packets():
            with self.store.connect() as c:return [json.loads(r[0]) for r in c.execute('SELECT body FROM batches ORDER BY rowid')]
        sent = [p for p in packets() if p['payload']['kind']=='report']
        self.assertTrue(sent)
        for p in sent:
            msg = mail_message(self.store, p)
            md = next(x for x in msg.iter_attachments() if x.get_filename()=='worklog-light.md').get_content()
            if isinstance(md, bytes):md=md.decode()
            self.assertIn('合计 110', md)
            receive(hub, hv, p, 'agent@example.test'); receive(hub, hv, p, 'agent@example.test')
        self.usage('late'); queue_incremental(self.store, av)
        for p in packets():
            if p['payload']['kind']=='report':receive(hub, hv, p, 'agent@example.test')
        self.assertEqual(build(hub)['tasks'][0]['usage']['values']['total_tokens'], 220)
        export_journals(hub)
        self.assertIn('合计 220', (hub.root/'journals/02_任务Token用量.md').read_text())


if __name__ == '__main__': unittest.main()
