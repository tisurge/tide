"""Cold scheduling must improve progress without weakening evidence or source rules."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from tide.app.application import Application
from tide.recommendation.generation.skill_generation import prepare_batches, generate_shards, generate


class SchedulingTests(unittest.TestCase):
    def test_transport_limits_preserve_codex_and_warm_batching(self):
        from tide.core.providers import understanding_limits
        self.assertEqual(understanding_limits({'provider':'traex'},True),
                         {'max_chunks_per_call':1,'stage':'session-understanding-bootstrap'})
        for provider,cold in [('codex',True),('api',True),('traex',False)]:
            self.assertEqual(understanding_limits({'provider':provider},cold),
                             {'max_chunks_per_call':None,'stage':'session-understanding'})

    def test_failed_initial_understanding_is_resumable_without_unrelated_fallback(self):
        from tide.recommendation.generation.skill_generation import generate_wave
        from tide.recommendation.generation.evidence_preparation import UnderstandingUnavailable
        with patch('tide.recommendation.generation.skill_generation.prepare_batches',
                   side_effect=UnderstandingUnavailable('analysis timed out')):
            result=list(generate_wave(self.store, {'request':self.request,'count':3},self.scope))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['generated'],0)
        self.assertTrue(result[0]['understandingRetry'])
        self.assertEqual(result[0]['failure']['stage'],'prepare')

    def test_cold_preparation_reuses_inflight_understanding(self):
        from concurrent.futures import Future
        pending=Future()
        self.store._understanding_future=pending
        context={'sessions':[{'messages':[{'role':'user','text':'Explain ocean currents.'}]}]}
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch('tide.sessions.session_context.SessionContext.analyze',side_effect=AssertionError('duplicate analysis')):
            run=executor.submit(self.store.prepare,self.request['project'],history='off',external='off',
                context=context,reserve_inputs=True,analysis_model=object(),understanding_executor=executor)
            pending.set_result(({'calls':1,'analyzed':1,'errors':[]},{'items':[],'version':'empty'}))
            batch=run.result(timeout=5)
        self.assertEqual(batch['sessionAnalysis']['calls'],1)
        self.assertIsNone(self.store._understanding_future)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.app=Application(Path(tmp.name));self.store=self.app.feed
        self.request=self.app.request({'project':tmp.name,'history':'off','external':'off','types':['knowledge'],'count':3})
        self.scope=self.store.scope(self.request)

    def test_every_prepared_excerpt_reaches_one_bounded_writer(self):
        materials=[{'title':'Observation '+str(i),'source':'fixture','url':'https://example.org/'+str(i),
                    'text':'A supported observation with context and a concrete result. '+str(i)} for i in range(20)]
        request={**self.request,'materials':{'materials':materials}}
        from test_material_quality import approved_sources
        import json
        with patch('tide.core.providers.ModelClient.__call__',side_effect=lambda prompt,schema,stage:(approved_sources(json.loads(prompt.split('\n')[-1])),'fixture')):
            parts=prepare_batches(self.store,{'id':'test','createdAt':time.time(),'request':request},self.store.scope(request),[4,4])
        ids=[m['id'] for part in parts for m in part['materials']]
        self.assertEqual(len(ids),20);self.assertEqual(len(set(ids)),20)
        self.assertEqual([len(p['materials']) for p in parts],[7,7,6])
        self.assertEqual(sum(p['limit'] for p in parts),8)

    def test_search_first_defers_feed_fetch_and_preserves_real_search_provenance(self):
        rss={'id':'rss','title':'Feed story','text':'A substantive feed excerpt.','url':'https://example.org/feed','discoveryMethods':['subscription']}
        search={**rss,'id':'search','title':'Search story','url':'https://example.org/search','discoveryMethods':['search']}
        calls=[]
        corpus=SimpleNamespace(cached=lambda:{'items':[rss]},
            load=lambda:(calls.append('feeds') or {'items':[rss]}),
            discover_open=lambda:(calls.append('search') or {'items':[search]}))
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            first=self.store.prepare(self.request['project'],history='off',external='refresh',
                discovery=corpus,reserve_inputs=True,intent={'_prioritizeSearch':True})
            self.assertEqual(calls,['search'])
            self.assertEqual([m['id'] for m in first['materials']],['search'])
            from tide.recommendation.generation.material_pool import MaterialPool
            MaterialPool(self.app.directory).finish(first['materials'],first['poolOwner'],failed=True)
            self.store.prepare(self.request['project'],history='off',external='refresh',discovery=corpus)
        self.assertIn('feeds',calls)

    def test_next_batch_starts_while_an_earlier_writer_is_blocked(self):
        job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=__import__('os').getpid()))
        self.store.job_update(job['id'],expected='queued',status='running')
        advanced=threading.Event();lock=threading.Lock();ready=[0];preparations=[]
        def part(name):return {'id':name,'limit':1,'sessions':[], 'materials':[{'id':name}]}
        def prepare(store, job, scope, counts):
            preparations.append(job)
            if len(preparations)==1:return [part('slow'),part('fast-a'),part('fast-b')]
            self.assertEqual(set(job['request']['_triedMaterialIds']),{'slow','fast-a','fast-b'})
            return [part('next')]
        def generate(store, job, scope, client, batch):
            if batch['id']=='slow':
                self.assertTrue(advanced.wait(5),'A slow sibling blocked the next batch')
            if batch['id']=='next':advanced.set()
            with lock:ready[0]+=1
            return {'generated':1,'materialIds':[batch['id']]}
        with patch('tide.recommendation.generation.skill_generation.prepare_batches',side_effect=prepare), \
             patch('tide.recommendation.generation.skill_generation.generate',side_effect=generate), \
             patch('tide.recommendation.generation.skill_generation.ModelClient',return_value=SimpleNamespace(calls=[])), \
             patch.object(self.store,'_inventory',side_effect=lambda *a,**kw:[{}]*ready[0]):
            results=list(generate_shards(self.store,{**job,'request':self.request,'count':3,'bootstrap':True},self.scope))
        self.assertTrue(advanced.is_set());self.assertEqual(len(preparations),2)
        self.assertEqual(sum(r['generated'] for r in results),4)

    def test_low_stock_cached_rss_writes_while_search_prepares_only_the_remainder(self):
        from tide.core.settings import write_json
        from tide.sources.material_quality import decision
        from test_material_quality import approved_sources
        request = {**self.request, 'external': 'refresh'}
        job = {'id': 'low-stock', 'count': 5, 'lowStock': True, 'request': request}
        state = self.store.state()
        state['exposures'] = [{'id': str(i), 'title': str(i), 'sourcePolicyVersion': 2,
                               'acquisition': ['search']} for i in range(5)]
        self.store.save(state)
        def material(i, method):
            item = {'id': str(i), 'title': 'Study ' + str(i), 'url': 'https://example.org/' + str(i),
                    'text': 'An experiment with concrete evidence about ocean tides. ' + str(i),
                    'discoveryMethods': [method]}
            item['materialQuality'] = decision(approved_sources([item])['reviews'][0], item['text'])
            return item
        subscriptions = [material(i, 'subscription') for i in range(2)]
        search_items = [material(i, 'search') for i in range(2, 5)]
        search_started, release_search = threading.Event(), threading.Event()
        def search():
            search_started.set()
            self.assertTrue(release_search.wait(10))
            return {'items': search_items}
        corpus = SimpleNamespace(cached=lambda: {'items': subscriptions}, discover_open=search,
                                 load=lambda: self.fail('Ready articles waited on a publisher'))
        written = []
        def write(store, shard_job, scope, client, batch):
            if batch['supply']['partialReadyCache']:
                self.assertTrue(search_started.wait(10))
            written.append((shard_job['count'], [m['id'] for m in batch['materials']]))
            return {'generated': shard_job['count']}
        with patch('tide.recommendation.generation.skill_generation.build_discovery_store',
                   return_value=corpus), \
             patch('tide.recommendation.generation.skill_generation.generate', side_effect=write):
            results = generate_shards(self.store, job, self.store.scope(request))
            try:
                first = next(results)
                self.assertIn(first['generated'], (1, 2))
                self.assertTrue(search_started.is_set())
            finally:
                release_search.set()
            self.assertEqual(first['generated'] + sum(r['generated'] for r in results), 5)
        self.assertEqual(sorted(mid for _, ids in written for mid in ids), list('01234'))

    def test_held_subscription_makes_replenishment_search_only(self):
        from tide.core.settings import write_json
        state = self.store.state()
        state['exposures'] = [
            {'id': str(i), 'acquisition': ['subscription' if i >= 6 else 'search'],
             'sourcePolicyVersion': 2} for i in range(9)]
        self.store.save(state)
        request = {**self.request, 'external': 'refresh'}
        job = {'id': 'held', 'lowStock': True, 'bootstrap': True, 'request': request}
        held = {'id': 'held-rss', 'acquisition': ['subscription']}
        item = {'id': 'rss', 'title': 'AI research', 'url': 'https://example.org/rss',
                'text': 'A measured effect and its explanation.', 'discoveryMethods': ['subscription']}
        searched = []
        corpus = SimpleNamespace(cached=lambda: {'items': [item]},
                                 discover_open=lambda: (searched.append(True) or {'items': []}))
        with patch.object(self.store, '_inventory', return_value=[held]), patch(
                'tide.recommendation.generation.skill_generation.build_discovery_store', return_value=corpus):
            parts = prepare_batches(self.store, job, self.store.scope(request), [4, 1])
        self.assertTrue(searched)
        self.assertEqual(parts[0]['materials'], [])

    def test_reserve_wave_leaves_approved_sources_available_for_fast_delivery(self):
        import json
        from test_material_quality import approved_sources
        items = [{'id': str(i), 'url': 'https://example.org/' + str(i), 'title': 'Study ' + str(i),
                  'text': 'An experiment measured a change in ocean circulation. ' + str(i),
                  'discoveryMethods': ['search']} for i in range(9)]
        corpus = SimpleNamespace(cached=lambda: {'items': items}, load=lambda: {'items': items})
        def review(prompt, schema, stage):
            return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
        def prepare(intent, model):
            return self.store.prepare(self.request['project'], history='off', external='refresh',
                                      reserve_inputs=True, discovery=corpus, limit=3, analysis_model=model, intent=intent)
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items):
            regular = prepare({'_materialReserve': 3}, review)
            fast = prepare({'_lowStockFast': True}, lambda *a, **kw: self.fail('Repeated a source quality review'))
        self.assertEqual(len(regular['materials']), 6)
        self.assertEqual(len(fast['materials']), 3)
        self.assertTrue({m['id'] for m in regular['materials']}.isdisjoint(m['id'] for m in fast['materials']))

    def test_one_missing_card_screens_alternative_cached_excerpts_in_one_call(self):
        import json
        from test_material_quality import approved_sources
        items = [{'id': str(i), 'url': 'https://example.org/' + str(i), 'title': 'Study ' + str(i),
                  'text': 'A researcher compared the observed outcomes of two interventions. ' + str(i),
                  'discoveryMethods': ['search']} for i in range(3)]
        sizes = []
        def review(prompt, schema, stage):
            rows = json.loads(prompt.split('\n')[-1])
            sizes.append(len(rows))
            result = approved_sources(rows)
            for r in result['reviews'][:-1]:
                r['verdict'] = 'low_value'
            return result, 'fixture'
        corpus = SimpleNamespace(cached=lambda: {'items': items})
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items):
            batch = self.store.prepare(self.request['project'], history='off', external='refresh',
                reserve_inputs=True, discovery=corpus, limit=1, analysis_model=review,
                intent={'_lowStockFast': True, '_prioritizeSearch': True})
        self.assertEqual(sizes, [3])
        self.assertEqual(len(batch['materials']), 1)

    def test_rejected_cache_pass_recovers_with_full_search_batch(self):
        request = {**self.request, 'external': 'refresh'}
        job = {'id': 'recover', 'count': 3, 'lowStock': True, 'request': request}
        empty = {'id': 'empty', 'sessions': [], 'materials': [], 'limit': 0,
                 'screenedMaterialIds': ['weak'], 'supply': {'partialReadyCache': True}}
        def prepare(store, next_job, scope, counts):
            self.assertTrue(next_job['searchRemainder'])
            self.assertEqual(sum(counts), 3)
            self.assertIn('weak', next_job['request']['_triedMaterialIds'])
            return [{'id': 'fresh', 'limit': 3, 'sessions': [], 'materials': [{'id': 'new'}]}]
        with patch('tide.recommendation.generation.skill_generation.prepare_batches', side_effect=prepare), patch(
                'tide.recommendation.generation.skill_generation.generate', return_value={'generated': 3}) as writer:
            results = list(generate_shards(self.store, job, self.store.scope(request), parts=[empty]))
        self.assertEqual(results, [{'generated': 3}])
        writer.assert_called_once()

    def test_first_batch_can_prepare_an_rss_card_for_a_later_slot(self):
        from tide.sources.material_quality import decision
        from test_material_quality import approved_sources
        item = {'id':'rss', 'title':'A study', 'url':'https://example.org/rss',
                'text':'An experiment with a concrete observation.', 'discoveryMethods':['subscription']}
        item['materialQuality'] = decision(approved_sources([item])['reviews'][0], item['text'])
        request = {**self.request, 'external':'refresh', 'count':5}
        job = {'id':'first-batch', 'count':5, 'bootstrap':True, 'lowStock':True, 'request':request}
        corpus = SimpleNamespace(cached=lambda: {'items':[item]},
                                 discover_open=lambda: self.fail('Search blocked the first writer'))
        with patch('tide.recommendation.generation.skill_generation.build_discovery_store',
                   return_value=corpus):
            parts = prepare_batches(self.store, job, self.store.scope(request), [4, 1])
        self.assertEqual([m['id'] for part in parts for m in part['materials']], ['rss'])
        self.assertTrue(parts[0]['supply']['partialReadyCache'])
        self.assertEqual(sum(p['limit'] for p in parts), 1)

    def test_empty_knowledge_batch_does_not_call_a_writer(self):
        job={'id':'empty','createdAt':time.time(),'request':self.request,'count':3}
        batch={'materials':[], 'supply':{'sampled':0,'understandingPending':3}, 'sessions':[]}
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('Empty writer')):
            result=generate(self.store,job,self.scope,batch=batch)
        self.assertEqual(result['shortfallCode'],'batch_empty')
        self.assertEqual(result['calls'],[])
        self.assertEqual(result['supply']['understandingPending'],3)

    def test_exhausted_search_uses_new_public_supply_but_keeps_hard_requests_focused(self):
        calls=[]
        source={'id':'spent','title':'Bird navigation','text':'Bird navigation in a controlled experiment.',
                'url':'https://example.org/spent','discoveryMethods':['search']}
        extra={**source,'id':'fresh','url':'https://example.org/fresh'}
        corpus=SimpleNamespace(load=lambda:{'items':[]},
            search_connections=lambda queries:{'items':[source]},
            discover_open=lambda:(calls.append('explore') or {'items':[extra]}))
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            def prepare(intent,exclude=()):
                return self.store.prepare(self.request['project'],history='off',external='refresh',
                    discovery=corpus,analysis_model=object(),reserve_inputs=False,
                    exclude_material_ids=exclude,intent=intent)
            soft={'currentContext':'bird navigation'}
            first=prepare(soft);self.assertEqual([m['id'] for m in first['materials']],['spent'])
            self.assertEqual(calls,[])
            next_batch=prepare(soft,['spent'])
            self.assertEqual([m['id'] for m in next_batch['materials']],['fresh'])
            self.assertEqual(calls,['explore'])
            constrained=prepare({'topics':['bird navigation']},['spent'])
            self.assertEqual(constrained['materials'],[])
            self.assertEqual(calls,['explore'])

    def test_cold_search_overlaps_last_analysis_without_losing_coverage(self):
        searched=threading.Event();completed=[]
        item={'kind':'interest','subject':'Ocean tides','text':'Ocean tides',
              'keywords':['ocean tides'],'searchEligible':True}
        def build(*args):return {'items':[item] if len(completed)>=2 else [],'version':str(len(completed))}
        def analyze(*args,on_batch=None,**kwargs):
            for i in range(3):
                if i==2:self.assertTrue(searched.wait(5),'Search waited for the last analysis')
                completed.append(i);on_batch([])
            return {'calls':3,'errors':[]}
        def search(queries):searched.set();return {'items':[]}
        corpus=SimpleNamespace(cached=lambda:{'items':[]},search_connections=search)
        context={'sessions':[{'messages':[{'role':'user','text':'I want to understand ocean tides.'}]}]}
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch('tide.sessions.session_context.SessionContext.analyze',side_effect=analyze), \
             patch('tide.sessions.user_understanding.build',side_effect=build):
            batch=self.store.prepare(self.request['project'],history='off',external='refresh',context=context,
                reserve_inputs=True,discovery=corpus,analysis_model=object(),understanding_executor=executor,
                intent={'_prioritizeSearch':True})
            report,product=self.store._understanding_future.result(timeout=5)
        self.assertTrue(searched.is_set());self.assertEqual(report['calls'],3)
        self.assertEqual(product['version'],'3')

    def test_late_understanding_callback_survives_ready_source_selection(self):
        from test_material_quality import approved_sources
        from tide.sources.material_quality import decision
        release=threading.Event();completed=[]
        item={'kind':'interest','subject':'Ocean tides','text':'Ocean tides',
              'keywords':['ocean tides'],'searchEligible':True}
        material={'id':'ocean','url':'https://example.org/ocean','title':'Ocean discovery',
                  'text':'A surprising controlled observation about ocean circulation and its consequences.',
                  'discoveryMethods':['search']}
        material['materialQuality']=decision(approved_sources([material])['reviews'][0],material['text'])
        def build(*args):return {'items':[item] if len(completed)>=2 else [],'version':str(len(completed))}
        def analyze(*args,on_batch=None,**kwargs):
            for i in range(3):
                if i==2:self.assertTrue(release.wait(5))
                completed.append(i);on_batch([])
            return {'calls':3,'errors':[]}
        corpus=SimpleNamespace(cached=lambda:{'items':[]},search_connections=lambda queries:{'items':[material]})
        context={'sessions':[{'messages':[{'role':'user','text':'I want to understand ocean tides.'}]}]}
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch('tide.sessions.session_context.SessionContext.analyze',side_effect=analyze), \
             patch('tide.sessions.user_understanding.build',side_effect=build), \
             patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda rows,**kw:rows):
            try:
                batch=self.store.prepare(self.request['project'],history='off',external='refresh',context=context,
                    reserve_inputs=True,discovery=corpus,analysis_model=object(),understanding_executor=executor,
                    intent={'_prioritizeSearch':True})
                self.assertEqual(len(batch['materials']),1)
            finally:release.set()
            report,_=self.store._understanding_future.result(timeout=5)
        self.assertEqual(report['calls'],3)

    def test_single_material_does_not_create_empty_sibling_writer(self):
        from test_material_quality import approved_sources
        import json
        request={**self.request,'materials':{'materials':[{'title':'Observation','source':'fixture',
            'url':'https://example.org/one','text':'A supported observation with context and a concrete result.'}]}}
        with patch('tide.core.providers.ModelClient.__call__',side_effect=lambda prompt,schema,stage:(approved_sources(json.loads(prompt.split('\n')[-1])),'fixture')):
            parts=prepare_batches(self.store,{'id':'test','createdAt':time.time(),'request':request},self.store.scope(request),[4,4])
        self.assertEqual(len(parts),1)
        self.assertEqual(len(parts[0]['materials']),1)
        self.assertEqual(parts[0]['limit'],8)

    def test_empty_search_cooldown_skips_identical_speculative_preparations(self):
        from tide.recommendation.generation.skill_generation import generate_shards
        job = self.store.refill(self.request, launch=lambda _:SimpleNamespace(pid=__import__('os').getpid()))
        _, claimed = self.store.job_update(job['id'], status='running')
        part = {'id':'empty', 'limit':3, 'sessions':[], 'materials':[],
                'supply':{'sampled':0, 'searchRetryAt':time.time()+60}}
        with patch('tide.recommendation.generation.skill_generation.prepare_batches', return_value=[part]) as prepare, \
             patch('tide.recommendation.generation.skill_generation.generate', return_value={'generated':0}):
            results = list(generate_shards(self.store, {**claimed,'count':3,'bootstrap':True}, self.scope, parts=[part]))
        prepare.assert_not_called()
        self.assertEqual(len(results), 1)

    def test_all_writers_can_progress_without_waiting_for_background_understanding(self):
        from concurrent.futures import Future
        job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=__import__('os').getpid()))
        self.store.job_update(job['id'],expected='queued',status='running')
        self.store._understanding_future=Future()
        prepared=threading.Event();finished=threading.Event();calls=[]
        def prepare(*args):
            calls.append(1)
            prepared.set()
            return [{'id':'next','limit':1,'sessions':[],'materials':[{'id':'next'}]}]
        def writer(store,job,scope,client,batch):
            if batch['id']=='first':self.assertTrue(prepared.wait(3),'Preparation waited for writing')
            return {'generated':1,'materialIds':[batch['id']]}
        def run():
            try:
                list(generate_shards(self.store,{**job,'request':self.request,'count':3,'bootstrap':True},self.scope,
                    parts=[{'id':'first','limit':1,'sessions':[],'materials':[{'id':'first'}]}]))
            finally:finished.set()
        with patch('tide.recommendation.generation.skill_generation.prepare_batches',side_effect=prepare), \
             patch('tide.recommendation.generation.skill_generation.generate',side_effect=writer), \
             patch('tide.recommendation.generation.skill_generation.ModelClient',return_value=SimpleNamespace(calls=[])):
            thread=threading.Thread(target=run);thread.start()
            try:self.assertTrue(finished.wait(3),'Usable inputs waited for unrelated history')
            finally:self.store._understanding_future.set_result(None);thread.join(4)
        self.assertEqual(len(calls),2)

    def test_source_free_ideas_retry_only_on_changed_input_or_failure(self):
        request={**self.request,'types':['artifact']};scope=self.store.scope(request)
        job={'id':'ideas','createdAt':time.time(),'request':request,'count':3}
        batch={'materials':[],'sessions':[],'understanding':{'items':[
            {'kind':'interest','text':'Bird navigation','subject':'Bird navigation','keywords':['bird navigation']} ]}}
        with patch('tide.recommendation.generation.skill_generation._generate',return_value={'generated':0}) as writer:
            generate(self.store,job,scope,batch=batch)
            generate(self.store,job,scope,batch=batch)
            self.assertEqual(writer.call_count,1)
            changed={**batch,'understanding':{'items':[{'kind':'interest','text':'Ocean navigation','subject':'Ocean'}]}}
            writer.side_effect=RuntimeError('temporary transport error')
            with self.assertRaises(RuntimeError):generate(self.store,job,scope,batch=changed)
            writer.side_effect=None
            generate(self.store,job,scope,batch=changed)
            self.assertEqual(writer.call_count,3)

    def test_cold_interest_and_exploration_supply_overlap_without_widening_hard_requests(self):
        barrier=threading.Barrier(2);calls=[]
        def targeted(queries):
            calls.append('targeted');barrier.wait(3);return {'items':[]}
        def explore():
            calls.append('explore');barrier.wait(3);return {'items':[]}
        corpus=SimpleNamespace(cached=lambda:{'items':[]},search_connections=targeted,discover_open=explore)
        self.store.prepare(self.request['project'],history='off',external='refresh',discovery=corpus,
            analysis_model=object(),intent={'_prioritizeSearch':True,'currentContext':'Ocean navigation'})
        self.assertCountEqual(calls,['targeted','explore'])
        calls.clear()
        corpus.search_connections=lambda queries:(calls.append('targeted') or {'items':[]})
        self.store.prepare(self.request['project'],history='off',external='refresh',discovery=corpus,
            analysis_model=object(),intent={'_prioritizeSearch':True,'topics':['Ocean navigation']})
        self.assertEqual(calls,['targeted'])

    def test_cold_bootstrap_fans_out_shards_and_overlaps_idea_and_factual_postchecks(self):
        import json
        from test_material_quality import approved_sources
        from test_skill import CONTEXT, MATERIALS, candidate
        from tide.core.providers import ModelClient
        materials = [{'title': 'Observation '+str(i), 'source': 'fixture', 'url': 'https://example.org/'+str(i),
                      'text': 'A supported observation with context and a concrete result. '+str(i)} for i in range(12)]
        request = {**self.request, 'types': ['knowledge', 'artifact'], 'materials': {'materials': materials}}
        scope = self.store.scope(request)
        with patch('tide.core.providers.ModelClient.__call__',
                   side_effect=lambda prompt, schema, stage: (approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture')):
            parts = prepare_batches(self.store, {'id': 'boot', 'createdAt': time.time(), 'request': request, 'bootstrap': True},
                                    scope, [4, 4])
        self.assertEqual(len(parts), 3)
        self.assertEqual([len(p['materials']) for p in parts], [4, 4, 4])

        # Verify concurrent execution of editorial-review (ideas) and evidence-support (knowledge) on live ModelClient.
        zh_request = self.app.request({'project': self.request['project'], 'history': 'off', 'external': 'off',
                                       'types': ['knowledge', 'artifact'], 'language': 'zh-CN'})
        zh_scope = self.store.scope(zh_request)
        batch = self.store.prepare(zh_request['project'], history='off', external='off', context=CONTEXT, materials=MATERIALS)
        from tide.core.settings import write_json
        batch['cacheScope'] = zh_scope
        write_json(self.store.directory/'batches'/(batch['id']+'.json'), batch)
        knowledge = candidate(batch); knowledge.pop('why')
        artifact = candidate(batch, title='制作一个可交互的潮汐波形演示小工具', task=True)
        artifact.pop('why'); artifact['direction'] = '继续深挖'; artifact['externalReferences'] = []; artifact['task']['materials'] = 'context'
        barrier = threading.Barrier(2)
        def concurrent_cli(client, prompt, schema, stage='topics'):
            data = json.loads(prompt.split('\n')[-1])
            if stage == 'material-quality':
                return approved_sources(data), 'fixture'
            if stage == 'skill-refill':
                return {'candidates': [knowledge, artifact], 'rejected': []}, 'fixture'
            if stage == 'editorial-review':
                barrier.wait(timeout=3)
                from test_editorial import approved
                return approved(data), 'fixture'
            if stage == 'evidence-support':
                barrier.wait(timeout=3)
                return {'items': [{'index': c['index'], 'supported': True, 'reason': 'Supported.'} for c in data['candidates']]}, 'fixture'
            raise AssertionError('Unexpected stage: '+stage)
        with patch.object(ModelClient, '__call__', concurrent_cli):
            result = generate(self.store, {'id': 'parallel-checks', 'request': zh_request, 'count': 2}, zh_scope,
                              model=ModelClient({'provider': 'codex'}), batch=batch)
        self.assertEqual(result['generated'], 2)

    def test_multi_session_cold_understanding_spreads_across_parallel_call_slots(self):
        import json
        from tide.core.settings import DEFAULTS
        from tide.sessions.session_context import SessionContext, identify
        memory = SessionContext(self.app.directory/'parallel-context')
        sources = [identify({'id': f's-{i}', 'source': 'Codex', 'cwd': f'/proj-{i}',
                             'messages': [{'role': 'user', 'text': f'I want to study topic {i} in depth.'}]})
                   for i in range(3)]
        barrier = threading.Barrier(3)
        batch_sizes = []
        lock = threading.Lock()
        def parallel_model(prompt, schema, stage):
            chunks_in_call = json.loads(prompt.split('\n')[-1])['chunks']
            with lock:
                batch_sizes.append(len(chunks_in_call))
            barrier.wait(timeout=3)
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': []} for c in chunks_in_call]}, 'fixture'
        report = memory.analyze(sources, DEFAULTS, parallel_model, max_calls=3, on_batch=lambda _: None)
        self.assertEqual(report['calls'], 3)
        self.assertEqual(batch_sizes, [1, 1, 1])

    def test_substantive_sessions_precede_operational_oneliners_and_targeted_supply_leads_first_batch(self):
        import json
        from tide.core.settings import DEFAULTS
        from tide.sessions.session_context import SessionContext, identify
        now_iso = '2026-11-19T12:00:00+00:00'
        oneliner = identify({'id': 'op', 'source': 'Codex', 'cwd': '/proj-a',
                             'messages': [{'role': 'user', 'text': 'commit & push', 'timestamp': now_iso}]})
        substantive = identify({'id': 'sub', 'source': 'Codex', 'cwd': '/proj-b',
                                'messages': [{'role': 'user',
                                              'text': 'I want to compare LLM model routing strategies under tail-latency constraints.',
                                              'timestamp': now_iso}]})
        memory = SessionContext(self.app.directory/'substantive-priority')
        seen_projects = []
        def model(prompt, schema, stage):
            batch_chunks = json.loads(prompt.split('\n')[-1])['chunks']
            seen_projects.extend(c['project'] for c in batch_chunks)
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': []} for c in batch_chunks]}, 'fixture'
        memory.analyze([oneliner, substantive], DEFAULTS, model, max_calls=1, max_chunks_per_call=1)
        self.assertEqual(seen_projects, ['/proj-b'])

        # Targeted hits take priority over speculative open-exploration items in the first batch.
        targeted_items = [{'id': f't-{i}', 'url': f'https://targeted.org/{i}', 'title': f'Model routing study {i}',
                           'text': 'Detailed experiment on LLM routing accuracy and latency. '*6,
                           'discoveryMethods': ['search']} for i in range(10)]
        open_items = [{'id': f'o-{i}', 'url': f'https://open.org/{i}', 'title': f'Unrelated volcano {i}',
                       'text': 'General volcano island erosion observation over decades. '*6,
                       'discoveryMethods': ['search']} for i in range(10)]
        corpus = SimpleNamespace(
            cached=lambda: {'items': []},
            search_connections=lambda queries: {'items': targeted_items},
            discover_open=lambda: {'items': open_items},
        )
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items):
            batch = self.store.prepare(self.request['project'], history='off', external='refresh',
                                       discovery=corpus, limit=3, reserve_inputs=False, analysis_model=object(),
                                       intent={'_prioritizeSearch': True, 'currentContext': 'LLM model routing strategies'})
        self.assertTrue(batch['materials'])
        self.assertTrue(all(m['id'].startswith('t-') for m in batch['materials']))

    def test_low_stock_fast_lane_consumes_cached_ready_with_topic_and_fresh_interest_guards(self):
        import json
        from datetime import datetime, timezone
        from test_material_quality import approved_sources
        from tide.core.settings import write_json
        from tide.sources.material_quality import decision, fingerprint

        ready_items = []
        quality_map = {}
        for i in range(10):
            text = f'Measured systems benchmark {i} showing a concrete latency tradeoff under load. ' * 4
            item = {'id': f'ready-{i}', 'url': f'https://example.org/ready/{i}',
                    'title': f'Systems study {i}', 'text': text, 'discoveryMethods': ['search']}
            rev = approved_sources([item])['reviews'][0]
            if i == 0:
                rev['priority'] = 'standout'
            qual = decision(rev, text)
            quality_map[fingerprint(item)] = qual
            ready_items.append(item)
        write_json(self.store.settings_directory/'material-quality.json', quality_map)

        def fail_network(*_a, **_kw):
            self.fail('Low-stock fast lane waited on live feed load or search despite ready reserve')

        fast_corpus = SimpleNamespace(
            cached=lambda: {'items': ready_items},
            load=fail_network,
            search_connections=fail_network,
            discover_open=fail_network,
            query_status=lambda queries: {'hits': list(queries), 'inFlight': [], 'misses': []},
        )
        with patch('tide.sources.article_text.ArticleStore.enrich',
                   side_effect=lambda items, limit=12: items if limit == 0 or not items else fail_network()):
            batch = self.store.prepare(
                self.request['project'], history='off', external='refresh',
                discovery=fast_corpus, limit=6, reserve_inputs=True, analysis_model=fail_network,
                intent={'_lowStockFast': True})
        self.assertGreaterEqual(len(batch['materials']), 6)

        # Guardrail 1: Explicit --topic still performs live search instead of eating old cache.
        searched = []
        topic_corpus = SimpleNamespace(
            cached=lambda: {'items': ready_items},
            load=lambda: {'items': ready_items, 'errors': []},
            search_connections=lambda queries: (searched.append(list(queries)) or {'items': []}),
            discover_open=lambda: {'items': []},
            query_status=lambda queries: {'hits': [], 'inFlight': [], 'misses': list(queries)},
        )
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items):
            self.store.prepare(
                self.request['project'], history='off', external='refresh',
                discovery=topic_corpus, limit=4, reserve_inputs=True, analysis_model=object(),
                intent={'_lowStockFast': True, 'topics': ['Ocean navigation']})
        self.assertEqual(len(searched), 1)

        # Guardrail 2: A brand-new (<2h) unsearched user interest also triggers live search.
        searched.clear()
        fresh_now = datetime.now(timezone.utc).isoformat()
        fresh_product = {
            'version': 'v1',
            'privateTerms': [],
            'items': [{
                'id': 'int-fresh', 'kind': 'interest', 'subject': 'systems latency tradeoff',
                'text': 'Explore systems latency benchmark under load',
                'keywords': ['systems latency', 'latency benchmark'],
                'learningIntent': 'research', 'searchEligible': True, 'updated': fresh_now,
            }],
        }
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items), \
             patch('tide.sessions.user_understanding.build', return_value=fresh_product), \
             patch('tide.sources.material_quality.screen', side_effect=lambda items, *_a, **_kw: (items, {'calls': 0})):
            self.store.prepare(
                self.request['project'], history='off', external='refresh',
                discovery=topic_corpus, limit=4, reserve_inputs=True, analysis_model=object(),
                intent={'_lowStockFast': True})
        self.assertEqual(len(searched), 1)

    def test_empty_cold_bootstrap_skips_unscreened_raw_cache_and_preserves_zero_limit_calls(self):
        request = {**self.request, 'external': 'refresh', 'count': 5}
        job = {'id': 'cold-empty', 'count': 5, 'bootstrap': True, 'lowStock': True, 'request': request}
        raw_rss = {'id': 'raw-rss', 'title': 'Unreviewed teaser', 'url': 'https://example.org/raw',
                   'text': 'Unreviewed cached feed entry without materialQuality. ' * 4,
                   'discoveryMethods': ['subscription']}
        discovered = []
        corpus = SimpleNamespace(
            cached=lambda: {'items': [raw_rss]},
            discover_open=lambda: (discovered.append(True) or {'items': []}),
        )
        with patch('tide.recommendation.generation.skill_generation.build_discovery_store',
                   return_value=corpus), \
             patch('tide.sources.material_quality.screen',
                   side_effect=lambda *a, **kw: self.fail('Cold bootstrap stalled on unreviewed raw RSS cache')):
            parts = prepare_batches(self.store, job, self.store.scope(request), [4, 1])
        self.assertTrue(discovered)
        self.assertEqual(parts[0]['materials'], [])

        empty = {'id': 'empty', 'sessions': [], 'materials': [], 'limit': 0,
                 'analysisCalls': [{'stage': 'material-quality', 'seconds': 1.2}],
                 'screenedMaterialIds': ['unrev-1'], 'supply': {'partialReadyCache': True}}
        def prepare_next(store, next_job, scope, counts):
            self.assertIn('unrev-1', next_job['request']['_triedMaterialIds'])
            return [{'id': 'fresh', 'limit': 3, 'sessions': [], 'materials': [{'id': 'new'}]}]
        with patch('tide.recommendation.generation.skill_generation.prepare_batches', side_effect=prepare_next), \
             patch('tide.recommendation.generation.skill_generation.generate',
                   return_value={'generated': 3, 'calls': [{'stage': 'skill-refill', 'seconds': 2.0}], 'materialIds': ['new']}):
            results = list(generate_shards(self.store, {'id': 'rec', 'count': 3, 'lowStock': True, 'request': request},
                                           self.store.scope(request), parts=[empty]))
        self.assertEqual([c['stage'] for c in results[0]['calls']], ['material-quality', 'skill-refill'])
        self.assertEqual(results[0]['materialIds'], ['new', 'unrev-1'])

    def test_cold_empty_bootstrap_overlaps_open_discovery_and_releases_on_first_profile(self):
        explore_started = threading.Event()
        searched = threading.Event()
        completed = []
        item = {'kind': 'interest', 'subject': 'Ocean tides', 'text': 'Ocean tides',
                'keywords': ['ocean tides'], 'searchEligible': True}
        open_hit = {'id': 'open-1', 'url': 'https://example.org/tides', 'title': 'Ocean tide harmonics',
                    'text': 'Measured tidal resonance across shallow continental shelves. ' * 3,
                    'discoveryMethods': ['search']}
        from test_material_quality import approved_sources
        from tide.sources.material_quality import decision
        open_hit['materialQuality'] = decision(approved_sources([open_hit])['reviews'][0], open_hit['text'])

        def build(*_args):
            return {'items': [item] if len(completed) >= 1 else [], 'version': str(len(completed))}

        def analyze(*_args, on_batch=None, **_kwargs):
            self.assertTrue(explore_started.wait(3), 'Open exploration did not start alongside bootstrap understanding')
            completed.append(0)
            on_batch([])
            self.assertTrue(searched.wait(3), 'Targeted search waited for second bootstrap chunk despite first profile')
            completed.append(1)
            on_batch([])
            return {'calls': 2, 'errors': []}

        corpus = SimpleNamespace(
            cached=lambda: {'items': []},
            discover_open=lambda: (explore_started.set() or {'items': [open_hit]}),
            search_connections=lambda _q: (searched.set() or {'items': []}),
        )
        context = {'sessions': [{'messages': [{'role': 'user', 'text': 'I want to understand ocean tides.'}]}]}
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch('tide.sessions.session_context.SessionContext.analyze', side_effect=analyze), \
             patch('tide.sessions.user_understanding.build', side_effect=build), \
             patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda rows, **_kw: rows):
            batch = self.store.prepare(
                self.request['project'], history='off', external='refresh', context=context,
                reserve_inputs=True, discovery=corpus, analysis_model=object(),
                understanding_executor=executor,
                intent={'_prioritizeSearch': True, '_skipUnscreenedCache': True})
            report, _ = self.store._understanding_future.result(timeout=5)
        self.assertEqual([m['id'] for m in batch['materials']], ['open-1'])
        self.assertEqual(report['calls'], 2)

    def test_cold_non_prioritized_prepare_overlaps_corpus_load_with_understanding(self):
        load_started = threading.Event()
        load_calls = []
        completed = []
        item = {'kind': 'interest', 'subject': 'Distributed KV', 'text': 'Distributed KV',
                'keywords': ['distributed kv'], 'searchEligible': True}
        loaded_hit = {'id': 'rss-1', 'url': 'https://eng.example.org/kv', 'title': 'Distributed KV compaction',
                      'text': 'How LSM compaction latency spikes are eliminated with tiered writes. ' * 3,
                      'discoveryMethods': ['subscription']}
        from test_material_quality import approved_sources
        from tide.sources.material_quality import decision
        loaded_hit['materialQuality'] = decision(approved_sources([loaded_hit])['reviews'][0], loaded_hit['text'])

        def build(*_args):
            return {'items': [item] if len(completed) >= 1 else [], 'version': str(len(completed))}

        def analyze(*_args, on_batch=None, **_kwargs):
            self.assertTrue(load_started.wait(3), 'corpus.load() did not start alongside cold understanding')
            completed.append(0)
            on_batch([])
            completed.append(1)
            on_batch([])
            return {'calls': 2, 'errors': []}

        def load_fn():
            load_calls.append(1)
            load_started.set()
            return {'items': [loaded_hit]}

        corpus = SimpleNamespace(
            load=load_fn,
            cached=lambda: {'items': []},
            discover_open=lambda: {'items': []},
        )
        context = {'sessions': [{'messages': [{'role': 'user', 'text': 'Working on distributed KV storage.'}]}]}
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch('tide.sessions.session_context.SessionContext.analyze', side_effect=analyze), \
             patch('tide.sessions.user_understanding.build', side_effect=build), \
             patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda rows, **_kw: rows):
            batch = self.store.prepare(
                self.request['project'], history='off', external='refresh', context=context,
                reserve_inputs=True, discovery=corpus, analysis_model=object(),
                understanding_executor=executor,
                intent={})
            if self.store._understanding_future is not None:
                self.store._understanding_future.result(timeout=5)
        self.assertEqual(len(load_calls), 1)
        self.assertEqual([m['id'] for m in batch['materials']], ['rss-1'])

    def test_reserve_wave_reuses_ready_cached_materials_before_running_social_search(self):
        from test_material_quality import approved_sources
        from tide.core.settings import write_json
        from tide.sources.material_quality import decision, fingerprint
        ready_items = []
        quality_map = {}
        for i in range(6):
            text = f'Measured systems benchmark {i} demonstrating concrete latency tradeoffs under load. ' * 4
            item = {'id': f'reserve-ready-{i}', 'url': f'https://example.org/reserve/{i}',
                    'title': f'Reserve study {i}', 'text': text, 'discoveryMethods': ['search']}
            rev = approved_sources([item])['reviews'][0]
            quality_map[fingerprint(item)] = decision(rev, text)
            ready_items.append(item)
        write_json(self.store.settings_directory / 'material-quality.json', quality_map)

        def fail_search(*_a, **_kw):
            self.fail('Reserve wave should reuse sufficient ready cached materials instead of calling search_connections')

        corpus = SimpleNamespace(
            load=lambda: {'items': ready_items, 'errors': []},
            cached=lambda: {'items': ready_items, 'errors': []},
            search_connections=fail_search,
            discover_open=fail_search,
            query_status=lambda queries: {'hits': list(queries), 'inFlight': [], 'misses': []},
        )
        old_product = {
            'version': 'v1', 'privateTerms': [],
            'items': [{
                'id': 'int-old', 'kind': 'interest', 'subject': 'systems latency tradeoff',
                'text': 'Explore systems latency benchmark under load',
                'keywords': ['systems latency', 'latency benchmark'],
                'learningIntent': 'research', 'searchEligible': True,
                'updated': '2026-01-01T00:00:00+00:00',
            }],
        }
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **_kw: items), \
             patch('tide.sessions.user_understanding.build', return_value=old_product):
            batch = self.store.prepare(
                self.request['project'], history='off', external='refresh',
                discovery=corpus, limit=4, reserve_inputs=True, analysis_model=object(),
                intent={})
        self.assertGreaterEqual(len(batch['materials']), 4)

    def test_reserve_wave_consolidates_small_material_batches_and_skips_empty_duplicate_tasks_shard(self):
        from test_material_quality import approved_sources
        from tide.core.settings import write_json
        from tide.sources.material_quality import decision, fingerprint

        mats = []
        qmap = {}
        for i in range(3):
            text = f'Measured architecture benchmark {i} explaining cache partitioning tradeoffs under load. ' * 4
            m = {'id': f'cons-{i}', 'url': f'https://example.org/cons/{i}', 'title': f'Cache Study {i}',
                 'source': 'fixture', 'text': text, 'discoveryMethods': ['search']}
            rev = {**approved_sources([m])['reviews'][0], 'topic': f'Distinct Topic {i}', 'concept': f'c-{i}'}
            q = decision(rev, text)
            m['materialQuality'] = q
            qmap[fingerprint(m)] = q
            mats.append(m)
        write_json(self.store.settings_directory / 'material-quality.json', qmap)
        req = {**self.request, 'external': 'cached', 'types': ['knowledge']}
        scope = self.store.scope(req)
        corpus = SimpleNamespace(load=lambda: {'items': mats, 'errors': []}, cached=lambda: {'items': mats, 'errors': []})
        with patch('tide.recommendation.generation.skill_generation.build_discovery_store', return_value=corpus), \
             patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda rows, **_kw: rows):
            parts = prepare_batches(self.store, {'id': 'cons-job', 'count': 12, 'request': req}, scope, [4, 4, 4])
        # 3 materials on a reserve wave consolidate into 1 shard (not 3 single-material shards).
        self.assertEqual(len(parts), 1)
        self.assertEqual(len(parts[0]['materials']), 3)

        # Empty-materials reserve wave must not append a redundant second mode='tasks' shard.
        now = time.time()
        auto_req = self.app.request({'project': str(self.request['project']), 'history': 'all', 'external': 'off',
                                     'types': ['knowledge', 'artifact'], 'count': 5})
        auto_scope = self.store.scope(auto_req)
        state = self.store.state()
        state['cards'] = [
            {'id': f'rk-{i:024x}', 'title': f'Card {i}', 'hook': 'Concrete finding ' * 4,
             'presentation': f'**Card {i}**', 'createdAt': now, 'cacheScope': auto_scope,
             'baseScope': self.store.base_scope(auto_req), 'language': 'zh-CN',
             'validUntil': now + 7200, 'recommendationGeneration': 1, 'category': '研究', 'direction': '连接新发现',
             'acquisition': ['search'], 'sourcePolicyVersion': 2,
             'externalReferences': [{'web_id': f'w-{i}', 'title': f'Src {i}', 'url': f'https://host{i}.org/{i}'}],
             'references': []}
            for i in range(8)
        ]
        self.store.save(state)
        empty_bid = 'batch-222222222222222222222222'
        empty_batch = {
            'id': empty_bid, 'createdAt': '2026-12-01T00:00:00+00:00',
            'project': str(self.request['project']), 'cacheScope': auto_scope, 'limit': 4, 'mode': 'auto',
            'sessions': [], 'poolOwner': empty_bid, 'warnings': [], 'materials': [],
            'understanding': {'version': 'u1', 'items': [{'id': 'i1', 'kind': 'interest', 'subject': 'LLM routing', 'text': 'Routing'}]},
            'past': [], 'supply': {},
        }
        (self.store.directory / 'batches').mkdir(parents=True, exist_ok=True)
        write_json(self.store.directory / 'batches' / f'{empty_bid}.json', empty_batch)
        with patch.object(self.store, 'prepare', return_value=empty_batch):
            empty_parts = prepare_batches(self.store, {'id': 'j-empty', 'createdAt': now, 'request': auto_req}, auto_scope, [4])
        self.assertEqual([p['mode'] for p in empty_parts], ['auto'])

