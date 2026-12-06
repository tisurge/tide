import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.sessions.session_context import SessionContext, chunks, identify, revisions
from tide.sessions.session_parser import parse_session
from tide.feed.skill_cache import FeedStore as SkillStore
from tide.feed.skill_cache import FeedStore
from tide.core.settings import DEFAULTS
from tide.todos.todo_generation import transcript_messages


def row(role, text):
    return {'type': 'response_item', 'payload': {'type': 'message', 'role': role,
            'content': [{'type': 'input_text', 'text': text}]}}


def observation(message, kind='interest', subject='会话理解', text='如何保留跨话题的用户意图？', evidence=None):
    return {'kind': kind, 'subject': subject, 'text': text, 'keywords': ['session understanding'], 'level': 'unknown',
            'evidence': evidence or [{'messageId': message['messageId'], 'quote': message['text'][:100]}]}


class ContextTests(unittest.TestCase):
    def test_exhausted_analysis_reports_cooldown_but_fresh_chunks_do_not_wait(self):
        one=self.source([{'role':'user','text':'Explain bird navigation.'}])
        def fail(*a,**kw):raise RuntimeError('model timed out')
        first=self.memory.analyze([one],DEFAULTS,fail,max_calls=1,max_chunks_per_call=1)
        self.assertGreater(first['retryAt'],time.time()+110)
        cooled=self.memory.analyze([one],DEFAULTS,fail,max_calls=1,max_chunks_per_call=1)
        self.assertEqual(cooled['calls'],0)
        self.assertEqual(cooled['retryAt'],first['retryAt'])
        others=[identify({**one,'id':str(i)}) for i in range(3)]
        fresh=self.memory.analyze([one,*others],DEFAULTS,fail,max_calls=1,max_chunks_per_call=1)
        self.assertEqual(fresh['retryAt'],0)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.memory = SessionContext(self.root/'context')

    def source(self, messages):
        return identify({'id': 'session-test', 'source': 'Codex', 'title': '多个话题', 'cwd': str(self.root),
                         'origin': 'organic', 'updated': '2026-10-18T00:00:00Z', 'messages': messages})

    @staticmethod
    def empty_model(prompt, schema, stage):
        payload = json.loads(prompt.split('\n')[-1])
        return {'chunks': [{'chunkId': c['chunkId'], 'observations': []} for c in payload['chunks']]}, 'fake'

    def test_complete_local_parser_keeps_middle_tail_and_long_lines_without_harness(self):
        rows = [{'type': 'session_meta', 'payload': {'id': 'long', 'cwd': str(self.root)}}]
        rows += [row('user', '<environment_context>SECRET</environment_context>')]
        rows += [row('user', '粘贴资料。'*4000+'\n## My request:\n最后这个请求必须保留。')]
        rows += [row('assistant', f'执行记录 {i}') for i in range(450)]
        rows.insert(200, row('user', '这个中间的决定也必须保留。'))
        raw = '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows).encode()
        full = parse_session(io.BytesIO(raw), complete=True)
        bounded = parse_session(io.BytesIO(raw))
        self.assertFalse(full['limited'])
        self.assertEqual(len(full['messages']), 452)
        self.assertIn('最后这个请求必须保留。', full['messages'][0]['text'])
        self.assertTrue(any('中间的决定' in m['text'] for m in full['messages']))
        self.assertNotIn('SECRET', json.dumps(full))
        self.assertTrue(bounded['limited'])
        with patch('tide.sessions.session_parser.MAX_FILE', 100), patch('tide.sessions.session_parser.MAX_LINE', 50):
            self.assertEqual(parse_session(io.BytesIO(raw), complete=True)['messages'], full['messages'])

    def test_every_character_is_chunked_and_todo_uses_the_same_full_text(self):
        text = '上下文资料。'*7000+'\n先别做了，我们改用另一个方案。'
        source = self.source([{'role': 'user', 'text': text}])
        parts = [m for c in chunks(source) for m in c['messages']]
        self.assertEqual(''.join(m['text'] for m in parts), text)
        self.assertTrue(all(len(m['text']) <= 6000 for m in parts))
        self.assertEqual(''.join(m['text'] for m in transcript_messages(source)), text)
        self.assertIn('先别做了', parts[-1]['text'])

    def test_user_intent_precedes_long_assistant_tails_without_losing_coverage(self):
        source=self.source([{'role':'user','text':'Compare how birds use magnetic and visual navigation cues.'},
                            {'role':'assistant','text':'Long explanation. '*1600}])
        seen=[]
        def model(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]);seen.extend(payload['chunks'])
            return self.empty_model(prompt,schema,stage)
        first=self.memory.analyze([source],DEFAULTS,model,max_calls=1,max_chunks_per_call=1)
        self.assertTrue(any(m['role']=='user' for m in seen[0]['messages']))
        self.assertEqual(first['analyzed'],1)
        self.assertEqual(first['pending'],len(chunks(source))-1)
        self.memory.analyze([source],DEFAULTS,model,max_calls=10,max_chunks_per_call=1)
        self.assertEqual(len({c['chunkId'] for c in seen}),len(chunks(source)))

    def test_recent_turns_across_projects_precede_old_imports(self):
        import time
        sources = [identify({'id': str(i), 'cwd': project, 'messages': [
            {'role': 'user', 'text': 'Compare these approaches.', 'timestamp': time.time()-days*86400}]})
            for i, (project, days) in enumerate([('archive', 120), ('active', 1), ('other', 2)])]
        seen = []
        def model(prompt, schema, stage):
            seen.extend(c['project'] for c in json.loads(prompt.split('\n')[-1])['chunks'])
            return self.empty_model(prompt, schema, stage)
        for _ in sources:
            self.memory.analyze(sources, DEFAULTS, model, max_calls=1, max_chunks_per_call=1)
        self.assertEqual(seen, ['active', 'other', 'archive'])

    def test_persistent_normalization_cache_and_revision_invalidation(self):
        path = self.root/'session.jsonl'; path.write_text('first')
        def signature():
            stat = path.stat(); return stat.st_mtime_ns, stat.st_size
        source = {'id': 'session-test', 'messages': [{'role': 'user', 'text': '我想理解会话为什么被截断。'}]}
        first = self.memory.read(path, signature(), lambda: source)
        restarted = SessionContext(self.memory.directory)
        self.assertEqual(restarted.read(path, signature(), lambda: self.fail('unchanged file reparsed')), first)
        path.write_text('appended text')
        changed = restarted.read(path, signature(), lambda: {**source, 'messages': source['messages']+[
            {'role': 'user', 'text': '不做这个了，先解决另一个问题。'}]})
        self.assertNotEqual(first['contextVersion'], changed['contextVersion'])
        self.assertEqual(revisions(self.memory.directory)['session-test'], changed['contextVersion'])
        self.assertIsNone(restarted.read(path, signature(), lambda: self.fail('reparsed'), accept=lambda _: False))

    def test_chunk_neighbours_use_transcript_indexes_after_role_filtering(self):
        source=self.source([{'role':'system','text':'system'},
                            {'role':'user','text':'The preceding real request.'},
                            {'role':'assistant','text':'x'*12000},
                            {'role':'tool','text':'tool'},
                            {'role':'user','text':'The new user correction.'}])
        tail=chunks(source)[-1]
        self.assertEqual([m['position'] for m in tail['before']],[1,2])
        self.assertEqual([m['position'] for m in tail['messages']],[4])
        self.assertNotIn(source['messages'][-1]['messageId'],[m['messageId'] for m in tail['before']])

    def test_analysis_restart_append_and_explicit_coverage(self):
        source = self.source([{'role': 'user', 'text': ('我想研究不同的话题与约束。'*400)+str(i)} for i in range(5)])
        first = self.memory.analyze([source], DEFAULTS, self.empty_model, max_calls=1)
        self.assertGreater(first['analyzed'], 0)
        self.assertGreater(first['pending'], 0)
        restarted = SessionContext(self.memory.directory)
        restarted.analyze([source], DEFAULTS, self.empty_model, max_calls=20)
        self.assertTrue(restarted.cached(source, DEFAULTS)['coverage']['complete'])
        no_call = lambda *args, **kwargs: self.fail('unchanged chunk reanalyzed')
        self.assertEqual(restarted.analyze([source], DEFAULTS, no_call)['calls'], 0)
        changed = identify({**source, 'messages': source['messages']+[{'role': 'user', 'text': '补充一个新问题，其他记录都不用重读。'}]})
        old_ids = {c['chunkId'] for c in chunks(source)}
        new_ids = {c['chunkId'] for c in chunks(changed)}
        self.assertLessEqual(len(new_ids-old_ids), 2)
        self.assertFalse(restarted.cached(changed, DEFAULTS)['coverage']['complete'])
        restarted.analyze([changed], DEFAULTS, self.empty_model, max_calls=20)
        self.assertTrue(restarted.cached(changed, DEFAULTS)['coverage']['complete'])

    def test_analysis_overlaps_calls_and_publishes_before_slow_sibling(self):
        from threading import Barrier, Event, Lock
        source = self.source([{'role': 'user', 'text': ('我想理解会话缓存的证据边界。'*450)+str(i)} for i in range(5)])
        barrier, published, lock = Barrier(2), Event(), Lock()
        calls, notifications = [], []
        def model(prompt, schema, stage):
            with lock:
                i = len(calls); calls.append(i)
            barrier.wait(timeout=3)
            if i == 0:
                self.assertTrue(published.wait(3), 'fast batch was not published while its sibling ran')
            return self.empty_model(prompt, schema, stage)
        def ready(sources):
            self.assertGreater(self.memory.cached(source, DEFAULTS)['coverage']['analyzed'], 0)
            notifications.append(sources); published.set()
        result = self.memory.analyze([source], DEFAULTS, model, on_batch=ready)
        self.assertEqual(result['calls'], 2)
        self.assertEqual(len(notifications), 2)

    def test_first_batch_uses_independent_chunks_without_changing_coverage(self):
        sources = [identify({**self.source([{'role': 'user', 'text': 'Explain cache invalidation in this project.'}]),
                             'id': f'session-{i}'}) for i in range(6)]
        inputs = []
        def model(prompt, schema, stage):
            inputs.append(json.loads(prompt.split('\n')[-1])['chunks'])
            return self.empty_model(prompt, schema, stage)
        self.memory.analyze(sources, DEFAULTS, model, max_calls=6, max_chunks_per_call=1)
        self.assertEqual([len(batch) for batch in inputs], [1]*6)
        self.assertEqual({batch[0]['chunkId'] for batch in inputs},
                         {c['chunkId'] for source in sources for c in chunks(source)})
        self.assertTrue(all(self.memory.cached(source, DEFAULTS)['coverage']['complete'] for source in sources))
        self.assertEqual(self.memory.analyze(sources, DEFAULTS, model)['calls'], 0)

    def test_short_preference_and_cancel_keep_their_objects_and_roles(self):
        source = self.source([{'role': 'assistant', 'text': '中文可以叫听潮，英文可以叫 Tide。'},
                              {'role': 'user', 'text': '就这个'},
                              {'role': 'assistant', 'text': '下一步把这个名字发布到网站。'},
                              {'role': 'user', 'text': '别做了'}])
        def model(prompt, schema, stage):
            c = json.loads(prompt.split('\n')[-1])['chunks'][0]
            ms = c['messages']
            def evidence(a,b):
                return [{'messageId': ms[i]['messageId'], 'quote': ms[i]['text']} for i in (a,b)]
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': [
                observation(ms[1], 'decision', '产品命名', '采用听潮与 Tide。', evidence(0,1)),
                observation(ms[3], 'cancelled', '发布网站', '用户取消了发布网站。', evidence(2,3))]}]}, 'fake'
        result = self.memory.analyze([source], DEFAULTS, model)
        self.assertEqual(result['errors'], [])
        view = self.memory.view(source, DEFAULTS)
        self.assertEqual({o['kind'] for o in view['understanding']['observations']}, {'decision', 'cancelled'})
        self.assertTrue(all(not o['reported'] for o in view['understanding']['observations']))
        self.assertIn('别做了', [m['text'] for m in view['messages']])

    def test_bad_evidence_is_not_cached_as_coverage_and_can_retry(self):
        source = self.source([{'role': 'user', 'text': '请解释缓存失效和会话分块的具体机制。'}])
        def bad(prompt, schema, stage):
            c = json.loads(prompt.split('\n')[-1])['chunks'][0]
            o = observation(c['messages'][0]); o['evidence'][0]['quote'] = '编造的用户意图'
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': [o]}]}, 'fake'
        result = self.memory.analyze([source], DEFAULTS, bad)
        self.assertEqual(result['pending'], 1)
        self.assertFalse(self.memory.cached(source, DEFAULTS)['coverage']['complete'])
        self.assertEqual(self.memory.analyze([source], DEFAULTS, self.empty_model)['calls'],0)
        with patch('tide.sessions.session_context.time.time',return_value=time.time()+4000):
            self.memory.analyze([source], DEFAULTS, self.empty_model)
        self.assertTrue(self.memory.cached(source, DEFAULTS)['coverage']['complete'])

    def test_metadata_does_not_turn_assistant_suggestions_into_user_interest(self):
        source = self.source([{'role': 'assistant', 'text': '你也许会喜欢研究量子引力的新论文。'}])
        chunk = chunks(source)[0]
        with self.assertRaises(ValueError):
            self.memory.validate([observation(source['messages'][0])], chunk, source)
        reported = observation(source['messages'][0], 'completed', text='助手报告已完成。')
        self.assertTrue(self.memory.validate([reported], chunk, source)[0]['reported'])

    def test_current_chat_after_forty_messages_keeps_latest_choice(self):
        store = SkillStore(self.root/'state', self.root/'settings')
        messages = [{'role': 'assistant', 'text': f'背景解释 {i}'} for i in range(55)]
        messages += [{'role': 'user', 'text': '最后决定采用完整解析和增量缓存。'}]
        batch = store.prepare(self.root, history='off', external='off', context={'sessions': [{'messages': messages}]})
        self.assertTrue(any('最后决定' in m['text'] for m in batch['sessions'][0]['messages']))
        self.assertFalse(batch['sessions'][0]['understanding']['coverage']['complete'])

    def test_unshown_personalized_card_expires_after_background_transcript_change(self):
        feed = FeedStore(self.root/'state', self.root/'settings')
        memory = SessionContext(feed.settings_directory/'session-context')
        path = self.root/'raw.jsonl'; path.write_text('a')
        sig = lambda: (path.stat().st_mtime_ns, path.stat().st_size)
        source = memory.read(path, sig(), lambda: {'id': 'session-a', 'messages': [{'role': 'user', 'text': '先做这个任务。'}]})
        request = {'project': str(self.root), 'history': 'project', 'external': 'off'}
        scope = feed.scope(request)
        card = {'id': 'idea-'+'a'*24, 'title': '继续旧任务', 'category': 'task', 'presentation': '继续旧任务',
                'validUntil': time.time()+3600, 'cacheScope': scope, 'references': [{'session_id': 'session-a'}],
                'contextDependencies': {'session-a': source['contextVersion']}}
        state = {'cards': [card]}
        self.assertEqual(len(feed._inventory(state, scope, time.time())), 1)
        path.write_text('a new turn')
        memory.read(path, sig(), lambda: {'id': 'session-a', 'messages': [{'role': 'user', 'text': '旧任务取消，不要再做了。'}]})
        self.assertEqual(feed._inventory(state, scope, time.time()), [])

    def test_public_knowledge_survives_append_but_not_removed_user_evidence(self):
        from unittest.mock import patch
        feed = FeedStore(self.root/'state', self.root/'settings')
        memory = SessionContext(feed.settings_directory/'session-context')
        path = self.root/'append.jsonl'
        quote = 'Explain how incremental context caching works.'
        def update(messages):
            path.write_text(str(messages))
            return memory.read(path, (path.stat().st_mtime_ns, path.stat().st_size),
                               lambda: {'id': 'session-a', 'messages': messages})
        original = [{'role': 'user', 'text': quote}]
        source = update(original)
        scope = feed.scope({'history': 'all', 'project': str(self.root)})
        card = {'id': 'idea-'+'b'*24, 'title': 'Incremental context caching',
                'category': 'connection', 'presentation': 'Explanation',
                'validUntil': time.time()+3600, 'cacheScope': scope,
                'references': [{'session_id': 'session-a', 'quote': quote}],
                'externalReferences': [{'url': 'https://example.com/cache'}],
                'contextDependencies': {'session-a': source['contextVersion']}}
        state = {'cards': [card]}
        with patch('tide.recommendation.quality.evidence_quality.eligible', return_value=True):
            update(original + [{'role': 'user', 'text': 'And what about latency?'}])
            self.assertEqual(len(feed._inventory(state, scope, time.time())), 1)
            update([{'role': 'user', 'text': 'A completely different topic.'}])
            self.assertEqual(feed._inventory(state, scope, time.time()), [])

    def test_user_work_goals_are_search_anchors_without_becoming_interests(self):
        from tide.sessions.session_context import profile
        source = self.source([{'role': 'user', 'text': 'Optimize incremental caching for coding agents.'}])
        m = source['messages'][0]
        checked = self.memory.validate([observation(m, 'goal', 'Caching',
            'Optimize incremental caching for coding agents.')], chunks(source)[0], source)
        view = {**source, 'understanding': {'observations': checked}}
        p = profile(view)
        self.assertEqual(p['topicUse'], 'background')
        self.assertEqual(p['facts'][0]['quote'], m['text'])

    def test_web_profiles_hydrate_the_full_archive_before_selecting_evidence(self):
        from tide.sessions.session_evidence import source_snapshot
        from tide.sessions.session_context import profile
        memory = SessionContext(self.root/'session-context')
        path = self.root/'web-session.jsonl'; path.write_text('fixture')
        text = '为什么这个机制有差异，应该如何理解？'*1500+'\n我想理解跨话题的会话证据应该怎样缓存。'
        source = memory.read(path, (path.stat().st_mtime_ns, path.stat().st_size), lambda: {
            'id': 'session-web', 'source': 'Codex', 'title': '跨话题会话', 'messages': [{'role': 'user', 'text': text}]})
        snapshot = source_snapshot(source)
        quote = '我想理解跨话题的会话证据应该怎样缓存。'
        seen = []
        def model(prompt, schema, stage):
            seen.append(stage)
            batch = json.loads(prompt.split('\n')[-1])['chunks']
            output = []
            for c in batch:
                message = next((m for m in c['messages'] if quote in m['text']), None)
                obs = ([observation(message, evidence=[{'messageId': message['messageId'], 'quote': quote}])]
                       if message else [])
                output.append({'chunkId': c['chunkId'], 'observations': obs})
            return {'chunks': output}, 'fake'
        memory.analyze([source], DEFAULTS, model, max_calls=20)
        view = memory.view(source, DEFAULTS, budget=1800, purpose='learn')
        result = profile(view)
        self.assertEqual(result['topicUse'], 'explore')
        self.assertTrue(view['contextManaged'])
        self.assertTrue(any(quote in m['text'] for m in view['messages']))
        self.assertTrue(all(stage == 'session-understanding' for stage in seen))

    def test_learning_and_task_views_select_different_evidence_from_shared_analysis(self):
        source = self.source([{'role': 'user', 'text': '请帮我完成一个有实际用途的个人工具。'},
                              {'role': 'user', 'text': '我还想理解推荐系统怎样区分相关性和因果。'}])
        def model(prompt, schema, stage):
            c = json.loads(prompt.split('\n')[-1])['chunks'][0]
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': [
                observation(c['messages'][0], 'goal', '个人工具', '完成个人工具。'),
                observation(c['messages'][1], 'interest', '推荐因果', '怎样区分相关性和因果？')]}]}, 'fake'
        self.memory.analyze([source], DEFAULTS, model)
        learn = self.memory.view(source, DEFAULTS, budget=1800, purpose='learn')
        tasks = self.memory.view(source, DEFAULTS, budget=1800, purpose='tasks')
        self.assertEqual(learn['understanding']['observations'][0]['kind'], 'interest')
        self.assertEqual(tasks['understanding']['observations'][0]['kind'], 'goal')

    def test_explicit_context_ids_do_not_collide_across_projects(self):
        store = SkillStore(self.root/'state', self.root/'settings')
        context = {'sessions': [{'messages': [{'role': 'user', 'text': '我希望完整理解这里的会话。'}]}]}
        first = store.prepare(self.root/'one', history='off', external='off', context=context)
        second = store.prepare(self.root/'two', history='off', external='off', context=context)
        self.assertNotEqual(first['sessions'][0]['id'], second['sessions'][0]['id'])

    def test_valid_observations_survive_bad_siblings_without_claiming_completion(self):
        source=self.source([{'role':'user','text':'请解释模型路由和缓存失效的具体机制。'}])
        def model(prompt,schema,stage):
            c=json.loads(prompt.split('\n')[-1])['chunks'][0]
            good=observation(c['messages'][0])
            bad={**good,'evidence':[{'messageId':c['messages'][0]['messageId'],'quote':'invented quote'}]}
            return {'chunks':[{'chunkId':c['chunkId'],'observations':[good,bad]}]},'fake'
        report=self.memory.analyze([source],DEFAULTS,model,max_calls=1)
        self.assertTrue(report['errors'])
        restarted=SessionContext(self.memory.directory)
        cached=restarted.cached(source,DEFAULTS)
        self.assertEqual(len(cached['observations']),1)
        self.assertFalse(cached['coverage']['complete'])
        self.assertGreater(report['pending'],0)
        with patch('tide.sessions.session_context.time.time',return_value=time.time()+4000):
            repaired=restarted.analyze([source],DEFAULTS,self.empty_model,max_calls=1)
        self.assertEqual(repaired['calls'],1)
        self.assertTrue(restarted.cached(source,DEFAULTS)['coverage']['complete'])
        self.assertEqual(restarted.cached(source,DEFAULTS)['observations'],[])

    def test_recommendation_origin_without_user_messages_rejects_cleanly_without_type_error(self):
        assistant_only = identify({'id': 'session-rec', 'source': 'Codex', 'title': 'Assistant only',
                                   'cwd': str(self.root), 'origin': 'recommendation',
                                   'messages': [{'role': 'assistant', 'text': 'Here is an explanation of ocean tides.'}]})
        chunk = chunks(assistant_only)[0]
        bad = {'kind': 'interest', 'subject': 'Ocean tides', 'text': 'Understand ocean tides',
               'keywords': ['ocean tides'], 'level': 'unknown',
               'evidence': [{'messageId': chunk['messages'][0]['messageId'], 'quote': 'explanation of ocean tides'}]}
        with self.assertRaises(ValueError):
            SessionContext.validate([bad], chunk, assistant_only)

    def test_assistant_continuation_chunk_ignores_redundant_before_context_echo(self):
        source = self.source([
            {'role': 'user', 'text': 'Collect English community feedback on GTA 6.'},
            {'role': 'assistant', 'text': 'Detailed plan and intermediate notes. ' * 400},
        ])
        all_chunks = chunks(source)
        self.assertGreaterEqual(len(all_chunks), 2)
        tail_chunk = all_chunks[-1]
        self.assertFalse(any(m['role'] == 'user' for m in tail_chunk['messages']))
        user_msg = tail_chunk['before'][0]
        echo = observation(user_msg, 'goal', 'GTA 6 feedback', 'Collect English community feedback on GTA 6.')
        self.assertEqual(SessionContext.validate([echo], tail_chunk, source), [])

    def test_complete_parser_bounds_extreme_lines_without_unbounded_allocation(self):
        rows = [
            json.dumps({'type': 'session_meta', 'payload': {'id': 'huge-line', 'cwd': str(self.root)}}),
            json.dumps(row('user', 'x' * 500)),
            json.dumps(row('user', '保留正常长度的提问内容。')),
        ]
        raw = ('\n'.join(rows) + '\n').encode('utf-8')
        with patch('tide.sessions.session_parser.MAX_COMPLETE_LINE', 200):
            parsed = parse_session(io.BytesIO(raw), complete=True)
        self.assertEqual(len(parsed['messages']), 1)
        self.assertEqual(parsed['skippedLines'], 1)
        self.assertIn('保留正常长度', parsed['messages'][0]['text'])

    def test_recent_assistant_tail_completes_before_old_archive_user_chunks(self):
        from datetime import datetime, timezone
        now = time.time()
        recent = identify({
            'id': 'recent-sess', 'cwd': str(self.root / 'recent'),
            'updated': datetime.fromtimestamp(now - 2 * 86400, timezone.utc).isoformat(),
            'messages': [
                {'role': 'user', 'text': 'Evaluate the merge request side effects carefully.',
                 'timestamp': datetime.fromtimestamp(now - 2 * 86400, timezone.utc).isoformat()},
                {'role': 'assistant', 'text': 'Detailed verification checklist and findings. ' * 500},
            ],
        })
        old_archive = identify({
            'id': 'old-sess', 'cwd': str(self.root / 'archive'),
            'updated': datetime.fromtimestamp(now - 60 * 86400, timezone.utc).isoformat(),
            'messages': [
                {'role': 'user', 'text': 'Discuss legacy historical migration approach from two months ago.',
                 'timestamp': datetime.fromtimestamp(now - 60 * 86400, timezone.utc).isoformat()},
            ],
        })
        self.assertGreaterEqual(len(chunks(recent)), 2)
        seen_order = []
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            for c in payload['chunks']:
                has_user = any(m['role'] == 'user' for m in c['messages'])
                seen_order.append((c['project'], has_user))
            return self.empty_model(prompt, schema, stage)
        # First chunk: recent user intent.
        self.memory.analyze([recent, old_archive], DEFAULTS, model, max_calls=1, max_chunks_per_call=1)
        # Second chunk: recent assistant tail completes BEFORE 60-day-old archive user chunk!
        self.memory.analyze([recent, old_archive], DEFAULTS, model, max_calls=1, max_chunks_per_call=1)
        self.assertEqual(seen_order[0], (str(self.root / 'recent'), True))
        self.assertEqual(seen_order[1], (str(self.root / 'recent'), False))

    def test_legacy_v2_prompt_migration_preserves_existing_cached_chunks(self):
        from tide.sessions.session_context import ANALYSIS_VERSION, LEGACY_V2_PROMPT, SCHEMA, digest
        source = self.source([{'role': 'user', 'text': 'Compare WAL checkpoint latencies across SQLite versions.'}])
        chunk = chunks(source)[0]
        old_ns = digest([ANALYSIS_VERSION, LEGACY_V2_PROMPT, SCHEMA,
                         {'recommendationPreferences': DEFAULTS.get('recommendationPreferences')}])
        obs = SessionContext.validate(
            [observation(chunk['messages'][0], 'interest', 'SQLite WAL checkpoints', chunk['messages'][0]['text'])],
            chunk, source,
        )
        with self.memory.db() as db:
            db.execute(
                'INSERT OR REPLACE INTO analyses VALUES (?,?)',
                (old_ns + chunk['chunkId'], json.dumps(obs, ensure_ascii=False)),
            )
            db.commit()
        cov = self.memory.coverage([source], DEFAULTS)
        self.assertEqual(cov['analyzed'], 1)
        cached = self.memory.cached(source, DEFAULTS)
        self.assertTrue(cached['coverage']['complete'])
        self.assertEqual(len(cached['observations']), 1)

    def test_multi_chunk_transport_failure_splits_once_and_persists_recovered_chunks(self):
        from tide.core.providers import InvalidStructuredResult
        s1 = identify({'id': 'split-a', 'source': 'Codex', 'title': 'WAL', 'cwd': str(self.root),
                       'origin': 'organic', 'updated': '2026-10-18T00:00:00Z',
                       'messages': [{'role': 'user', 'text': 'Evaluate SQLite WAL contention under concurrent writers.'}]})
        s2 = identify({'id': 'split-b', 'source': 'Codex', 'title': 'Rust', 'cwd': str(self.root),
                       'origin': 'organic', 'updated': '2026-10-18T00:00:00Z',
                       'messages': [{'role': 'user', 'text': 'Benchmark Rust async cancellation propagation across tasks.'}]})
        seen = []
        def flaky_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            cids = [c['chunkId'] for c in payload['chunks']]
            seen.append(cids)
            if len(cids) >= 2:
                raise InvalidStructuredResult('Provider emitted broken JSON for multi-chunk batch')
            chunk = payload['chunks'][0]
            msg = chunk['messages'][0]
            return {'chunks': [{'chunkId': chunk['chunkId'], 'observations': [
                observation(msg, 'interest', f'Topic for {chunk["chunkId"][:6]}', msg['text'])
            ]}]}, 'fixture'
        report = self.memory.analyze([s1, s2], DEFAULTS, flaky_model, max_calls=1, max_chunks_per_call=2)
        # Initial 2-chunk call failed -> split into two 1-chunk retries and recovered both.
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(seen[0]), 2)
        self.assertEqual([len(seen[1]), len(seen[2])], [1, 1])
        self.assertEqual(report['analyzed'], 2)
        self.assertEqual(self.memory.coverage([s1, s2], DEFAULTS)['analyzed'], 2)

    def test_understanding_prompt_forbids_third_person_memory_summary_narration(self):
        from tide.sessions.session_context import PROMPT
        self.assertIn('NEVER use third-person system or assistant perspective', PROMPT)
        self.assertIn('the memory summary reports', PROMPT)
        self.assertIn('notify the user', PROMPT)


if __name__ == '__main__':
    unittest.main()
