import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pw_usage_monitor.core import Store, encoded, write_work
from pw_usage_monitor.activity import configure, observe, entries, export_activity, submissions
from pw_usage_monitor.runtime import tick
from pw_usage_monitor.secrets import MemoryVault

class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.home = self.root/'codex'; (self.home/'sessions').mkdir(parents=True)
        self.store = Store(self.root/'monitor'); self.store.init('fixture')
        self.store.set('record_only', True)
        configure(self.store, self.home, '2026-12-09T00:00:00Z')
        self.path = self.home/'sessions/rollout-s1.jsonl'
    def row(self, typ, payload, at='2026-12-09T01:00:00Z'): return {'type':typ,'payload':payload,'timestamp':at}
    def log(self, rows, partial=False): self.path.write_text('\n'.join(encoded(x) for x in rows)+('' if partial else '\n'),encoding='utf-8')
    def started(self, turn='t1', at='2026-12-09T01:00:00Z'):
        return [self.row('session_meta',{'id':'s1','cwd':'fixture/project'}), self.row('event_msg',{'type':'task_started','turn_id':turn},at)]
    def finish(self, turn='t1', at='2026-12-09T01:01:00Z'):
        return self.row('event_msg',{'type':'task_complete','turn_id':turn,'last_agent_message':'可见答复'},at)
    def record(self, **updates):
        value={'id':'r1','work_id':'w1','tool':'codex','project':'fixture','title':'测试','stage':'progress','session_id':'s1','turn_id':'t1','summary':'做了核查','result':'发现问题','verification':'未验证','next_action':'继续核对'}
        value.update(updates);return value
    def test_each_turn_needs_its_own_record(self):
        self.log(self.started()+[self.finish(),self.row('event_msg',{'type':'task_started','turn_id':'t2'},'2026-12-09T02:00:00Z'),self.finish('t2','2026-12-09T02:01:00Z')])
        write_work(self.store,self.record());observe(self.store)
        self.assertEqual([x['record_status'] for x in entries(self.store)],['已记录','待补详细记录'])
    def test_no_internal_reasoning_or_tool_output_in_activity(self):
        rows=self.started()+[self.row('response_item',{'type':'message','role':'assistant','phase':'analysis','content':[{'type':'output_text','text':'INTERNAL_ONLY'}]}), self.row('response_item',{'type':'function_call_output','call_id':'x','output':'PRIVATE_TOOL_OUTPUT'}),self.finish()]
        self.log(rows);observe(self.store);export_activity(self.store)
        text=(self.store.root/'记录查看/逐轮记录.jsonl').read_text()
        self.assertNotIn('INTERNAL_ONLY',text);self.assertNotIn('PRIVATE_TOOL_OUTPUT',text);self.assertIn('可见答复',text)
    def test_epoch_timestamp_formats(self):
        rows=self.started();rows[1]['payload']['started_at']=1796778000
        end=self.finish();end['payload']['completed_at']=1796778060000;rows.append(end)
        self.log(rows);observe(self.store);export_activity(self.store)
        self.assertIn('+00:00',entries(self.store)[0]['started_at'])
    def test_failed_literal_submission_recovered_once_with_original_time(self):
        raw=self.record();raw.pop('session_id');raw.pop('turn_id')
        cmd="'/test/pw-ai-usage-monitor' append --input - <<'JSON'\n"+json.dumps(raw,ensure_ascii=False)+"\nJSON\n"
        args='text(await tools.exec_command({cmd:'+json.dumps(cmd)+'}));'
        rows=self.started()+[self.row('response_item',{'type':'function_call','name':'exec','call_id':'c1','arguments':args}),self.row('response_item',{'type':'function_call_output','call_id':'c1','output':"[Errno 1] Operation not permitted: '~/Library/Application Support/Pw-Ai Usage Monitor/local-collector'"}),self.finish()]
        self.log(rows);r=observe(self.store);observe(self.store)
        self.assertEqual(r['recovered_submissions'],1);self.assertEqual(len(self.store.facts('work')),1)
        v=self.store.facts('work')[0]['body'];self.assertEqual(v['turn_id'],'t1');self.assertEqual(v['at'],'2026-12-09T01:00:00Z');self.assertEqual(v['provenance'],'recovered_agent_submission')
    def test_success_or_ordinary_text_is_not_recovered(self):
        raw=self.record();cmd="'/test/pw-ai-usage-monitor' append --input - <<'JSON'\n"+encoded(raw)+"\nJSON\n"
        self.log(self.started()+[self.row('response_item',{'type':'function_call','name':'exec','call_id':'c1','arguments':cmd}),self.row('response_item',{'type':'function_call_output','call_id':'c1','output':'document mentions permission but no actual failure'}),self.finish()])
        observe(self.store);self.assertEqual(self.store.facts('work'),[])
    def test_literal_parser_never_executes_python(self):
        sentinel=self.root/'should-not-exist'
        cmd="python3 - <<'PY'\nimport subprocess\nrecord="+repr(self.record())+"\nopen("+repr(str(sentinel))+",'w').write('bad')\nsubprocess.run(['/test/pw-ai-usage-monitor','append','--input','-'])\nPY\n"
        self.assertEqual(len(submissions(cmd)),1);self.assertFalse(sentinel.exists())
    def test_partial_tail_is_retried_and_repetition_is_deduped(self):
        self.log(self.started()+[self.finish()],partial=True);observe(self.store)
        self.assertEqual(entries(self.store)[0]['state'],'running')
        with self.path.open('a') as f:f.write('\n')
        observe(self.store);r=observe(self.store)
        self.assertEqual(entries(self.store)[0]['state'],'completed');self.assertEqual(r['activities_updated'],0);self.assertEqual(len(entries(self.store)),1)
    def test_source_error_visible_and_no_coverage_claim(self):
        self.path.write_text('{bad}\n');r=observe(self.store)
        self.assertEqual(len(r['issues']),1)
        self.assertFalse(entries(self.store));export_activity(self.store)
        self.assertIn('采集异常',(self.store.root/'记录查看/00_记录总览.md').read_text())
    def test_begin_and_incomplete_fields_do_not_pass(self):
        self.log(self.started()+[self.finish()]);write_work(self.store,self.record(stage='begin'));observe(self.store)
        self.assertEqual(entries(self.store)[0]['record_status'],'待补详细记录')
        v=self.record(id='r2');v.pop('verification');write_work(self.store,v)
        self.assertEqual(entries(self.store)[0]['record_status'],'记录待完善')
    def test_record_only_tick_never_calls_mail(self):
        self.log(self.started()+[self.finish()])
        def forbidden(*a,**kw):raise AssertionError('mail must not be called')
        r=tick(self.store,MemoryVault(),fetch_fn=forbidden,send_fn=forbidden)
        self.assertFalse(r['mail_attempted']);self.assertEqual(r['activity']['activities_updated'],1)
    def test_current_context_and_idempotent_retry_after_new_turn(self):
        self.log(self.started());raw=self.record();raw.pop('session_id');raw.pop('turn_id')
        with patch.dict(os.environ,{'CODEX_THREAD_ID':'s1'}):
            a=write_work(self.store,raw)
            self.log(self.started('t2'));b=write_work(self.store,raw)
        self.assertEqual(a,b);self.assertEqual(a['session_id'],'s1');self.assertEqual(a['turn_id'],'t1')
    def test_before_enrollment_and_external_symlink_excluded(self):
        self.log(self.started('old','2026-12-08T01:00:00Z')+[self.finish('old','2026-12-08T01:01:00Z')])
        outside=self.root/'outside.jsonl';outside.write_text(encoded(self.finish())+'\n')
        (self.home/'sessions/link.jsonl').symlink_to(outside)
        observe(self.store);self.assertEqual(entries(self.store),[])

    def test_structured_verification_and_risks_preserved(self):
        raw=self.record(verification={"software":"通过","human":"未验收"},risks=["风险一","风险二"])
        a=write_work(self.store,raw);b=write_work(self.store,raw)
        self.assertEqual(a,b);self.assertIn('未验收',a['verification']);self.assertIn('风险二',a['risks'])
    def test_same_usage_from_registered_and_automatic_source_not_duplicated(self):
        from pw_usage_monitor.collectors import add_source, collect
        rows=self.started()+[self.row('token_usage_record',{'session_id':'s1','response_id':'resp1','turn_id':'t1','usage':{'input_tokens':10,'output_tokens':2,'total_tokens':12}}),self.finish()]
        self.log(rows);add_source(self.store,'codex',self.path,project='明确项目');collect(self.store)
        r=observe(self.store)
        self.assertEqual(r['issues'],[]);self.assertEqual(len(self.store.facts('usage')),1);self.assertEqual(len(entries(self.store)),1)
        self.assertEqual(self.store.facts('usage')[0]['body']['project'],'明确项目')

    def test_large_compaction_does_not_hide_later_work(self):
        from pw_usage_monitor.collectors import codex
        rows=self.started()+[self.row('compacted',{'replacement_history':'x'*(33*1024*1024)}),self.finish()]
        self.log(rows);r=observe(self.store)
        self.assertEqual(r['issues'],[]);self.assertEqual(entries(self.store)[0]['state'],'completed')
        events,_=codex(self.path,{'id':'test'},'fixture');self.assertEqual(events,[])

    def test_failed_changed_submission_becomes_correction_not_overwrite(self):
        rows=self.started()
        for n,result in enumerate(['第一版结果','补充结果']):
            raw=self.record(result=result)
            cmd="'/test/pw-ai-usage-monitor' append --input - <<'JSON'\n"+encoded(raw)+"\nJSON\n"
            rows += [self.row('response_item',{'type':'function_call','name':'exec','call_id':str(n),'arguments':cmd}), self.row('response_item',{'type':'function_call_output','call_id':str(n),'output':"[Errno 1] Operation not permitted: '~/Pw-Ai Usage Monitor'"})]
        self.log(rows+[self.finish()]);r=observe(self.store)
        self.assertEqual(r['issues'],[]);records=self.store.facts('work');self.assertEqual(len(records),2)
        self.assertEqual(records[0]['body']['result'],'第一版结果');self.assertEqual(records[1]['body']['revision_of'],'r1')

    def test_record_only_blocks_direct_transport_before_credentials(self):
        from pw_usage_monitor.transport import send_pending, fetch_mail
        class ForbiddenVault:
            def get(self, *args): raise AssertionError('credentials must not be read')
        def forbidden(*args, **kwargs): raise AssertionError('network must not be opened')
        with self.assertRaisesRegex(ValueError, '只记录模式'):
            send_pending(self.store, ForbiddenVault(), smtp_factory=forbidden)
        with self.assertRaisesRegex(ValueError, '只记录模式'):
            fetch_mail(self.store, ForbiddenVault(), imap_factory=forbidden)

    def test_long_round_context_not_lost_before_tail(self):
        raw=self.record();raw.pop('session_id');raw.pop('turn_id')
        self.log(self.started()+[self.row('response_item',{'type':'function_call_output','output':'x'*(2*1024*1024)})])
        with patch.dict(os.environ, {'CODEX_THREAD_ID':'s1'}):
            value=write_work(self.store,raw)
        self.assertEqual(value['turn_id'],'t1')

    def test_platform_guardian_is_not_user_work_or_usage(self):
        from pw_usage_monitor.collectors import collect, add_source, effective_usage, coverage
        rows=self.started();rows[0]['payload']['source']={'subagent':{'other':'guardian'}}
        rows += [self.row('token_usage_record',{'session_id':'s1','response_id':'r','usage':{'input_tokens':10,'output_tokens':2}}),self.finish()]
        self.log(rows)
        add_source(self.store,'codex',self.path);collect(self.store)
        self.assertEqual(len(effective_usage(self.store)),1)
        observe(self.store)
        self.assertEqual(entries(self.store)[0]['source_kind'],'system_review')
        self.assertEqual(effective_usage(self.store),[])
        self.assertEqual(coverage(self.store)['missing_worklogs'],[])
        self.assertEqual(len(self.store.facts('usage')),1)  # original evidence preserved

    def test_failed_recovery_issue_is_retried_not_hidden_by_cache(self):
        raw=self.record();raw['unsupported_field']='invalid'
        cmd="'/test/pw-ai-usage-monitor' append --input - <<'JSON'\n"+encoded(raw)+"\nJSON\n"
        self.log(self.started()+[self.row('response_item',{'type':'function_call','name':'exec','call_id':'c','arguments':cmd}),self.row('response_item',{'type':'function_call_output','call_id':'c','output':"[Errno 1] Operation not permitted: 'Pw-Ai Usage Monitor'"}),self.finish()])
        self.assertTrue(observe(self.store)['issues'])
        self.assertTrue(observe(self.store)['issues'])

    def test_background_launcher_does_not_open_desktop_working_directory(self):
        import plistlib
        from pw_usage_monitor.scheduler import specification
        root=self.root/'Desktop/Pw-Ai Usage Monitor'
        _, text=specification(root,'darwin'); cfg=plistlib.loads(text.encode())
        self.assertNotEqual(cfg['WorkingDirectory'],str(root))
        self.assertNotIn(str(root),cfg['StandardOutPath'])
        self.assertIn(str(root),cfg['ProgramArguments'])

    def test_successful_legacy_recorder_linked_only_to_original_turn(self):
        raw=self.record();raw.pop('session_id');raw.pop('turn_id')
        with patch.dict(os.environ, {'CODEX_THREAD_ID':''}):
            write_work(self.store,raw,observed_at='2026-12-09T01:00:30Z')
        cmd="'/test/pw-ai-usage-monitor' append --input - <<'JSON'\n"+encoded(raw)+"\nJSON\n"
        rows=self.started()
        for turn,when in [('t1','2026-12-09T01:00:40Z'),('t2','2026-12-09T02:00:40Z')]:
            if turn=='t2': rows.append(self.row('event_msg',{'type':'task_started','turn_id':turn},'2026-12-09T02:00:00Z'))
            rows.extend([self.row('response_item',{'type':'function_call','name':'exec','call_id':turn,'arguments':cmd},when), self.row('response_item',{'type':'function_call_output','call_id':turn,'output':encoded({'recorded':True,'id':'r1'})},when),self.finish(turn,when)])
        self.log(rows);observe(self.store)
        self.assertEqual([x['record_status'] for x in entries(self.store)],['已记录','待补详细记录'])
        self.assertNotIn('session_id', self.store.facts('work')[0]['body'])
