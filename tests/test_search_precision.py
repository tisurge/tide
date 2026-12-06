"""Precise queries and source budgets are shared products, not agent adapters."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.app.application import Application
from tide.core.providers import ModelClient
from tide.core.settings import DEFAULTS, write_json
from tide.sessions.session_context import SessionContext, identify, chunks, digest, ANALYSIS_VERSION, LEGACY_QUERY_PROMPT, LEGACY_QUERY_SCHEMA
from tide.sessions.user_understanding import build, profiles
from tide.sources.social_discovery import QueryGuard, connection_queries
from tide.sources.provenance import methods, merge_materials, pure_subscription, subscription_balanced, upgrade


class SearchPrecisionTests(unittest.TestCase):
    def test_structured_intent_keeps_constraints_out_of_broad_queries_for_every_domain(self):
        plans = [dict(domain='large language models', topic='model routing', focus='task difficulty'),
                 dict(domain='photography', topic='birds in flight', focus='shutter speed motion blur'),
                 dict(domain='history', topic='manuscript preservation', focus='humidity')]
        rows = [{'searchPlan':plan} for plan in plans]
        broad = [p['domain']+' '+p['topic'] for p in plans]
        self.assertEqual(connection_queries(rows, limit=3), broad)
        self.assertEqual(connection_queries(rows, limit=6), broad+[q+' '+p['focus'] for q,p in zip(broad,plans)])
        rows[0]['searchPlan']['focus'] = 'private-router internal results'
        self.assertEqual(connection_queries(rows[:1], guard=QueryGuard(names=['private-router'])), broad[:1])
        self.assertEqual(connection_queries([{'searchPlan':dict(domain='摄影',topic='飞鸟拍摄',focus='快门速度')}]),
                         ['摄影 飞鸟拍摄','摄影 飞鸟拍摄 快门速度'])

    def test_bare_evidence_ids_are_normalized_but_unknown_ids_still_fail(self):
        source = identify({'id':'ids','messages':[{'role':'user','text':'I want to understand ocean tides and lunar gravity.'}]})
        chunk = chunks(source)[0]
        observation = dict(kind='interest', subject='Ocean tides', text='Learn about ocean tides',
                           keywords=['ocean tides'], level='unknown', action=None,
                           evidence=[source['messages'][0]['messageId']])
        checked = SessionContext.validate([observation],chunk,source)
        self.assertEqual(checked[0]['evidence'][0]['quote'],source['messages'][0]['text'])
        with self.assertRaises(ValueError):
            SessionContext.validate([{**observation,'evidence':['made-up-id']}],chunk,source)

    def test_all_backends_receive_batch_bounded_evidence_identifiers(self):
        from tide.sessions.session_context import analysis_schema, SCHEMA
        source = identify({'id':'schema-fixture', 'messages':[{'role':'user','text':'I want to learn about ocean tides.'}]})
        batch = chunks(source)
        schema = analysis_schema(batch)['properties']['chunks']
        self.assertEqual(schema['minItems'], len(batch))
        self.assertEqual(schema['items']['properties']['chunkId']['enum'], [c['chunkId'] for c in batch])
        refs = schema['items']['properties']['observations']['items']['properties']['evidence']
        self.assertEqual(refs['items']['properties']['messageId']['enum'], [source['messages'][0]['messageId']])
        self.assertNotIn('enum', SCHEMA['properties']['chunks']['items']['properties']['chunkId'])

    def test_complete_domain_and_constraint_survive_query_construction(self):
        queries = ['LLM routing task difficulty model selection', 'Rust programming ownership memory safety',
                   'transformer neural network attention mechanism',
                   'how Rust ownership and borrow checker ensure memory safety',
                   'birds in flight photography shutter speed motion blur reduction']
        guard = QueryGuard()
        rows = [{'keywords':['routing performance'], 'searchQueries':[query]} for query in queries]
        self.assertEqual(connection_queries(rows, guard=guard), queries)
        chinese = '大语言模型路由 根据任务难度选择模型'
        self.assertEqual(connection_queries([{'searchQueries':[chinese]}], guard=guard), [chinese])

    def test_queries_do_not_leak_private_names_or_truncate_long_disambiguation(self):
        guard = QueryGuard(names=['private-router'])
        rows = [{'searchQueries':['private-router task difficulty model selection', 'https://private-router.local/results'],
                 'keywords':['large language model routing']}]
        self.assertEqual(connection_queries(rows, guard=guard), ['large language model routing'])
        self.assertEqual(guard.search_phrase('routing performance '*10), '')

    def test_primary_interests_precede_optional_alternates(self):
        queries = ['large language model routing task difficulty', 'neural network model routing evaluation',
                   'bird photography camera shutter speed']
        rows = [{'searchQueries':queries[:2]}, {'searchQueries':queries[2:]}]
        self.assertEqual(connection_queries(rows, limit=2), [queries[0], queries[2]])
        self.assertEqual(connection_queries(rows, limit=3), [queries[0], queries[2], queries[1]])

    def test_query_budget_covers_domains_before_narrowing_one_interest(self):
        queries = [['ocean tides lunar gravity', 'ocean tides coast geography'],
                   ['ancient manuscript preservation', 'ancient manuscript preservation humidity'],
                   ['bread fermentation temperature', 'bread fermentation temperature texture']]
        rows = [{'searchQueries':pair} for pair in queries]
        self.assertEqual(connection_queries(rows, limit=3), [pair[0] for pair in queries])
        self.assertEqual(connection_queries(rows, limit=6),
                         [pair[0] for pair in queries]+[pair[1] for pair in queries])

    def test_same_analysis_produces_queries_and_appended_interest_without_extra_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = SessionContext(Path(tmp)/'session-context')
            source = identify({'id':'s', 'source':'Codex', 'cwd':tmp, 'messages':[
                {'role':'user','text':'I study LLM routing and selecting models by task difficulty.'}]})
            calls = []
            def model(prompt, schema, stage):
                calls.append(stage)
                payload = json.loads(prompt.split('\n')[-1])
                rows = []
                for chunk in payload['chunks']:
                    message = chunk['messages'][-1]
                    query = ('bird photography camera shutter speed' if 'photography' in message['text']
                             else 'LLM routing task difficulty model selection')
                    plan = (dict(domain='photography',topic='birds in flight',focus='shutter speed') if 'photography' in message['text']
                            else dict(domain='large language models',topic='model routing',focus='task difficulty'))
                    rows.append({'chunkId':chunk['chunkId'], 'observations':[{
                        'kind':'interest', 'subject':query, 'text':message['text'], 'keywords':['model routing'],
                        'searchPlan':plan, 'level':'unknown', 'action':None,
                        'evidence':[{'messageId':message['messageId']}]}]})
                return {'chunks':rows}, 'fixture'
            memory.analyze([source], DEFAULTS, model)
            product = build(memory, [source], DEFAULTS, 'shared')
            self.assertIn('large language models model routing', connection_queries(profiles(product)))
            memory.analyze([source], DEFAULTS, model)
            self.assertEqual(len(calls), 1)
            source = identify({**source, 'messages':[*source['messages'],
                {'role':'user','text':'I also want to learn bird photography and choosing shutter speed.'}]})
            memory.analyze([source], DEFAULTS, model)
            product = build(memory, [source], DEFAULTS, 'shared')
            self.assertIn('photography birds in flight shutter speed', connection_queries(profiles(product)))
            self.assertEqual(len(calls), 2)

    def test_pre_query_upgrade_preserves_completed_cached_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = SessionContext(Path(tmp)/'session-context')
            source = identify({'id':'s', 'source':'Codex', 'messages':[{'role':'user','text':'I enjoy astronomy.'}]})
            old = digest([ANALYSIS_VERSION, LEGACY_QUERY_PROMPT, LEGACY_QUERY_SCHEMA,
                          {'recommendationPreferences':DEFAULTS.get('recommendationPreferences')}])
            with memory.db() as db:
                for chunk in chunks(source):
                    db.execute('INSERT INTO analyses VALUES (?,?)', (old+chunk['chunkId'], json.dumps([])))
            memory.cached(source, DEFAULTS)
            with memory.db() as db:
                for chunk in chunks(source):
                    self.assertIsNotNone(db.execute('SELECT data FROM analyses WHERE key=?',
                        (memory.namespace(DEFAULTS)+chunk['chunkId'],)).fetchone())


class SourceBudgetTests(unittest.TestCase):
    def test_first_use_without_history_searches_instead_of_filling_from_rss(self):
        from tide.sources.article_text import ArticleStore
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp))
            class Corpus:
                calls = 0
                def load(self): return {'items':[], 'errors':[]}
                def discover_open(self):
                    self.calls += 1
                    return {'items':[{'id':str(i), 'url':'https://example.org/'+str(i),
                        'title':'Exploration '+str(i),'text':'A substantive public discovery '+str(i),
                        'discoveryMethods':['search']} for i in range(8)], 'errors':[]}
            corpus = Corpus()
            with patch.object(ArticleStore, 'enrich', side_effect=lambda rows, **kwargs: rows):
                batch = app.feed.prepare(Path(tmp), history='off', external='refresh', discovery=corpus, limit=5)
            self.assertEqual(corpus.calls, 1)
            self.assertGreaterEqual(len(batch['materials']), 5)
            self.assertTrue(all(methods(m) == ['search'] for m in batch['materials']))

    def card(self, i, subscription=False, task=False):
        return {'id':str(i), 'acquisition':['subscription' if subscription else 'search'],
                'sourcePolicyVersion':2, **({'task':{'title':'Build'}} if task else {})}

    def test_technical_subscription_is_not_search_and_duplicate_search_preserves_body(self):
        rss = {'id':'a', 'url':'https://example.org/post', 'text':'original body '*20,
               'feedId':'cloudflare', 'scope':'connection'}
        search = {'id':'b', 'url':'https://example.org/post?utm_source=search', 'text':'snippet',
                  'evidenceType':'search-snippet'}
        self.assertEqual(methods(rss), ['subscription'])
        for rows in ([rss,search], [search,rss]):
            merged = merge_materials(rows)
            self.assertEqual(len(merged), 1)
            self.assertEqual(merged[0]['text'], rss['text'])
            self.assertEqual(set(methods(merged[0])), {'subscription','search'})
        card = {'acquisition':['search'], 'externalReferences':[{'web_id':'a'}]}
        upgrade(card, {'materials':[rss]})
        self.assertTrue(pure_subscription(card))

    def test_any_five_content_deliveries_contain_at_most_one_subscription(self):
        state = {'exposures':[]}
        # Rank search ahead of RSS so promotion (not source order) must fill the slot.
        remaining = [self.card(i, False) for i in range(54)] + [self.card(100+i, True) for i in range(18)]
        delivered = []
        for size in (5,1,3,7,20,20):
            selected = subscription_balanced(remaining, state)[:size]
            state['exposures'].extend(selected); delivered.extend(selected)
            remaining = [c for c in remaining if c not in selected]
        flags = [pure_subscription(c) for c in delivered]
        self.assertEqual([i+1 for i, flag in enumerate(flags[:10]) if flag], [5, 10])
        for i in range(len(flags)):
            self.assertLessEqual(sum(flags[max(0,i-4):i+1]), 1)
            self.assertLessEqual(sum(flags[:i+1])*5, 1*(i+1))

    def test_artifacts_and_todos_do_not_earn_or_consume_subscription_slots(self):
        state = {'exposures':[self.card(i, task=True) for i in range(20)]}
        self.assertEqual(subscription_balanced([self.card(50, True)], state), [])
        task = self.card(51, True, task=True)
        self.assertEqual(subscription_balanced([task], state), [task])
        self.assertFalse(pure_subscription(task))

    def test_all_hosts_share_delivery_budget_and_retry_receipts(self):
        from tide.recommendation.quality.evidence_quality import content_key
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp))
            raw = {'history':'off','external':'off','types':['knowledge'],'language':'en'}
            scope = app.feed.scope(app.request(raw))
            labels = ['Ocean tides','Bread fermentation','Bird navigation','Camera exposure','Lunar craters',
                      'Volcano magma','Coral reefs','Glacier motion','Forest fungi','Desert rainfall',
                      'Butterfly wings','Ancient pottery','River deltas','Music harmony','Cave crystals',
                      'Whale migration','Solar storms','Coffee roasting','Roman roads','Peacock feathers']
            cards = []
            for i, title in enumerate(labels):
                card = {**self.card('idea-'+f'{i:024x}', i < 4), 'title':title, 'category':str(i),
                        'cacheScope':scope, 'validUntil':time.time()+3600, 'presentation':title,
                        'createdAt':'2026-11-11T00:00:00Z', 'language':'en', 'references':[],
                        'externalReferences':[{'url':'https://example.org/'+str(i), 'web_id':str(i), 'seed':False}]}
                card['evidenceSupport'] = {'version':1,'contentKey':content_key(card),'reason':'fixture'}
                cards.append(card)
            state = app.feed.state(); state['cards'] = cards; app.feed.save(state)
            with patch.object(ModelClient, '__call__', side_effect=AssertionError('Unexpected model')):
                for i, host in enumerate(('codex','trae','traex','codex')):
                    result = app.recommend({**raw,'agent':host,'count':5}, 'receipt-'+str(i), refill=False)
                    self.assertEqual(len(result['cards']),5)
                    replay = app.recommend({**raw,'agent':'traex','count':5}, 'receipt-'+str(i), refill=False)
                    self.assertEqual(result['cards'], replay['cards'])
            exposures = app.feed.state()['exposures']
            self.assertEqual(len(exposures),20)
            flags = [pure_subscription(e) for e in exposures]
            self.assertEqual(sum(flags),4)
            for i in range(16): self.assertLessEqual(sum(flags[i:i+5]),1)

    def test_sampling_does_not_fill_missing_search_supply_with_rss(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        with tempfile.TemporaryDirectory() as tmp:
            items = [{'id':str(i),'url':'https://example.org/'+str(i), 'title':'Useful material',
                      'text':'Detailed material', 'feedId':'nasa'} for i in range(30)]
            pool = MaterialPool(Path(tmp))
            self.assertEqual(len(pool.take(items,[],[],'one',8)),1)
            self.assertEqual(pool.take(items,[],[],'parallel',8),[])

    def test_only_low_stock_favors_ready_subscription_matches(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        with tempfile.TemporaryDirectory() as tmp:
            pool = MaterialPool(Path(tmp))
            context = [{'keywords':['ocean tides']}]
            search = {'id':'search', 'url':'https://example.org/a', 'title':'Ocean tides',
                      'text':'Ocean tides measured in the Atlantic', 'discoveryMethods':['search']}
            matched = {**search, 'id':'rss', 'url':'https://example.org/b', 'discoveryMethods':['subscription']}
            unrelated = {**matched, 'id':'other', 'url':'https://example.org/c', 'title':'Football', 'text':'Local team wins'}
            for fast, expected in ((False, 'search'), (True, 'rss')):
                selected = pool.take([search, matched], [], context, 'wave', 1,
                                     prefer_ready_subscriptions=fast, reserve=False, now=100)
                self.assertEqual(selected[0]['id'], expected)
            self.assertFalse(pool.take([unrelated], [], context, 'wave', 1, prefer_ready_subscriptions=True))

    def test_abundant_results_do_not_crowd_out_other_relevant_interests(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        with tempfile.TemporaryDirectory() as tmp:
            context = [{'keywords':['ocean tides']}, {'keywords':['bread fermentation']}]
            items = [{'id':str(i),'url':'https://publisher'+str(i)+'.org/article',
                      'title':'Ocean tides', 'text':'Ocean tides lunar gravity', 'discoveryMethods':['search']}
                     for i in range(20)]
            other = {'id':'bread','url':'https://baking.org/article','title':'Bread fermentation',
                     'text':'Bread fermentation and temperature', 'discoveryMethods':['search']}
            pool = MaterialPool(Path(tmp))
            selected = pool.take([*items, other],[],context,'one',2)
            self.assertEqual([c['id'] for c in selected], ['0','bread'])
            # A live reservation also affects the next independent writer.
            pool.finish(selected, 'one', failed=True)
            first = pool.take(items,[],context,'first',1)
            second = pool.take([*items,other],[],context,'second',1)
            self.assertIn(first[0]['id'], {str(i) for i in range(20)})
            self.assertEqual(second[0]['id'],'bread')
