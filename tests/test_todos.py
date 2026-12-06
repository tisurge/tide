import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.core.settings import SettingsStore, write_json
from tide.feed.skill_cache import FeedStore, STOCK_CAP
from tide.todos.todo_store import TodoStore, ready_items, FRESH_SECONDS
from tide.todos.todo_generation import fingerprint, apply_events

INTENT = '先把报告草稿保存好，等周末再补上真实实验结果。'
CLOSED = '报告已经补好真实实验结果并发给同事了，这件事完成了。'


def stamp(offset=0):
    return datetime.fromtimestamp(time.time()+offset,timezone.utc).isoformat()


def event(message, status='open', target='', **changes):
    return {'targetId':target, 'subject':'报告补齐真实实验结果', 'title':'补齐报告里的真实实验',
            'summary':'报告草稿已经保存，真实实验结果还没补上。可以接着运行实验，把结果写回已有报告。',
            'nextStep':'在原项目运行一次真实实验。', 'status':status, 'certainty':'confirmed',
            'kind':'intent' if status=='open' else 'resolved', 'condition':'', 'notBefore':'',
            'evidence':[{'messageId':message['id'],'quote':message['text']}], **changes}


class TodoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.store=TodoStore(self.root/'state',self.root/'settings')
        SettingsStore(self.root/'settings').set('defaults.language','zh-CN')
        self.feed=FeedStore(self.store.directory,self.store.settings_directory)
        self.request={'project':str(self.root),'history':'project','external':'off','mode':'auto','sources':['Codex']}
        self.launch=lambda _:SimpleNamespace(pid=os.getpid())

    def source(self, sid='a', text=INTENT, offset=-300, **kw):
        return {'id':'session-'+sid,'sessionId':'00000000-0000-0000-0000-000000000001',
                'source':'Codex','title':'报告实验','cwd':str(self.root),'project':self.root.name,
                'updated':stamp(offset),'limited':False,
                'messages':[{'role':'user','text':text,'timestamp':stamp(offset)}],**kw}

    def run_update(self, sources, model):
        collector=SimpleNamespace(details={s['id']:s for s in sources}, files={},
                                  scan=lambda _: {'providers':[{'errors':0}]})
        job=self.store.refresh(self.request,launch=self.launch)
        def shared_model(prompt, schema, stage):
            if stage != 'session-understanding': return model(prompt,schema,stage)
            # Reuse task-state fixtures through the shared understanding protocol.
            payload=json.loads(prompt.split('\n')[-1]); rows=[]
            for chunk in payload['chunks']:
                messages=[{**m,'id':m['messageId']} for m in [*chunk['before'],*chunk['messages']]]
                legacy={'messages':messages,'existing':list(self.store.state().get('todos',{}).values())}
                raw,_=model('fixture\n'+json.dumps(legacy,ensure_ascii=False),schema,'todo-extract')
                observations=[]
                for e in raw['events']:
                    observations.append({'kind':'completed' if e['status']=='done' else 'goal',
                        'subject':e['subject'],'text':e['summary'],'keywords':[],'level':'unknown',
                        'evidence':e['evidence'],'action':{'recommendable':e.get('recommendable',True), **{k:e[k] for k in
                        ('subject','title','summary','nextStep','status','certainty','condition','notBefore')}}})
                rows.append({'chunkId':chunk['chunkId'],'observations':observations})
            return {'chunks':rows},'fake'
        self.store.run_job(job['id'],model=shared_model,collector=collector)
        return self.store.listing(self.request,True)

    @staticmethod
    def model(prompt,schema,stage):
        payload=json.loads(prompt.split('\n')[-1]); message=payload['messages'][-1]
        target=payload['existing'][0]['id'] if payload['existing'] else ''
        return {'events':[event(message,'done' if '完成了' in message['text'] else 'open',target)]},'fake'

    def test_empty_exclusions_cannot_hide_confirmed_work_via_model_flag(self):
        def model(prompt, schema, stage):
            payload=json.loads(prompt.split('\n')[-1])
            return {'events':[event(payload['messages'][-1],recommendable=False)]},'fake'
        self.run_update([self.source()], model)
        item=next(iter(self.store.state()['todos'].values()))
        self.assertFalse(item['recommendationSuppressed'])
        self.assertEqual(item['status'],'open')
        self.assertEqual(len(ready_items(self.store.state(),self.store.scope(self.request),time.time(),self.request)),1)

    def test_model_can_copy_message_id_without_conflicting_identifiers(self):
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            m = payload['messages'][-1]
            self.assertEqual(m['id'], m['messageId'])
            e = event(m)
            e['evidence'][0]['messageId'] = m['messageId']
            return {'events': [e]}, 'fake'
        self.assertEqual(len(self.run_update([self.source()], model)['items']), 1)

    def test_timeout_defers_chunk_without_repeating_the_call(self):
        from tide.core.providers import CallTimeout
        seen=[]
        def model(*args,**kwargs):
            seen.append(1)
            raise CallTimeout('Codex call exceeded 180 seconds.')
        source=self.source()
        first=self.run_update([source],model)
        self.assertEqual(first['refresh']['status'],'partial')
        self.assertEqual(first['refresh']['calls'],1)
        self.assertEqual(first['coverage']['pending'],1)
        second=self.run_update([source],model)
        self.assertEqual(second['refresh']['calls'],0)
        self.assertEqual(len(seen),1)
        self.assertFalse(second['items'])

    def seed_todo(self):
        return self.run_update([self.source()],self.model)['items'][0]

    def seed_cards(self,n=10):
        state=self.store.state(); now=time.time()
        state['cards']=[{'id':'idea-'+f'{i:024x}', 'title':'fixture-'+hashlib.sha256(str(i).encode()).hexdigest()[:16], 'presentation':f'完整内容{i}',
                         'createdAt':stamp(),'cacheScope':self.feed.scope(self.request),'validUntil':now+3600,
                         'category':str(i),'externalReferences':[], 'references':[{'session_id':'fixture'}], 'contextDependencies':{'fixture':None}} for i in range(n)]
        self.store.save(state)

    def test_english_delivery_handoff_preserves_canonical_todo_and_completion(self):
        from tide.app.application import Application
        from tide.todos.todo_views import key
        item=self.seed_todo()
        request={**self.request,'language':'en','types':['todo']}
        state=self.store.state()
        state['todos'][item['id']]['views']={key(request):{
            'version':item['version'],'matches':True,'title':'Finish the experiment report',
            'summary':'The report still needs a final check.','nextStep':'Check the measurements.',
            'presentation':'Finish the experiment report. Check the measurements.'}}
        self.store.save(state)
        app=Application(self.store.settings_directory,self.store.directory)
        delivery=app.recommend(request,refill=False)
        self.assertEqual(delivery['cards'][0]['id'],item['id'])
        self.assertEqual(app.get(item['id'])['title'],'Finish the experiment report')
        self.assertEqual(self.store.get(item['id'])['title'],item['title'])
        handoff=app.handoff(item['id'])
        self.assertIn('Respond in clear English',handoff['prompt'])
        self.assertEqual(handoff['path'],item['project'])
        app.feedback(item['id'],'done')
        with self.assertRaises(ValueError):app.start(item['id'])

    def test_cross_session_completion_closes_original_identity(self):
        result=self.run_update([self.source(),self.source('b',CLOSED,-150)],self.model)
        self.assertEqual(len(result['items']),1)
        item=result['items'][0]
        self.assertEqual(item['status'],'done')
        self.assertEqual(len(item['sources']),2)
        self.assertEqual(ready_items(self.store.state(),self.store.scope(self.request),time.time()),[])

    def test_unchanged_sessions_skip_model_and_append_uses_existing_item(self):
        source=self.source(); result=self.run_update([source],self.model); original=result['items'][0]['id']
        no_model=lambda *a,**kw:self.fail('unchanged session called model')
        result=self.run_update([source],no_model)
        self.assertEqual(result['refresh']['calls'],0)
        source['messages'].append({'role':'user','text':CLOSED,'timestamp':stamp(-10)})
        result=self.run_update([source],self.model)
        self.assertEqual(result['items'][0]['id'],original)
        self.assertEqual(result['items'][0]['status'],'done')

    def test_long_session_resumes_cursor_and_hides_until_reconciled(self):
        source=self.source()
        source['messages']=[{'role':'user','text':('继续做报告'+str(i))*20,'timestamp':stamp(-100+i)} for i in range(5)]
        with patch('tide.sessions.session_context.CHUNK_CHARS',100),patch('tide.sessions.session_context.CALL_CHARS',400),patch('tide.todos.todo_generation.MAX_CALLS',1):
            result=self.run_update([source],self.model)
        self.assertEqual(result['refresh']['status'],'partial')
        self.assertEqual(result['coverage']['pending'],1)
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))
        # Re-run with a valid bounded quote and finish remaining chunks.
        def extract(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]); m=payload['messages'][-1]
            e=event(m,target=payload['existing'][0]['id'] if payload['existing'] else '')
            e['evidence'][0]['quote']=m['text'][:100]
            return {'events':[e]},'fake'
        result=self.run_update([source],extract)
        self.assertEqual(result['refresh']['status'],'completed')

    def test_fake_evidence_does_not_advance_cursor(self):
        def bad(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]); e=event(payload['messages'][0])
            e['evidence'][0]['quote']='这句原话在会话里根本没有出现过。'
            return {'events':[e]},'fake'
        result=self.run_update([self.source()],bad)
        self.assertEqual(result['refresh']['status'],'partial')
        self.assertFalse(result['items'])
        self.assertFalse(self.store.state()['todoScans'][self.store.scope(self.request)]['session-a']['complete'])

    def test_unrelated_rejected_observation_keeps_valid_sibling_todo_ready(self):
        source = self.source()
        source['messages'].append({'role': 'user', 'text': '顺便把另一个归档脚本也整理一下，但还没开始做。', 'timestamp': stamp(-120)})
        def mixed(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            m0, m1 = payload['messages'][0], payload['messages'][1]
            good = event(m0)
            bad_sibling = {**event(m1), 'subject': '坏引用任务', 'notBefore': 'not-an-iso-timestamp'}
            return {'events': [good, bad_sibling]}, 'fake'
        res = self.run_update([source], mixed)
        self.assertEqual(res['refresh']['accepted'], 1)
        self.assertEqual(res['refresh']['rejected'], 1)
        ready = ready_items(self.store.state(), self.store.scope(self.request), time.time())
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]['subject'], '报告补齐真实实验结果')

    def test_assistant_suggestion_is_not_user_intent(self):
        source=self.source(); source['messages'][0]['role']='assistant'
        result=self.run_update([source],self.model)
        self.assertFalse(result['items'])

    def test_truncated_source_is_possible_not_ready(self):
        result=self.run_update([self.source(limited=True)],self.model)
        self.assertEqual(result['items'][0]['certainty'],'possible')
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))

    def test_five_cards_max_one_todo_no_foreground_inference(self):
        item=self.seed_todo(); self.seed_cards()
        with patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('scan')),patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('model')):
            first=self.feed.show(self.request,request_id='one',refill=False)
            retry=self.feed.show(self.request,request_id='one',refill=False)
            following=self.feed.show(self.request,refill=False)
        self.assertEqual(len(first['cards']),5)
        self.assertEqual(first['cards'],retry['cards'])
        self.assertEqual(sum(c.get('kind')=='todo' for c in first['cards']),1)
        self.assertFalse(any(c.get('kind')=='todo' for c in following['cards']))
        self.assertEqual(self.store.get(item['id'])['status'],'open')
        self.assertNotIn(item['id'],first['cards'][-1]['presentation'])
        self.store.feedback(item['id'],'done')
        retry=self.feed.show(self.request,request_id='one',refill=False)
        self.assertEqual(len(retry['cards']),4)

    def test_display_retry_removes_closed_todo_and_rebuilds_choices(self):
        from tide.app.skill_display import display_result
        item=self.seed_todo(); self.seed_cards()
        original=display_result(self.feed.show(self.request,request_id='display',refill=False))
        self.assertEqual(len(original['choices']),5)
        self.assertEqual(original['choices'][-1],{'number':5,'id':item['id'],'action':'start'})
        self.assertIn('> 5 · 待办事项',original['display'])
        self.assertIn(f"### {item['title']}",original['display'])
        self.store.feedback(item['id'],'done')
        retry=display_result(self.feed.show(self.request,request_id='display',refill=False))
        self.assertEqual(len(retry['choices']),4)
        self.assertNotIn(item['title'],retry['display'])
        self.assertNotIn(item['id'],str(retry))
        self.assertEqual(len(self.store.state()['exposures']),4)

    def test_feedback_snooze_stale_and_resume_original_workspace(self):
        item=self.seed_todo()
        result=self.store.start(item['id'])
        self.assertEqual(result['workspace'],str(self.root))
        self.assertFalse((self.store.directory/'tasks').exists())
        self.store.feedback(item['id'],'later',time.time()+3600)
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))
        self.store.feedback(item['id'],'resume')
        self.assertTrue(ready_items(self.store.state(),self.store.scope(self.request),time.time()))
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()+FRESH_SECONDS+1))
        self.store.feedback(item['id'],'cancel')
        with self.assertRaises(ValueError): self.store.start(item['id'])
        # A newly scanned file containing old intent must not override explicit feedback.
        self.run_update([self.source('older',offset=-500)],self.model)
        self.assertEqual(self.store.get(item['id'])['status'],'cancelled')

    def test_changed_scope_and_foreign_target_cannot_reuse_todo(self):
        item=self.seed_todo()
        SettingsStore(self.store.settings_directory).update({'excludedProjects':[str(self.root)]})
        self.assertFalse(self.store.listing(self.request)['items'])
        with self.assertRaises(ValueError): self.store.start(item['id'])

    def test_full_inventory_still_launches_todo_update_single_flight(self):
        self.seed_cards(STOCK_CAP)
        launches=[]
        def launch(j): launches.append(j); return self.launch(j)
        first=self.feed.show(self.request,todo_launch=launch,launch=self.launch)
        second=self.feed.show(self.request,todo_launch=launch,launch=self.launch)
        self.assertEqual(first['refill']['status'],'queued')
        self.assertFalse(first['refill']['refreshOnly'])
        self.assertEqual(first['refill']['id'],second['refill']['id'])
        self.assertEqual(first['todoRefresh']['id'],second['todoRefresh']['id'])
        self.assertEqual(len(launches),1)

    def test_parallel_delivery_does_not_show_same_todo_twice(self):
        self.seed_todo(); self.seed_cards(20)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.feed.show(self.request,refill=False),range(2)))
        self.assertEqual(sum(c.get('kind')=='todo' for r in results for c in r['cards']),1)

    def test_cli_default_five_and_todo_feedback(self):
        item=self.seed_todo(); self.seed_cards()
        entry=Path(__file__).resolve().parents[1]/'skill_cli.py'
        args=[sys.executable,str(entry),'--data-dir',str(self.store.directory),'--settings-dir',str(self.store.settings_directory)]
        result=subprocess.run(args+['show','--project',str(self.root),'--source','Codex','--external','off','--no-refill'],capture_output=True,text=True,check=True)
        self.assertEqual(len(json.loads(result.stdout)['cards']),5)
        result=subprocess.run(args+['feedback',item['id'],'done'],capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(result.stdout)['status'],'done')

    def test_active_session_skips_model_and_invalidates_old_candidate(self):
        source=self.source(); self.run_update([source],self.model)
        source['updated']=stamp()
        result=self.run_update([source],lambda *a,**kw:self.fail('active session analyzed'))
        self.assertEqual(result['coverage']['activeSessionsSkipped'],1)
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))

    def test_backfill_advances_after_recent_window(self):
        sources=[self.source(str(i),offset=-1000+i) for i in range(4)]
        def empty(*a,**kw): return {'events':[]},'fake'
        first=self.run_update(sources,empty)
        self.assertEqual(first['refresh']['calls'],1)
        self.assertEqual(first['coverage']['pending'],0)
        second=self.run_update(sources,empty)
        self.assertEqual(second['refresh']['calls'],0)
        self.assertEqual(second['coverage']['pending'],0)

    def test_read_failure_keeps_records_but_withholds_recommendation(self):
        source=self.source(); self.run_update([source],self.model)
        collector=SimpleNamespace(details={source['id']:source},files={},scan=lambda _: {'providers':[{'errors':1}]})
        job=self.store.refresh(self.request,launch=self.launch)
        self.store.run_job(job['id'],model=lambda *a,**kw:self.fail('unchanged'),collector=collector)
        self.assertEqual(len(self.store.listing(self.request)['items']),1)
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))

    def test_source_changed_during_shared_analysis_does_not_mark_task_current(self):
        source=self.source(); self.run_update([source],self.model)
        source['messages'].append({'role':'user','text':'Please check this report again.','timestamp':stamp(-100)})
        path=self.root/'changing-session.jsonl';path.write_text('before')
        stat=path.stat()
        collector=SimpleNamespace(details={source['id']:source},
            files={source['id']:(path,(stat.st_mtime_ns,stat.st_size))},scan=lambda _: {'providers':[]})
        def changed(prompt,schema,stage):
            path.write_text('changed during analysis')
            return {'chunks':[{'chunkId':c['chunkId'],'observations':[]} for c in json.loads(prompt.split('\n')[-1])['chunks']]},'fake'
        job=self.store.refresh(self.request,launch=self.launch)
        self.store.run_job(job['id'],model=changed,collector=collector)
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))
        self.assertEqual(self.store.listing(self.request)['coverage']['pending'],1)

    def test_waiting_and_unknown_date_do_not_become_actionable_by_timeout(self):
        def waiting(prompt,schema,stage):
            message=json.loads(prompt.split('\n')[-1])['messages'][-1]
            return {'events':[event(message,'snoozed',kind='scheduled',condition='等同事回复')]},'fake'
        item=self.run_update([self.source()],waiting)['items'][0]
        self.assertEqual(item['status'],'waiting')
        self.assertFalse(ready_items(self.store.state(),self.store.scope(self.request),time.time()))

    def test_old_evidence_and_foreign_project_cannot_close_item(self):
        item=self.seed_todo(); state=self.store.state()
        job={'scope':self.store.scope(self.request),'request':self.request}
        source=self.source('old',CLOSED,-1000)
        message={**source['messages'][0],'id':fingerprint(source['messages'][0])}
        accepted,rejected=apply_events(state,job,source,[message],[event(message,'done',item['id'])],time.time())
        self.assertEqual((accepted,rejected),(0,0))
        self.assertEqual(state['todos'][item['id']]['status'],'open')
        source['cwd']=str(self.root/'another-project')
        accepted,rejected=apply_events(state,job,source,[message],[event(message,'done',item['id'])],time.time())
        self.assertEqual((accepted,rejected),(0,1))

    def test_background_launch_failure_preserves_normal_delivery(self):
        self.seed_cards(STOCK_CAP)
        def fail(_): raise OSError('no process')
        result=self.feed.show(self.request,todo_launch=fail,launch=self.launch)
        self.assertEqual(len(result['cards']),5)
        self.assertEqual(result['todoRefresh']['status'],'failed')

    def test_short_acceptance_requires_the_confirmed_proposal(self):
        source=self.source()
        source['messages']=[{'role':'assistant','text':'周末可以把报告中缺少的真实实验补完。','timestamp':stamp(-400)},
                            {'role':'user','text':'可以','timestamp':stamp(-300)}]
        def extract(prompt,schema,stage):
            messages=json.loads(prompt.split('\n')[-1])['messages']; e=event(messages[-1])
            e['evidence'].append({'messageId':messages[0]['id'],'quote':messages[0]['text']})
            return {'events':[e]},'fake'
        result=self.run_update([source],extract)
        self.assertEqual(result['refresh']['status'],'completed')
        self.assertTrue(result['items'][0]['userIntent'])

    def test_ended_session_in_progress_and_explicit_goal_surface_without_cross_session_rejection_wipeout(self):
        good = self.source('good', '先把接口性能基准跑完并整理对比表。', -400)
        bad = self.source('bad', '整理一下部署文档。', -350)

        def mixed_model(prompt, schema, stage):
            messages = json.loads(prompt.split('\n')[-1])['messages']
            m = messages[-1]
            if '性能基准' in m['text']:
                return {'events': [event(m, status='in_progress', certainty='possible', kind='intent')]}, 'fake'
            bad_ev = event(m)
            bad_ev['evidence'][0]['quote'] = '这句原话并不存在于另一条会话中。'
            return {'events': [bad_ev]}, 'fake'

        self.run_update([good, bad], mixed_model)
        ready = ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]['certainty'], 'confirmed')
        self.assertEqual(ready[0]['status'], 'in_progress')

        # Explicit user 'started' feedback suppresses immediate re-surfacing.
        self.store.feedback(ready[0]['id'], 'started')
        self.assertEqual(ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request), [])

    def test_concurrent_streaming_session_in_another_chat_does_not_wipe_verified_todos(self):
        from tide.sessions.session_store import SessionStore
        quiet_path = self.root / 'quiet.jsonl'
        streaming_path = self.root / 'streaming.jsonl'
        quiet_row = {'type': 'session_meta', 'payload': {'id': '00000000-0000-0000-0000-000000000011', 'cwd': str(self.root)}}
        quiet_msg = {'type': 'event_msg', 'timestamp': stamp(-600), 'payload': {'type': 'user_message', 'message': INTENT}}
        quiet_path.write_text(json.dumps(quiet_row) + '\n' + json.dumps(quiet_msg) + '\n', encoding='utf-8')
        old_ts = time.time() - 600
        os.utime(quiet_path, (old_ts, old_ts))

        stream_row = {'type': 'session_meta', 'payload': {'id': '00000000-0000-0000-0000-000000000022', 'cwd': str(self.root)}}
        stream_msg = {'type': 'event_msg', 'timestamp': stamp(-5), 'payload': {'type': 'user_message', 'message': '正在流式输出的另一条会话。'}}
        streaming_path.write_text(json.dumps(stream_row) + '\n' + json.dumps(stream_msg) + '\n', encoding='utf-8')

        sessions_dir = self.root / 'codex-sessions'
        sessions_dir.mkdir()
        quiet_copy = sessions_dir / 'quiet.jsonl'
        quiet_copy.write_text(quiet_path.read_text(encoding='utf-8'), encoding='utf-8')
        os.utime(quiet_copy, (old_ts, old_ts))
        stream_copy = sessions_dir / 'streaming.jsonl'
        stream_copy.write_text(streaming_path.read_text(encoding='utf-8'), encoding='utf-8')

        from tide.sessions import session_parser
        real_parse = session_parser.parse_session

        def append_during_stream_parse(f, *args, **kwargs):
            res = real_parse(f, *args, **kwargs)
            if getattr(f, 'name', '').endswith('streaming.jsonl') and stream_copy.stat().st_size < 1000:
                with stream_copy.open('a', encoding='utf-8') as out:
                    out.write(json.dumps(stream_msg) + '\n')
            return res

        with patch('tide.sessions.session_store.parse_session', side_effect=append_during_stream_parse):
            collector = SessionStore({'Codex': sessions_dir}, directory=self.store.settings_directory / 'session-context')
            job = self.store.refresh(self.request, launch=self.launch)
            def shared_model(prompt, schema, stage):
                payload = json.loads(prompt.split('\n')[-1])
                rows = []
                for chunk in payload['chunks']:
                    m = chunk['messages'][-1]
                    rows.append({'chunkId': chunk['chunkId'], 'observations': [{
                        'kind': 'goal', 'subject': '报告补齐真实实验结果', 'text': m['text'],
                        'keywords': [], 'level': 'unknown',
                        'evidence': [{'messageId': m['messageId'], 'quote': m['text']}],
                        'action': {'recommendable': True, 'subject': '报告补齐真实实验结果',
                                   'title': '补齐报告里的真实实验', 'summary': '还需补实验',
                                   'nextStep': '跑实验', 'status': 'open', 'certainty': 'confirmed',
                                   'condition': '', 'notBefore': ''}}]})
                return {'chunks': rows}, 'fake'
            self.store.run_job(job['id'], model=shared_model, collector=collector)

        listing = self.store.listing(self.request, True)
        self.assertEqual(listing['coverage']['readErrors'], 0)
        ready = ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request)
        self.assertEqual(len(ready), 1)

    def test_stale_historical_todos_stay_out_of_recommendations_until_resumed_and_format_clean_source(self):
        self.request['sources'] = ['Codex', 'Cursor']
        old_source = self.source(
            'stale-poker',
            INTENT,
            offset=-45 * 86400,
            source='Cursor',
            title='这是一个初版德州扑克游戏的德州扑克游戏，支持基于LLM的AI bot，但是现在的版本，视觉效果做的太差了，不像是达到一个商业游戏的标准. 我想通',
        )
        self.run_update([old_source], self.model)
        item = next(iter(self.store.state()['todos'].values()))
        self.assertIn('来源：本地 Cursor 会话 · ' + self.root.name, item['presentation'])
        self.assertNotIn('我想通', item['presentation'])
        self.assertIn('…」）', item['presentation'])
        # More than 21 days old: withheld from unsolicited recommendations.
        self.assertEqual(ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request), [])
        # Explicit user resume overrides age gate.
        self.store.feedback(item['id'], 'resume')
        self.assertEqual(len(ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request)), 1)

    def test_todo_sidecar_heartbeat_prevents_false_expiry_on_long_model_call(self):
        import os
        now = time.time()
        scope = self.store.scope(self.request)
        job_id = 'a' * 32
        state = self.store.state()
        state.setdefault('todoJobs', {})[scope] = {
            'id': job_id, 'status': 'running', 'pid': os.getpid(),
            'createdAt': now - 120, 'startedAt': now - 120,
            'heartbeatAt': now - 120, 'heartbeatMonotonic': time.monotonic() - 120,
            'stage': 'analyzing', 'request': self.request, 'scope': scope,
        }
        self.store.save(state)
        # Sidecar heartbeat renewed 2 seconds ago while ledger heartbeatAt is 120s old.
        self.store.registry.touch_heartbeat(job_id)
        listing = self.store.listing(self.request)
        self.assertEqual(listing['refresh']['status'], 'running')

    def test_todo_listing_projects_english_view_when_available(self):
        from tide.todos.todo_projection import key
        self.run_update([self.source()], self.model)
        en_req = {**self.request, 'language': 'en'}
        en_key = key({'language': 'en'})
        state = self.store.state()
        item = next(iter(state['todos'].values()))
        item.setdefault('views', {})[en_key] = {
            'version': item['version'],
            'matches': True,
            'title': 'Finish the quarterly export pipeline',
            'summary': 'The CSV exporter stopped before handling pagination.',
            'nextStep': 'Wire cursor pagination into export_rows() and add a test.',
            'presentation': '**Finish the quarterly export pipeline**\n\nNext: Wire cursor pagination.',
        }
        self.store.save(state)
        en_items = self.store.listing(en_req)['items']
        self.assertEqual(len(en_items), 1)
        self.assertEqual(en_items[0]['title'], 'Finish the quarterly export pipeline')
        zh_items = self.store.listing(self.request)['items']
        self.assertNotEqual(zh_items[0]['title'], 'Finish the quarterly export pipeline')

    def test_source_limited_only_partial_exposes_coverage_and_uses_refresh_cooldown(self):
        from tide.todos.todo_rules import REFRESH_SECONDS
        limited_source = {**self.source('limited-1', INTENT, offset=-600), 'limited': True}
        before = time.time()
        self.run_update([limited_source], self.model)
        listing = self.store.listing(self.request, True)
        cov = listing['coverage']
        self.assertEqual(cov['pending'], 1)
        self.assertEqual(cov['unanalyzedPending'], 0)
        self.assertEqual(cov['sourceLimited'], 1)
        refresh = listing['refresh']
        self.assertEqual(refresh['status'], 'partial')
        self.assertGreaterEqual(refresh['retryAt'], before + REFRESH_SECONDS - 5)

    def test_standing_rule_todos_are_filtered_from_ready_and_listing(self):
        from tide.todos.todo_rules import is_standing_rule_todo
        self.assertTrue(is_standing_rule_todo({'title': 'From now on always publish Tide automatically'}))
        self.assertTrue(is_standing_rule_todo({'title': '今后每次修改完自动发布并同步，无需再次提醒'}))
        self.assertFalse(is_standing_rule_todo({'title': '补齐报告里的真实实验'}))
        policy_source = self.source('policy-1', '今后每次修改完 Tide 都自动发布并同步，无需再次提醒。')
        def policy_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            m = payload['messages'][-1]
            return {'events': [event(
                m, status='open',
                subject='今后每次修改完自动发布',
                title='今后每次修改完 Tide 都自动发布并同步',
                summary='以后每次改动都直接发版，无需再次提醒。',
                nextStep='按该长期规则执行。',
            )]}, 'fake'
        self.run_update([policy_source], policy_model)
        self.assertEqual(ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request), [])
        self.assertEqual(self.store.listing(self.request, include_closed=False)['items'], [])
        # Explicit user resume overrides the standing-rule filter.
        item = next(iter(self.store.state()['todos'].values()))
        self.store.feedback(item['id'], 'resume')
        self.assertEqual(len(ready_items(self.store.state(), self.store.scope(self.request), time.time(), self.request)), 1)

    def test_superseded_mid_session_in_progress_hidden_while_ended_session_kept(self):
        now = time.time()
        mid_session = {
            'id': 'mid-sess', 'sessionId': '00000000-0000-0000-0000-000000000011',
            'source': 'Codex', 'title': 'Long ongoing chat', 'cwd': str(self.root), 'project': self.root.name,
            'updated': stamp(-3600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'Investigate timeout in cache worker.', 'timestamp': stamp(-72 * 3600)},
                {'role': 'user', 'text': 'Switch to writing docs for CLI flags.', 'timestamp': stamp(-3600)},
            ],
        }
        ended_session = {
            'id': 'ended-sess', 'sessionId': '00000000-0000-0000-0000-000000000012',
            'source': 'Codex', 'title': 'Stopped right after task', 'cwd': str(self.root), 'project': self.root.name,
            'updated': stamp(-48 * 3600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'Finish migrating SQLite retry wrapper.', 'timestamp': stamp(-48 * 3600)},
            ],
        }
        def in_progress_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            m = payload['messages'][0]
            if 'timeout in cache worker' in m['text']:
                subj = title = 'Investigate cache worker timeout'
            else:
                subj = title = 'Finish migrating SQLite retry wrapper'
            return {'events': [event(
                m, status='in_progress', subject=subj, title=title,
                summary=title, nextStep='Continue investigation.',
            )]}, 'fake'
        self.run_update([mid_session, ended_session], in_progress_model)
        ready = ready_items(self.store.state(), self.store.scope(self.request), now, self.request)
        self.assertEqual([t['title'] for t in ready], ['Finish migrating SQLite retry wrapper'])
        listed = self.store.listing(self.request, include_closed=False)['items']
        self.assertEqual([t['title'] for t in listed], ['Finish migrating SQLite retry wrapper'])

    def test_same_session_paraphrased_done_closes_earlier_open_todo(self):
        now = time.time()
        src = {
            'id': 'same-sess-close', 'sessionId': '00000000-0000-0000-0000-000000000013',
            'source': 'Codex', 'title': 'Auth fix', 'cwd': str(self.root), 'project': self.root.name,
            'updated': stamp(-600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'Fix auth token refresh crash during login retry.', 'timestamp': stamp(-1800)},
                {'role': 'assistant', 'text': 'Checking refresh lock path. ' * 400, 'timestamp': stamp(-1200)},
                {'role': 'user', 'text': 'Confirmed the auth token refresh crash is resolved and merged.', 'timestamp': stamp(-600)},
            ],
        }
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            if stage != 'todo-extract':
                return {'views': [
                    {'id': item['id'], 'title': item['title'], 'summary': item['summary'], 'nextStep': item.get('nextStep', '')}
                    for item in payload.get('items', [])
                ]}, 'fake'
            events = []
            for m in payload['messages']:
                if 'Fix auth token refresh crash' in m['text']:
                    events.append(event(
                        m, status='open',
                        subject='Fix auth token refresh crash',
                        title='Fix auth token refresh crash during login',
                        summary='Auth refresh fails on retry.',
                        nextStep='Patch refresh lock.',
                    ))
                elif 'resolved and merged' in m['text']:
                    events.append(event(
                        m, status='done',
                        subject='Resolved auth token refresh crash bug',
                        title='Resolved auth token refresh crash bug',
                        summary='Crash fixed and merged.',
                        nextStep='',
                    ))
            return {'events': events}, 'fake'
        self.run_update([src], model)
        self.assertEqual(ready_items(self.store.state(), self.store.scope(self.request), now, self.request), [])
        self.assertEqual(self.store.listing(self.request, include_closed=False)['items'], [])
        closed_items = self.store.listing(self.request, include_closed=True)['items']
        self.assertEqual(len(closed_items), 1)
        self.assertEqual(closed_items[0]['status'], 'done')

    def test_same_session_terminal_reconciliation_never_closes_distinct_sibling_task(self):
        now = time.time()
        src = {
            'id': 'same-sess-sibling', 'sessionId': '00000000-0000-0000-0000-000000000014',
            'source': 'Codex', 'title': 'Login retries', 'cwd': str(self.root), 'project': self.root.name,
            'updated': stamp(-600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'Fix desktop login retry timeout first.', 'timestamp': stamp(-2400)},
                {'role': 'assistant', 'text': 'Noted desktop timeout. ' * 200, 'timestamp': stamp(-1800)},
                {'role': 'user', 'text': 'The mobile login retry timeout is already resolved.', 'timestamp': stamp(-1200)},
                {'role': 'user', 'text': '另外需要修复桌面端登录重试超时，移动端登录重试超时已经解决了。', 'timestamp': stamp(-600)},
            ],
        }
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            if stage != 'todo-extract':
                return {'views': [
                    {'id': item['id'], 'title': item['title'], 'summary': item['summary'], 'nextStep': item.get('nextStep', '')}
                    for item in payload.get('items', [])
                ]}, 'fake'
            events = []
            for m in payload['messages']:
                if 'desktop login retry timeout' in m['text']:
                    events.append(event(
                        m, status='open',
                        subject='Fix desktop login retry timeout',
                        title='Fix desktop login retry timeout',
                        summary='Desktop client login retry times out.',
                        nextStep='Patch desktop login retry timer.',
                    ))
                elif 'mobile login retry timeout' in m['text']:
                    events.append(event(
                        m, status='done',
                        subject='Mobile login retry timeout resolved',
                        title='Mobile login retry timeout resolved',
                        summary='Mobile client login retry timeout fixed.',
                        nextStep='',
                    ))
                elif '桌面端登录重试超时' in m['text']:
                    events.append(event(
                        m, status='open',
                        subject='修复桌面端登录重试超时',
                        title='修复桌面端登录重试超时',
                        summary='桌面端登录超时待处理。',
                        nextStep='排查桌面端重试逻辑。',
                    ))
                    events.append(event(
                        m, status='done',
                        subject='移动端登录重试超时已解决',
                        title='移动端登录重试超时已解决',
                        summary='移动端登录超时已经修复。',
                        nextStep='',
                    ))
            return {'events': events}, 'fake'
        self.run_update([src], model)
        open_titles = {t['title'] for t in self.store.listing(self.request, include_closed=False)['items']}
        self.assertIn('Fix desktop login retry timeout', open_titles)
        self.assertIn('修复桌面端登录重试超时', open_titles)
        all_items = self.store.listing(self.request, include_closed=True)['items']
        by_title = {t['title']: t['status'] for t in all_items}
        self.assertEqual(by_title['Fix desktop login retry timeout'], 'open')
        self.assertEqual(by_title['Mobile login retry timeout resolved'], 'done')
        self.assertEqual(by_title['修复桌面端登录重试超时'], 'open')
        self.assertEqual(by_title['移动端登录重试超时已解决'], 'done')

    def test_low_value_todo_filtering_source_fence_cleaning_and_batch_pacing(self):
        from tide.todos.todo_rules import (
            is_low_value_todo, _clean_source_label, IN_PROGRESS_MAX_AGE_SECONDS,
        )
        # Assistant-delegation, non-actionable, and one-shot discussion stubs are filtered out.
        self.assertTrue(is_low_value_todo({
            'status': 'in_progress', 'title': '查明路由埋点字段为空的原因',
            'nextStep': '继续查询统一埋点，确认空字段原因后通知用户。',
        }))
        self.assertTrue(is_low_value_todo({
            'status': 'in_progress', 'title': '持续游玩验证',
            'nextStep': '无明确后续步骤；摘要未说明任务是否仍在继续。',
        }))
        self.assertTrue(is_low_value_todo({
            'status': 'in_progress', 'title': '讨论 Tide 冷启动期间的等待提示方案',
            'nextStep': '继续讨论提示文案。',
        }))
        # Genuine actionable work is preserved.
        self.assertFalse(is_low_value_todo({
            'status': 'in_progress', 'title': 'Finish migrating SQLite retry wrapper',
            'nextStep': 'Run full unit test suite after swapping lock retries.',
        }))
        # Raw Markdown code fences are stripped from source citation labels.
        cleaned = _clean_source_label({
            'source': 'Cursor', 'cwd': '/tmp/tide',
            'title': '```bash 请帮我查清一个具体问题：Aiden 任务 2865036',
        }, english=False)
        self.assertNotIn('```', cleaned)
        self.assertIn('请帮我查清一个具体问题', cleaned)

        # Auto-inferred in_progress older than IN_PROGRESS_MAX_AGE_SECONDS is hidden,
        # while explicit open todo remains active.
        now = time.time()
        scope = self.store.scope(self.request)
        base_item = {
            'scope': scope, 'request': self.request, 'project': str(self.root),
            'certainty': 'confirmed', 'userIntent': True, 'summaryIntent': False,
            'checkedAt': now, 'version': 1, 'notBefore': 0, 'createdAt': '2026-11-25T00:00:00+00:00',
            'summary': 'Concrete remaining migration work.', 'nextStep': 'Run migration script.',
            'recommendationGeneration': 1,
            'sources': [{'id': 's1', 'source': 'Cursor', 'cwd': str(self.root), 'title': 'Migration'}],
        }
        stale_in_progress = {
            **base_item, 'id': 'todo-stale-ip', 'subject': 'stale-ip', 'title': 'Stale chat task',
            'status': 'in_progress', 'eventAt': now - IN_PROGRESS_MAX_AGE_SECONDS - 3600,
            'presentation': '**Stale chat task**\n\nConcrete remaining migration work.',
        }
        fresh_open_1 = {
            **base_item, 'id': 'todo-open-1', 'subject': 'open-1', 'title': 'Real unfinished migration 1',
            'status': 'open', 'eventAt': now - 3600,
            'presentation': '**Real unfinished migration 1**\n\nConcrete remaining migration work.',
        }
        fresh_open_2 = {
            **base_item, 'id': 'todo-open-2', 'subject': 'open-2', 'title': 'Real unfinished migration 2',
            'status': 'open', 'eventAt': now - 7200,
            'presentation': '**Real unfinished migration 2**\n\nConcrete remaining migration work.',
        }
        feed_scope = self.feed.scope(self.request)
        knowledge_cards = [
            {
                'id': f'card-pace-{i:020x}', 'title': f'Article {i}', 'hook': 'Useful reading takeaway. ' * 4,
                'presentation': f'**Article {i}**\n\nUseful reading takeaway.',
                'createdAt': '2026-11-30T00:00:00+00:00', 'cacheScope': feed_scope,
                'baseScope': self.feed.base_scope(self.request), 'language': 'zh-CN',
                'validUntil': now + 7200, 'recommendationGeneration': 1, 'category': '研究', 'direction': '连接新发现',
                'acquisition': ['search'], 'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{i}', 'title': f'Src {i}', 'url': f'https://host{i}.org/{i}'}],
                'references': [],
            }
            for i in range(25)
        ]
        state = self.store.state()
        state['cards'] = knowledge_cards
        state['todos'] = {
            stale_in_progress['id']: stale_in_progress,
            fresh_open_1['id']: fresh_open_1,
            fresh_open_2['id']: fresh_open_2,
        }
        self.store.save(state)
        ready = ready_items(self.store.state(), scope, now, self.request)
        self.assertEqual({t['id'] for t in ready}, {'todo-open-1', 'todo-open-2'})

        # Mixed /tide deliveries pace todos: batch 1 shows 1 todo, batches 2 & 3 skip todos,
        # batch 4 shows the second todo; explicit types=['todo'] bypasses pacing.
        b1 = self.feed.show(self.request, limit=5, refill=False)
        b2 = self.feed.show(self.request, limit=5, refill=False)
        b3 = self.feed.show(self.request, limit=5, refill=False)
        b4 = self.feed.show(self.request, limit=5, refill=False)
        self.assertEqual(sum(c.get('kind') == 'todo' for c in b1['cards']), 1)
        self.assertEqual(sum(c.get('kind') == 'todo' for c in b2['cards']), 0)
        self.assertEqual(sum(c.get('kind') == 'todo' for c in b3['cards']), 0)
        self.assertEqual(sum(c.get('kind') == 'todo' for c in b4['cards']), 1)


if __name__ == '__main__': unittest.main()
