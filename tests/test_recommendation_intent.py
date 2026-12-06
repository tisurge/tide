"""Request semantics across cache, background generation and hosts."""
import time
import unittest
from unittest.mock import patch
from tide.core.feed_request import normalize_request, query_key, receipt_key
from tide.core.recommendation_intent import overlay, criteria
from tide.core.settings import SettingsStore, write_json
from tide.app.application import Application


class IntentTests(unittest.TestCase):
    def setUp(self):
        from test_skill_cache import CacheTests
        self.fixture = CacheTests(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store
        self.cfg = SettingsStore(self.store.settings_directory).get()
        self.request = normalize_request(self.fixture.request, self.cfg)

    def test_soft_context_keeps_shared_stock_but_receipt_freezes_arguments(self):
        a = {**self.request, 'currentContext':'bird migration navigation'}
        b = {**self.request, 'currentContext':'ceramics glazing temperature'}
        self.assertEqual(self.store.scope(a), self.store.scope(b))
        self.assertNotEqual(receipt_key(a,5),receipt_key(b,5))
        cards = self.fixture.seed(6)
        cards[4].update(title='bird migration navigation', presentation='magnetic navigation in migrating birds')
        self.store.save({'cards':cards})
        with patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('scan')), patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('model')):
            first = self.store.show(a,limit=1,request_id='intent-retry',refill=False)
            replay = self.store.show({**a,'agent':'traex'},limit=1,request_id='intent-retry',refill=False)
        self.assertEqual(first['cards'][0]['id'],cards[4]['id'])
        self.assertEqual(first['cards'],replay['cards'])
        with self.assertRaises(ValueError): self.store.show(b,limit=1,request_id='intent-retry',refill=False)
        self.assertEqual(len(self.store._inventory(self.store.state(), self.store.scope(self.request), time.time(), self.request)),5)

    def test_explicit_prose_is_a_constraint_never_silently_ignored(self):
        self.fixture.seed(6)
        r = normalize_request({**self.request,'userMessage':'Only bird migration research, no hardware.'},self.cfg)
        self.assertIn('userMessage',query_key(r))
        self.assertIn('userMessage',criteria(r))
        self.assertNotEqual(self.store.scope(r),self.store.scope(self.request))
        self.assertFalse(self.store.show(r,refill=False)['cards'])
        self.assertEqual(len(self.store.state()['exposures']),0)
        self.assertNotIn('userMessage',normalize_request({**self.request,'userMessage':'下一批'},self.cfg))

    def test_request_overlay_is_ephemeral_stable_and_shared_by_sourcing(self):
        original = {'version':'saved','items':[{'id':'old','kind':'interest','subject':'pottery'}]}
        r = {**self.request,'topics':['bird migration'], 'currentContext':'magnetic navigation', 'userMessage':'Compare evidence, no product ads.'}
        product = overlay(original,r)
        self.assertEqual(len(original['items']),1)
        self.assertEqual(product['version'],overlay(original,r)['version'])
        self.assertNotEqual(product['version'],original['version'])
        self.assertEqual(len(product['items']),3)
        self.assertFalse(any('product ads' in str(r['searchQueries']) for r in product['items'][:-1]))
        self.assertTrue(all(x['searchEligible'] for x in product['items'][:-1]))
        self.assertEqual(product['items'][0]['subject'],'bird migration')

    def test_constrained_cards_remain_reusable_for_later_general_delivery(self):
        cards = self.fixture.seed(1)
        cards[0].update(cacheScope=self.store.scope({**self.request,'userMessage':'birds only'}),baseScope=self.store.base_scope(self.request),language='zh-CN')
        self.store.save({'cards':cards})
        self.assertEqual(len(self.store.show(self.request,refill=False)['cards']),1)

    def test_host_language_is_independent_of_summary_or_terminal_and_never_overrides_explicit(self):
        app = Application(self.store.settings_directory, self.store.directory)
        app.settings.set('defaults.language','auto')
        r = {'history':'off','locale':'en-US','currentContext':'LLM inference','conversationLanguage':'zh-CN'}
        self.assertEqual(app.request(r)['language'],'zh-CN')
        self.assertEqual(app.request({**r,'language':'en'})['language'],'en')
        for key in ('userMessage','currentContext'):
            with self.assertRaises(ValueError): app.request({key:['invalid']})

    def test_new_background_is_not_suppressed_by_old_full_stock_cooldown(self):
        from types import SimpleNamespace
        scope=self.store.scope(self.request);now=time.time()
        r={**self.request,'history':'all','currentContext':'new discussion'}
        state={'cards':[],'jobs':{scope:{'id':'previous','status':'completed','createdAt':now-10,'finishedAt':now-5,'request':{**r,'currentContext':'old discussion'}}}}
        self.store.save(state)
        job, claim = self.store.queue.prepare_enqueue(state,scope,r,now,1000)
        if claim is not None:
            job = self.store.queue.launch_prepared(claim, lambda _:SimpleNamespace(pid=1))
        self.assertEqual(job['status'],'queued')

    def test_same_intent_reaches_search_sampling_and_writer_without_extra_model_stage(self):
        import json
        from tide.recommendation.generation.skill_generation import generate
        app = Application(self.store.settings_directory,self.store.directory)
        r = app.request({**self.request,'external':'refresh','types':['knowledge'],
                         'topics':['bird migration'], 'userMessage':'Compare navigation mechanisms.',
                         'currentContext':'magnetic navigation in birds'})
        queries=[]
        class Discovery:
            def load(self): return {'items':[]}
            def search_connections(self,q):
                queries.extend(q)
                return {'items':[{'id':'birds','title':'Bird migration navigation',
                    'text':'An experiment compares magnetic and visual navigation in migrating birds.',
                    'url':'https://example.org/birds','source':'fixture','discoveryMethods':['search']}]}
        def forbidden(prompt,schema,stage):
            self.assertEqual(stage,'material-quality')
            from test_material_quality import approved_sources
            return approved_sources(json.loads(prompt.split('\n')[-1])),'fixture'
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            batch=self.store.prepare(r['project'],history='off',external='refresh',roots={},
                  discovery=Discovery(),analysis_model=forbidden,reserve_inputs=True,intent=r)
        self.assertEqual([m['id'] for m in batch['materials']],['birds'])
        self.assertTrue(any('bird' in str(q).lower() for q in queries),queries)
        self.assertTrue(all('bird' in str(q).lower() for q in queries), queries)
        self.assertFalse(any('magnetic navigation' == str(q) for q in queries), queries)
        self.assertTrue(batch['understanding']['items'][0]['transient'])
        saved=json.loads((self.store.settings_directory/'user-understanding.json').read_text())
        self.assertTrue(all(not p['items'] for p in saved.values()))
        calls=[]
        def writer(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]);calls.append(stage)
            self.assertEqual(payload['requestCriteria']['userMessage'],r['userMessage'])
            self.assertEqual(payload['currentContext'],r['currentContext'])
            return {'candidates':[],'rejected':[]},'fixture'
        writer.calls=[]
        generate(self.store,{'id':'fixture','request':r,'count':1},self.store.scope(r),model=writer,batch=batch)
        self.assertEqual(calls,['skill-refill'])

    def test_active_worker_remembers_latest_context_without_switching_its_backend(self):
        from types import SimpleNamespace
        import os
        now=time.time();scope=self.store.scope(self.request)
        a={**self.request,'currentContext':'old','execution':{'agent':'codex','provider':'codex'}}
        b={**self.request,'currentContext':'new','execution':{'agent':'traex','provider':'traex'}}
        state={'cards':[],'jobs':{}}
        self.store.save(state)
        first, claim1 = self.store.queue.prepare_enqueue(state,scope,a,now,0)
        if claim1 is not None:
            first = self.store.queue.launch_prepared(claim1, lambda _:SimpleNamespace(pid=os.getpid()))
        state = self.store.state()
        second, claim2 = self.store.queue.prepare_enqueue(state,scope,b,now+1,0)
        self.assertIsNone(claim2)
        self.store.save(state)
        self.assertEqual(first['id'],second['id'])
        job=next(iter(state['jobs'].values()))
        self.assertEqual(job['request']['execution']['agent'],'codex')
        self.assertEqual(job['pendingRequest']['currentContext'],'new')
        self.assertNotIn('pendingRequest',second)

    def test_entirely_unrelated_stock_is_a_contextual_miss_not_consumed_or_deleted(self):
        self.fixture.seed(5)
        r={**self.request,'currentContext':'SFT reinforcement learning reward generalization'}
        result=self.store.show(r,refill=False)
        self.assertFalse(result['cards'])
        self.assertFalse(self.store.state()['exposures'])
        self.assertEqual(len(self.store.show(self.request,refill=False)['cards']),5)

    def test_low_value_candidate_cannot_fill_the_batch_even_with_valid_citations(self):
        from test_skill import CONTEXT,MATERIALS,candidate
        from tide.recommendation.generation.skill_generation import generate
        batch=self.store.prepare(self.request['project'],history='off',external='off',context=CONTEXT,materials=MATERIALS)
        row=candidate(batch);row['value']=.4
        def model(prompt,schema,stage):
            if stage=='material-quality':
                import json
                from test_material_quality import approved_sources
                return approved_sources(json.loads(prompt.split('\n')[-1])),'fixture'
            return {'candidates':[row],'rejected':[]},'fixture'
        model.calls=[]
        result=generate(self.store,{'id':'fixture','request':self.request,'count':1},self.store.scope(self.request),model=model,batch=batch)
        self.assertEqual(result['generated'],0)

    def test_search_keeps_domain_when_one_detail_is_not_publicly_searchable(self):
        from tide.sources.social_discovery import connection_queries,QueryGuard
        from tide.sessions.user_understanding import profiles
        product=overlay({'items':[],'version':'v'},{'currentContext':'大模型训练与评测：SFT、强化学习 RL、奖励设计和泛化。'})
        queries=connection_queries(profiles(product),guard=QueryGuard())
        self.assertIn('大模型训练与评测',queries)
        self.assertFalse(any('SFT' in q for q in queries))
        private=overlay({'items':[],'version':'v'},{'currentContext':'secret-project routing：quality tradeoffs'})
        self.assertFalse(connection_queries(profiles(private),guard=QueryGuard(names=['secret-project'])))

    def test_terminal_task_synonyms_are_canonical_but_unknown_states_stay_invalid(self):
        from tide.sessions.session_context import SessionContext,identify,chunks
        source=identify({'id':'task-finish','source':'Codex','cwd':str(self.fixture.root),'messages':[{'role':'user','text':'The bird observation map is finished and all locations are verified.'}]})
        message=source['messages'][0]
        action={'existingWorkId':'','recommendable':True,'subject':'bird observation map','title':'Bird map','summary':'The map is finished.','nextStep':'','condition':'','notBefore':'','status':'completed','certainty':'confirmed'}
        row={'kind':'goal','subject':'Bird map','text':'User finished the map.','keywords':[],'level':'unknown','action':action,'evidence':[{'messageId':message['messageId']}]}
        for raw,expected in [('completed','done'),('canceled','cancelled')]:
            checked=SessionContext.validate([{**row,'action':{**action,'status':raw}}],chunks(source)[0],source)
            self.assertEqual(checked[0]['action']['status'],expected)
        for status in ('maybe finished', ['done']):
            with self.assertRaises(ValueError):
                SessionContext.validate([{**row,'action':{**action,'status':status}}],chunks(source)[0],source)

    def test_bilingual_context_matches_editorial_metadata_and_stays_ahead_with_diversity(self):
        cards = self.fixture.seed(15)
        for i, c in enumerate(cards):
            c['editorialReview'] = {'version': 1, 'priority': 'standout' if i == 12 else 'useful',
                                    'topic': f'unrelated-{i}', 'entity': '', 'concept': f'concept-{i}'}
        # Card 8 has plain Chinese prose without English jargon, but canonical English editorialReview metadata.
        cards[8]['title'] = '用小模型草拟候选词，为什么能省下近半生成等待'
        cards[8]['hook'] = '在低并发请求下，先并行验证草稿词再一次性接受，能显著缩短首字之后的整体耗时。'
        cards[8]['presentation'] = cards[8]['title'] + '\n\n' + cards[8]['hook']
        cards[8]['editorialReview'] = {'version': 1, 'priority': 'useful',
                                       'topic': 'LLM inference', 'entity': '', 'concept': 'speculative decoding latency'}
        self.store.save({'cards': cards})
        contextual = {**self.request, 'currentContext': '讨论 speculative decoding 与 LLM inference latency 优化'}
        delivered = self.store.show(contextual, limit=5, refill=False)
        self.assertEqual(len(delivered['cards']), 5)
        self.assertEqual(delivered['cards'][0]['id'], cards[8]['id'])

    def test_behavioral_feedback_generalizes_via_editorial_topics_and_interests(self):
        from tide.recommendation.reading.behavior_feedback import FeedbackIndex
        liked = {
            'id': 'c-liked', 'title': '为什么古代陶器表面会出现冰裂纹', 'hook': '釉层与胎体冷却收缩率不同，形成细密裂纹。',
            'behaviorSignal': 1.0, 'interestIds': ['int-ceramics'],
            'editorialReview': {'topic': 'ceramic glaze', 'entity': '', 'concept': 'crazing thermal expansion'},
            'externalReferences': [{'source': 'a.org'}],
        }
        same_interest_english = {
            'id': 'c-next', 'title': 'Kiln atmosphere and iron reduction colors',
            'hook': 'Reducing oxygen changes iron oxide into celadon green.',
            'interestIds': ['int-ceramics'],
            'editorialReview': {'topic': 'ceramic glaze', 'entity': '', 'concept': 'iron reduction'},
            'externalReferences': [{'source': 'b.org'}],
        }
        stopword_noise = {
            'id': 'c-noise', 'title': '为什么我们可以通过这个方法进行分析',
            'hook': '因为如果这样进行，就可以没有问题。',
            'interestIds': ['int-other'],
            'editorialReview': {'topic': 'office workflow', 'entity': '', 'concept': 'meeting notes'},
            'externalReferences': [{'source': 'c.org'}],
        }
        idx = FeedbackIndex([liked])
        self.assertGreater(idx.adjustment(same_interest_english)['parts']['topic'], 0)
        self.assertEqual(idx.adjustment(stopword_noise)['parts']['topic'], 0)
        self.assertGreater(idx.adjustment(same_interest_english)['score'], idx.adjustment(stopword_noise)['score'])
