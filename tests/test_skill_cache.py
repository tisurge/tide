import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.core.settings import SettingsStore, write_json
from tide.feed.skill_cache import FeedStore, LOW_WATER, STOCK_CAP, MAX_REFILL_BATCHES
from tide.recommendation.generation.skill_generation import generate, generate_wave

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT/'skills/tide/scripts/tide.py'
TITLES = ['树叶气孔怎样保住水分', '古地图里的海岸线误差', '蓝色颜料的制备故事', '鸟鸣中的节奏结构',
          '毛线编织为何能够伸缩', '潮汐如何改变河口', '钟表擒纵器怎样计时', '陶器釉面里的细小晶体',
          '面包发酵中的气泡形状', '投票制度遇到循环偏好', '双语者切换语言的过程', '森林地面上的种子传播']


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = FeedStore(self.root/'state', self.root/'settings')
        SettingsStore(self.root/'settings').set('defaults.language','zh-CN')
        self.request = {'project': str(self.root), 'history': 'off', 'external': 'off', 'mode': 'auto'}

    def seed(self, n=12):
        scope = self.store.scope(self.request)
        titles = [*TITLES, *['fixture-'+hashlib.sha256(str(i).encode()).hexdigest()[:16]
                            for i in range(len(TITLES), n)]]
        cards = [{'id': 'idea-'+hashlib.sha256(title.encode()).hexdigest()[:24], 'title': title,
                  'hook': title+'有具体的原理和例子。', 'why': '一条有来源的陌生发现。', 'category': str(i % 4),
                  'direction': '自由探索', 'references': [], 'createdAt': '2026-10-16T00:00:00Z',
                  'cacheScope': scope, 'validUntil': time.time()+3600, 'presentation': '完整缓存文案：'+title,
                  'evidenceSupport': {'version': 1, 'reason': 'Verified upstream fixture.'},
                  'externalReferences': [{'web_id': 'web-'+str(i), 'url': 'https://example.org/article/'+str(i),
                                          'title': title, 'source': 'fixture', 'seed': False}]}
                 for i, title in enumerate(titles[:n])]
        from tide.recommendation.quality.evidence_quality import content_key
        for card in cards: card['evidenceSupport']['contentKey'] = content_key(card)
        self.store.save({'cards': cards})
        return cards

    def test_serving_uses_only_cache_and_survives_restart_and_feedback(self):
        cards = self.seed()
        with (patch('tide.sessions.session_store.SessionStore.scan', side_effect=AssertionError('scan')),
              patch('tide.sources.discovery.DiscoveryStore.load', side_effect=AssertionError('network')),
              patch('tide.core.providers.ModelClient.__call__', side_effect=AssertionError('model'))):
            first = self.store.show(self.request, refill=False)
            self.store.feedback(first['cards'][0]['id'], 'liked')
            restarted = FeedStore(self.store.directory, self.store.settings_directory)
            second = restarted.show(self.request, refill=False)
        self.assertEqual(len(first['cards']), 5)
        self.assertTrue({c['id'] for c in first['cards']}.isdisjoint(c['id'] for c in second['cards']))
        self.assertEqual(len(restarted.state()['exposures']), 10)
        by_id = {c['id']: c for c in cards}
        self.assertEqual(first['cards'][0]['presentation'], by_id[first['cards'][0]['id']]['presentation'])

    def test_delivery_spreads_publishers_and_eventually_serves_all_ready_cards(self):
        from urllib.parse import urlsplit
        cards=self.seed(8)
        for i, card in enumerate(cards):
            card['category']='Engineering'
            host='one.org' if i<5 else f'publisher{i}.org'
            card['externalReferences'][0].update(url=f'https://{host}/{i}',source=host)
        self.store.save({'cards':cards})
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('Unexpected model call')):
            first=self.store.show(self.request,limit=5,refill=False)
            second=self.store.show(self.request,limit=5,refill=False)
        by_id={c['id']:c for c in cards}
        hosts={urlsplit(by_id[c['id']]['externalReferences'][0]['url']).hostname for c in first['cards']}
        self.assertGreaterEqual(len(hosts),3)
        self.assertEqual(len(first['cards']),5)
        self.assertEqual(len(second['cards']),3)
        self.assertEqual({c['id'] for c in first['cards']+second['cards']},{c['id'] for c in cards})

    def test_receipt_replay_filters_dismissed_and_deferred_cards(self):
        cards = self.seed(2)
        first = self.store.show(self.request, limit=2, refill=False, request_id='req-replay-1')
        self.assertEqual([c['id'] for c in first['cards']], [cards[0]['id'], cards[1]['id']])
        self.store.feedback(cards[0]['id'], 'dismissed')
        replayed = self.store.show(self.request, limit=2, refill=False, request_id='req-replay-1')
        self.assertTrue(replayed['reused'])
        self.assertEqual([c['id'] for c in replayed['cards']], [cards[1]['id']])
        self.assertTrue(replayed['cacheHit'])

    def test_inventory_summary_separates_generated_consumed_presets_and_scope(self):
        self.seed(12)
        self.store.show(self.request, limit=5, refill=False)
        state=self.store.state()
        state['cards'].extend([{**state['cards'][0], 'id':'preset', 'starter':True},
                               {**state['cards'][0], 'id':'other-scope', 'cacheScope':'other'}])
        self.store.save(state)
        summary=self.store.status(self.request)['inventory']
        self.assertEqual(summary,{'available':7,'freshAvailable':7,'eligibleStored':7,'heldForBalance':0,
                                  'generated':12,'consumed':5})

    def test_status_uses_source_coverage_across_request_languages_and_topics(self):
        summary = {'sessions': 4, 'analyzed': 3}
        base = self.store.base_scope(self.request)
        write_json(self.store.directory/'context-state.json', {'coverage': {base: summary}})
        query = {**self.request, 'language':'en', 'topics':['astronomy']}
        self.assertNotEqual(self.store.scope(query), base)
        self.assertEqual(self.store.status(query)['sessionCoverage'], summary)

    def test_legacy_display_and_saved_receipts_hide_internal_fields_without_replaying_cards(self):
        cards = self.seed(3)
        old = (cards[0]['presentation']+'\n\n推荐理由：这段内部理由不应展示。'
               '\n\n来源：[原文](https://example.org/article/0)\n\n卡片 ID：`'+cards[0]['id']+'`')
        state = self.store.state(); state['cards'][0]['presentation'] = old
        self.store.save(state)
        from tide.feed.skill_cache import FeedStore as SkillStore
        legacy = SkillStore(self.store.directory, self.store.settings_directory).get(cards[0]['id'])
        self.assertNotIn(cards[0]['id'], legacy['presentation'])
        first = self.store.show(self.request, limit=1, request_id='legacy-display', refill=False)
        self.assertNotIn('推荐理由：', first['cards'][0]['presentation'])
        self.assertNotIn('卡片 ID：', first['cards'][0]['presentation'])
        self.assertEqual(first['cards'][0]['id'], cards[0]['id'])
        self.assertIn('来源：', first['cards'][0]['presentation'])
        state = self.store.state()
        state['deliveries']['legacy-display']['result']['cards'][0]['presentation'] = old
        self.store.save(state)
        retry = self.store.show(self.request, limit=1, request_id='legacy-display', refill=False)
        self.assertEqual(retry['cards'], first['cards'])
        following = self.store.show(self.request, refill=False)
        self.assertTrue({c['id'] for c in retry['cards']}.isdisjoint(c['id'] for c in following['cards']))
        self.assertEqual(len(self.store.state()['exposures']), 3)

    def test_interrupted_refill_launch_keeps_the_delivery_receipt(self):
        self.seed(6)
        def interrupted(_):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.store.show(self.request, limit=5, request_id='lost-response', launch=interrupted)
        restarted = FeedStore(self.store.directory, self.store.settings_directory)
        result = restarted.show(self.request, limit=5, request_id='lost-response', refill=False)
        self.assertTrue(result['reused'])
        self.assertEqual(len(result['cards']), 5)
        self.assertEqual(len(restarted.state()['exposures']), 5)
        self.assertEqual(len(restarted.show(self.request, refill=False)['cards']), 1)

    def test_idempotency_and_parallel_process_delivery(self):
        self.seed()
        first = self.store.show(self.request, request_id='same-call', refill=False)
        self.assertEqual(self.store.show(self.request, request_id='same-call', refill=False)['cards'], first['cards'])
        def take(_):
            args = [sys.executable, str(ENTRY), '--data-dir', str(self.store.directory),
                    '--settings-dir', str(self.store.settings_directory), 'show', '--project', str(self.root),
                    '--history', 'off', '--external', 'off', '--no-refill']
            out = subprocess.run(args, capture_output=True, text=True, timeout=15)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)['cards']
        with ThreadPoolExecutor(max_workers=3) as pool:
            cards = first['cards'] + [c for group in pool.map(take, range(3)) for c in group]
        self.assertEqual(len(cards), 12)
        self.assertEqual(len({c['id'] for c in cards}), 12)
        self.assertEqual(self.store.show(self.request, refill=False)['cards'], [])

    def test_low_inventory_single_flight_and_spawn_failure_keep_cache(self):
        self.seed(6)
        launches = []
        def launch(job_id):
            launches.append(job_id)
            return SimpleNamespace(pid=os.getpid())
        first = self.store.show(self.request, launch=launch)
        second = self.store.show(self.request, launch=launch)
        self.assertEqual(first['refill']['id'], second['refill']['id'])
        self.assertEqual(len(launches), 1)
        self.seed(3)
        def unavailable(_): raise OSError('no subprocess')
        out = self.store.show(self.request, launch=unavailable)
        self.assertEqual(len(out['cards']), 3)
        self.assertEqual(out['refill']['status'], 'failed')
        self.assertEqual(self.store.show(self.request, launch=unavailable)['refill']['id'], out['refill']['id'])

    def test_prefetch_starts_below_target_and_coalesces_later_deliveries(self):
        self.seed(LOW_WATER+10)
        launches = []
        def launch(job_id):
            launches.append(job_id)
            return SimpleNamespace(pid=os.getpid())
        first = self.store.show(self.request, launch=launch)
        self.assertEqual(first['remaining'], LOW_WATER+5)
        self.assertEqual(first['refill']['status'], 'queued')
        self.assertFalse(first['refill']['refreshOnly'])
        second = self.store.show(self.request, launch=launch)
        self.assertEqual(second['remaining'], LOW_WATER)
        self.assertEqual(second['refill']['target'], STOCK_CAP)
        self.assertEqual(second['refill']['id'], first['refill']['id'])
        self.assertEqual(second['refill']['count'], STOCK_CAP-(LOW_WATER+5))
        self.assertEqual(len(launches), 1)

    def test_successful_refill_does_not_delay_prefetch_when_stock_drops_again(self):
        self.seed(LOW_WATER+5)
        launch = lambda _: SimpleNamespace(pid=os.getpid())
        job = self.store.refill(self.request, launch=launch)
        scope = self.store.scope(self.request)
        state = self.store.state()
        state['jobs'][scope].update(status='completed', retryAt=time.time()+60)
        self.store.save(state)
        result = self.store.show(self.request, launch=launch)
        self.assertEqual(result['remaining'], LOW_WATER)
        self.assertNotEqual(result['refill']['id'], job['id'])
        self.assertEqual(result['refill']['status'], 'queued')

    def test_worker_publishes_batches_while_consumption_continues_and_fills_reserve(self):
        cards = self.seed(STOCK_CAP+5)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        counts, used = [], []
        def publish(store, batch, scope):
            if len(counts) == 1:
                self.assertEqual(store.status(self.request)['refill']['status'], 'running')
                used.extend(store.show(self.request, refill=False)['cards'])
                self.assertEqual(len(used), 5)
            count = batch['count']
            counts.append(count)
            with store.transaction() as state:
                start = len(state['cards'])
                state['cards'].extend(cards[start:start+count])
            return {'generated': count, 'calls': [{'stage': 'skill-refill'}]}
        self.store.run_job(job['id'], generator=publish)
        status = self.store.status(self.request)
        self.assertEqual(counts, [8, *([12]*8), 1])
        self.assertEqual(status['available'], STOCK_CAP)
        self.assertEqual(status['refill']['status'], 'completed')
        self.assertEqual(status['refill']['generated'], STOCK_CAP+5)
        self.assertEqual(status['refill']['rounds'], len(counts))

    def test_productive_partial_batches_can_fill_reserve(self):
        cards = self.seed(STOCK_CAP)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        pending = list(cards)
        def generate(store, batch, scope):
            accepted = pending[:6]; del pending[:6]
            with store.transaction() as state:
                state['cards'].extend(accepted)
            return {'generated':len(accepted)}
        self.store.run_job(job['id'], generator=generate)
        status = self.store.status(self.request)
        self.assertEqual(status['available'], STOCK_CAP)
        self.assertEqual(status['refill']['status'], 'completed')
        self.assertEqual(status['refill']['rounds'], 17)

    def test_configured_target_above_default_is_not_clamped(self):
        SettingsStore(self.store.settings_directory).set('generation.stockTarget',120)
        cards=self.seed(120)
        self.store.save({'cards':cards[:-1]})
        job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        self.assertEqual(job['target'],120)
        def publish(store,batch,scope):
            self.assertEqual(batch['count'],1)
            with store.transaction() as state:
                state['cards'].append(cards[-1])
            return {'generated':1}
        self.store.run_job(job['id'],generator=publish)
        result=self.store.status(self.request)
        self.assertEqual(result['available'],120)
        self.assertEqual(result['refill']['stopReason'],'stock_filled')

    def test_interest_refresh_keeps_surplus_and_does_not_retire_old_cards(self):
        self.request={**self.request,'history':'all'}
        cards=self.seed(101);scope=self.store.scope(self.request)
        self.store.save({'cards':cards[:-1],'stockUnderstanding':{scope:'v1'}})
        job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        self.assertTrue(job['refreshOnly']);self.assertEqual(job['target'],100)
        part={'understanding':{'version':'v2'},'materials':[],'poolOwner':None}
        def publish(*args,**kwargs):
            state=self.store.state();state['cards'].append(cards[-1]);self.store.save(state)
            return [{'generated':1,'understandingVersion':'v2'}]
        with patch('tide.recommendation.generation.skill_generation.prepare_batches',return_value=[part]), patch(
                'tide.recommendation.generation.skill_generation.generate_shards',side_effect=publish):
            self.store.run_job(job['id'])
        result=self.store.status(self.request)
        self.assertEqual((result['available'],result['refill']['stopReason']),(101,'interests_updated'))
        self.assertFalse(any(c.get('retiredReason') for c in self.store.cards()))
        with patch('tide.recommendation.generation.skill_generation.prepare_batches',return_value=[part]):
            # A due interest check reuses the artifact without writing or trimming.
            state=self.store.state();state['jobs'][scope].update(createdAt=time.time()-301);self.store.save(state)
            job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
            self.store.run_job(job['id'],generator=lambda *a:self.fail('unchanged interests wrote a card'))
        result=self.store.status(self.request)
        self.assertEqual((result['available'],result['refill']['stopReason']),(101,'interests_unchanged'))

    def test_transient_validation_failure_retries_then_fills_stock(self):
        cards = self.seed(STOCK_CAP)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        calls = []
        def publish(store, batch, scope):
            calls.append(True)
            if len(calls) == 1:
                return {'generated': 0, 'error': 'The preference version changed before publication; candidates were not saved.'}
            with store.transaction() as state:
                state['cards'] = cards
            return {'generated': len(cards)}
        self.store.run_job(job['id'], generator=publish)
        status = self.store.status(self.request)
        self.assertEqual(len(calls), 2)
        self.assertEqual(status['available'], STOCK_CAP)
        self.assertEqual(status['refill']['status'], 'completed')

    def test_empty_selection_recovers_with_disjoint_sessions(self):
        for reason in ('no_related_materials', 'candidates_exhausted'):
            with self.subTest(reason=reason):
                cards = self.seed(STOCK_CAP)
                self.store.save({'cards': []})
                job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
                seen = []
                def generate(store, batch, scope):
                    seen.append(batch['request']['_triedSessionIds'])
                    if len(seen) == 1:
                        return {'generated':0, 'error':'No usable candidates',
                                'shortfallCode':reason, 'sessionIds':['s1', 's2']}
                    with store.transaction() as state:
                        state['cards'] = cards
                    return {'generated':len(cards), 'sessionIds':['s3']}
                self.store.run_job(job['id'], generator=generate)
                self.assertEqual(seen, [[], ['s1', 's2']])
                self.assertEqual(self.store.status(self.request)['refill']['status'], 'completed')

    def test_anchor_recovery_stops_after_two_fresh_selections(self):
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        calls = []
        def generate(store, batch, scope):
            calls.append(batch['request']['_triedSessionIds'])
            return {'generated':0, 'error':'No anchors', 'shortfallCode':'no_session_anchors',
                    'sessionIds':['session-'+str(len(calls))]}
        with patch('tide.core.job_registry.WorkerHeartbeat.__enter__', return_value=SimpleNamespace(wait=lambda _:False)), \
             patch('tide.core.job_registry.WorkerHeartbeat.__exit__'):
            self.store.run_job(job['id'], generator=generate)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1], ['session-1', 'session-2'])
        self.assertEqual(self.store.status(self.request)['refill']['status'], 'failed')

    def test_session_rotation_restarts_without_permanent_exclusions(self):
        cards = self.seed(STOCK_CAP)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        seen = []
        def generate(store, batch, scope):
            seen.append(batch['request']['_triedSessionIds'])
            if len(seen) == 3:
                with store.transaction() as state:
                    state['cards'] = cards
            return {'generated': 1, 'sessionIds': ['s1','s2'] if len(seen)==1 else ['s2'],
                    'sessionSelectionRestarted': len(seen)==2}
        self.store.run_job(job['id'], generator=generate)
        self.assertEqual(seen, [[], ['s1','s2'], ['s2']])
        self.assertEqual(self.store.status(self.request)['refill']['status'], 'completed')

    def test_later_batch_failure_preserves_usable_stock_and_partial_progress(self):
        cards = self.seed()
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        calls = []
        def publish(store, batch, scope):
            calls.append(True)
            if len(calls) == 2: raise RuntimeError('provider unavailable')
            with store.transaction() as state:
                state['cards'].extend(cards)
            return {'generated': 12}
        self.store.run_job(job['id'], generator=publish)
        status = self.store.status(self.request)
        self.assertEqual(status['available'], 12)
        self.assertEqual(status['refill']['status'], 'partial')
        self.assertEqual(status['refill']['generated'], 12)
        self.assertEqual(status['refill']['error'], 'provider unavailable')

    def test_bootstrap_targets_requested_batch_before_reserve(self):
        self.request['count']=3
        cards=self.seed(12)
        self.store.save({'cards':[]})
        job=self.store.refill(self.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        seen=[]
        def generate(store,batch,scope):
            seen.append((batch['count'],batch['bootstrap']))
            if len(seen)==1:
                with store.transaction() as state:
                    state['cards'] = cards[:3]
                return {'generated':3}
            return {'generated':0,'error':'No new source'}
        self.store.run_job(job['id'],generator=generate)
        self.assertEqual(seen,[(5,True),(12,False)])
        self.assertEqual(self.store.status(self.request)['refill']['firstBatchTarget'],3)

    def test_refill_rounds_are_bounded_even_when_only_one_card_passes_each_time(self):
        cards = self.seed(MAX_REFILL_BATCHES)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        def publish(store, batch, scope):
            with store.transaction() as state:
                state['cards'].append(cards[len(state['cards'])])
            return {'generated': 1}
        self.store.run_job(job['id'], generator=publish)
        status = self.store.status(self.request)
        self.assertEqual(status['available'], MAX_REFILL_BATCHES)
        self.assertEqual(status['refill']['rounds'], MAX_REFILL_BATCHES)
        self.assertEqual(status['refill']['status'], 'partial')

    def test_productive_partial_waves_can_fill_reserve_past_twelve_rounds(self):
        SettingsStore(self.store.settings_directory).set('generation.stockTarget',48)
        cards = self.seed(48)
        self.store.save({'cards': []})
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        def publish(store, batch, scope):
            with store.transaction() as state:
                added = cards[len(state['cards']):len(state['cards'])+3]
                state['cards'].extend(added)
            return {'generated': len(added)}
        self.store.run_job(job['id'], generator=publish)
        status = self.store.status(self.request)
        self.assertEqual(status['available'], 48)
        self.assertEqual(status['refill']['rounds'], 16)
        self.assertEqual(status['refill']['status'], 'completed')

    def test_parallel_shards_use_disjoint_evidence_and_publish_before_slow_siblings(self):
        self.request['materials'] = {'materials': [
            {'title': title, 'source': 'test fixture', 'url': 'https://example.org/article/'+str(i),
             'text': title+'：这里记录了一个具体的现象以及它的解释机制。'} for i, title in enumerate(TITLES)]}
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        self.store.job_update(job['id'], expected='queued', status='running')
        barrier, release = threading.Barrier(3), threading.Event()
        clients, payloads = [], []
        class Model:
            def __init__(self, cfg):
                self.index = len(clients); clients.append(self); self.calls = []
            def __call__(self, prompt, schema, stage):
                if stage=='material-quality':
                    from test_material_quality import approved_sources
                    return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
                if stage=='editorial-review':
                    from test_editorial import approved
                    self.calls.append({'stage':stage})
                    return approved(json.loads(prompt.split('\n')[-1])), 'fixture'
                if stage=='evidence-support':
                    values=json.loads(prompt.split('\n')[-1])['candidates']
                    self.calls.append({'stage':stage})
                    return {'items':[{'index':c['index'],'supported':True,'reason':'Fixture observation is directly supported.'} for c in values]},'fixture'
                payload = json.loads(prompt[prompt.index('\n{"requested"')+1:])
                payloads.append(payload)
                barrier.wait(timeout=5)
                if self.index > 1: release.wait(timeout=5)
                self.calls.append({'stage': stage})
                rows = [{'title': m['title'], 'hook': m['text'], 'why': '这是带来源的具体发现。',
                         'category': m['title'], 'direction': '自由探索', 'value': .8, 'references': [],
                         'externalReferences': [{'web_id': m['id'], 'quote': m['text'][:80]}],
                         'task': None} for m in payload['materials'][:payload['requested']]]
                return {'candidates': rows}, 'fixture'
        with patch('tide.recommendation.generation.skill_generation.ModelClient', Model):
            results = generate_wave(self.store, {**job, 'request': self.request, 'count': 12},
                                    self.store.scope(self.request))
            try:
                first = next(results)
                self.assertEqual(first['generated'], 4)
                self.assertEqual(self.store.status(self.request)['available'], 4)
                self.assertEqual(len(clients), 4)  # source editor plus three writers
                evidence = [set(m['id'] for m in p['materials']) for p in payloads]
                self.assertEqual(sum(map(len, evidence)), len(set.union(*evidence)))
                self.assertEqual([p['requested'] for p in payloads], [4, 4, 4])
            finally:
                release.set()
                rest = list(results)
        self.assertEqual(sum(r['generated'] for r in rest), 8)
        self.assertEqual(self.store.status(self.request)['available'], 12)

    def test_first_batch_and_reserve_share_all_requested_types(self):
        job = {'id':'test', 'count':12, 'request':{**self.request, 'types':['knowledge','artifact']}}
        for bootstrap in (True, False):
            with patch('tide.recommendation.generation.skill_generation.generate_shards', return_value=iter([{'generated':4}])) as shards:
                self.assertEqual(list(generate_wave(self.store,{**job,'bootstrap':bootstrap},'scope')),[{'generated':4}])
                self.assertEqual(shards.call_args.args[1]['request']['types'],['knowledge','artifact'])

    def test_expiry_scope_and_durable_article_dedup(self):
        cards = self.seed(3)
        first = self.store.show(self.request, limit=1, refill=False)['cards'][0]
        state = self.store.state()
        # Even pruning the complete card and changing title/item ID cannot replay its article.
        old = next(c for c in cards if c['id'] == first['id'])
        renamed = {**old, 'id': 'idea-'+'a'*24, 'title': '完全不同的标题', 'deliveredAt': None}
        renamed['externalReferences'][0]['web_id'] = 'another-collector-id'
        renamed['externalReferences'][0]['url'] += '?utm_source=another-feed#section'
        from tide.recommendation.quality.evidence_quality import content_key
        renamed['evidenceSupport']['contentKey'] = content_key(renamed)
        state['cards'] = [renamed]
        self.store.save(state)
        self.assertEqual(self.store.show(self.request, refill=False)['cards'], [])
        self.seed(1)
        state = self.store.state(); state['cards'][0]['validUntil'] = 0; self.store.save(state)
        self.assertEqual(self.store.show(self.request, refill=False)['cards'], [])
        self.seed(1)
        SettingsStore(self.store.settings_directory).update({'sources': []})
        self.assertEqual(self.store.show(self.request, refill=False)['cards'], [])

    def test_legacy_and_corrupt_history_are_never_replayed(self):
        self.seed(1)
        state = self.store.state(); state['cards'][0].pop('cacheScope'); self.store.save(state)
        self.assertEqual(self.store.show(self.request, refill=False)['cards'], [])
        self.assertEqual(len(self.store.state()['exposures']), 1)
        self.store.path.write_text('{broken')
        with self.assertRaises(ValueError): self.store.show(self.request)
        self.assertEqual(self.store.path.read_text(), '{broken')

    def test_history_lists_only_delivered_cards_not_future_stock(self):
        self.seed(6)
        [first] = self.store.show(self.request, limit=1, refill=False)['cards']
        args = [sys.executable, str(ENTRY), '--data-dir', str(self.store.directory),
                '--settings-dir', str(self.store.settings_directory), 'list']
        result = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c['id'] for c in json.loads(result.stdout)['cards']], [first['id']])

    def test_crashed_job_recovers_after_backoff_and_cannot_publish(self):
        scope = self.store.scope(self.request)
        self.seed(1)
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        state = self.store.state(); state['jobs'][scope]['createdAt'] -= 60
        self.store.save(state)
        self.assertEqual(self.store.status(self.request)['refill']['status'], 'failed')
        self.assertIsNone(self.store.job_update(job['id'], status='running'))
        state = self.store.state(); state['jobs'][scope]['retryAt'] = 0; self.store.save(state)
        new = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        self.assertNotEqual(job['id'], new['id'])

    def test_worker_claim_is_single_use_and_permission_change_discards_output(self):
        self.seed(1)
        job = self.store.refill(self.request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        calls = []
        def done(*_): calls.append(True); return {'status': 'completed', 'generated': 0}
        self.store.run_job(job['id'], generator=done)
        self.store.run_job(job['id'], generator=done)
        self.assertEqual(len(calls), 1)
        scope = self.store.scope(self.request)
        SettingsStore(self.store.settings_directory).update({'sources': []})
        with self.assertRaises(ValueError): generate(self.store, {'request': self.request}, scope)

    @unittest.skipIf(os.name == 'nt', 'POSIX executable fixture; production has Windows detached flags')
    def test_detached_process_refills_after_invoker_exits_with_simulated_transport(self):
        self._detached_refill()

    @unittest.skipIf(os.name == "nt", "POSIX fixture")
    def test_wait_cli_returns_first_detached_results(self):
        self._detached_refill(wait=True)

    def test_display_cli_waits_by_default(self):
        self._detached_refill(wait=True, default_wait=True)

    @unittest.skipIf(os.name == "nt", "POSIX fixture")
    def test_cancel_detached_worker_preserves_cancelled_state(self):
        self._detached_refill(cancel=True)

    @unittest.skipIf(os.name == "nt", "POSIX fixture")
    def test_reset_then_cold_start_runs_detached_and_delivers(self):
        self._detached_refill(wait=True, reset=True)

    @unittest.skipIf(os.name == 'nt', 'POSIX executable fixture')
    def test_productive_detached_worker_launches_a_real_successor(self):
        self._detached_refill(continuation=True)

    def _detached_refill(self, wait=False, cancel=False, reset=False, default_wait=False, continuation=False):
        if continuation: SettingsStore(self.store.settings_directory).set('generation.maxWaves',1)
        bin_dir = self.root/'bin'; bin_dir.mkdir()
        gate, arrived = self.root/'release', self.root/'model-started'
        # The real worker, CLI transport, schema file and publication run in new processes.
        # Only the upstream model is simulated; a separate live smoke uses the real model.
        fake = bin_dir/'codex'
        fake.write_text('#!'+sys.executable+'\n'+'''import json, os, sys, time
from pathlib import Path
prompt=sys.stdin.read()
if 'Review EVERY supplied URL exactly once' in prompt:
    sources=json.loads(prompt.split('\\n')[-1])
    result={'reviews':[{'url':m['url'],'verdict':'accept','priority':'useful','valueBasis':'explanation',
        'reason':'Supported fixture mechanism.','topic':m['title'],'entity':'','concept':m['title'],
        'finding':m['text'][:500],'readerQuestion':m['title'],'quote':m['text'][:80]} for m in sources]}
    Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps(result))
    sys.exit(0)
if "Tide's independent reading editor" in prompt:
    cards=json.loads(prompt.split('\\n')[-1])['cards']
    result={'reviews':[{'index':c['index'],'verdict':'accept','priority':'useful','valueBasis':'explanation','reason':'Supported fixture mechanism.',
                       'topic':c['title'],'entity':'','concept':c['title']} for c in cards]}
    Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps(result))
    sys.exit(0)
if 'Independently check whether the public citations' in prompt:
    candidates=json.loads(prompt.split('\\n')[-1])['candidates']
    result={'items':[{'index':c['index'],'supported':True,'reason':'Supported fixture observation.'} for c in candidates]}
    Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps(result))
    sys.exit(0)
payload=json.loads(prompt[prompt.index('\\n{"requested"')+1:])
Path(os.environ['TEST_ARRIVED']).touch()
while not Path(os.environ['TEST_GATE']).exists(): time.sleep(.02)
rows=[]
for m in payload['materials']:
    rows.append({'title':m['title'], 'hook':m['text'], 'why':'这是带来源的具体发现。',
                 'category':m['title'], 'direction':'自由探索', 'value':.8,
                 'references':[], 'externalReferences':[{'web_id':m['id'],'quote':m['text'][:80]}],
                 'task':None,'expiresInHours':168})
Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(json.dumps({'candidates':rows}))
''')
        fake.chmod(0o755)
        materials = self.root/'materials.json'
        materials.write_text(json.dumps({'materials':[{'title':title, 'source':'test fixture',
            'url':'https://example.org/article/'+str(i), 'text':title+'：这里记录了一个具体的现象以及它的解释机制。'}
            for i,title in enumerate(TITLES)]}, ensure_ascii=False))
        self.request['materials']=json.loads(materials.read_text())
        env = {**os.environ, 'PATH':str(bin_dir)+os.pathsep+os.environ.get('PATH',''),
               'TEST_GATE':str(gate), 'TEST_ARRIVED':str(arrived)}
        args = [sys.executable,str(ENTRY),'--data-dir',str(self.store.directory),
                '--settings-dir',str(self.store.settings_directory),'show','--project',str(self.root),
                '--history','off','--external','off','--materials-file',str(materials)]
        if reset:
            from tide.app.application import Application
            from tide.core.cache_control import CONFIRM
            Application(self.store.settings_directory,self.store.directory).clear_cache(CONFIRM)
        if wait:
            args += (['--format','display'] if default_wait else ['--wait','15']) + ['--request-id','wait-detached']
            timer = threading.Timer(.8, gate.touch)
            timer.start()
            self.addCleanup(timer.join)
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=20 if wait else 5)
        self.assertEqual(result.returncode,0,result.stderr)
        initial = json.loads(result.stdout)
        if default_wait:
            self.assertEqual(len(initial['choices']),5)
            self.assertNotIn('Wikipedia',initial['display'])
            self.assertIn('回复感兴趣的序号',initial['display'])
            initial=self.store.state()['deliveries'][initial['requestId']]['result']
        self.assertEqual(bool(initial['cards']), wait)
        if wait:
            self.assertIn('TIDE_WAIT:', result.stderr)
            self.assertIn('0/5 ready', result.stderr)
        try:
            deadline = time.monotonic()+8
            while not arrived.exists() and time.monotonic()<deadline: time.sleep(.03)
            self.assertTrue(arrived.exists())
            if not wait: self.assertEqual(self.store.status(self.request)['refill']['status'],'running')
            if cancel:
                from tide.core.job_history import cancel as cancel_job
                cancel_job(self.store, initial['refill']['id'])
        finally:
            gate.touch()  # Worker cannot finish until after the invoking process has exited.
        deadline = time.monotonic()+20
        while time.monotonic()<deadline:
            status = self.store.status(self.request)
            if (status['refill']['status'] not in ('queued','running')
                    and (not continuation or status['refill']['id'] != initial['refill']['id'])): break
            time.sleep(.03)
        if cancel:
            # Cancellation is cooperative; wait for the detached writer before
            # TemporaryDirectory cleanup races its final ledger/settings writes.
            from tide.core.processes import alive
            pid=next(j['pid'] for j in self.store.state()['jobs'].values() if j['id']==initial['refill']['id'])
            deadline=time.monotonic()+10
            while alive(pid) and time.monotonic()<deadline: time.sleep(.05)
            self.assertFalse(alive(pid),'Detached worker did not exit after cancellation')
            self.assertEqual(self.store.status(self.request)['refill']['status'], 'cancelled')
            self.assertEqual(self.store.status(self.request)['available'], 0)
            return
        # Only twelve supplied articles exist; filling a larger reserve must stop
        # honestly when that permitted evidence is exhausted.
        self.assertEqual(status['refill']['status'],'partial',status)
        self.assertEqual(status['available'],12-len(initial['cards']))
        first = self.store.show(self.request,refill=False)
        second = self.store.show(self.request,refill=False)
        self.assertTrue({c['id'] for c in first['cards']}.isdisjoint(c['id'] for c in second['cards']))
        runs=[*self.store.state().get('jobHistory',[]),status['refill']]
        stages={call['stage'] for run in runs for call in run.get('calls',[])}
        if not continuation:
            self.assertIn('material-quality',stages)
            self.assertIn('skill-refill',stages)
        if continuation:
            predecessor=next(j for j in runs if j['id']==initial['refill']['id'])
            self.assertEqual(predecessor['stopReason'],'wave_limit')
            self.assertIn(predecessor['continuationId'],{j['id'] for j in runs})
            self.assertNotEqual(initial['refill']['pid'],status['refill']['pid'])
            self.assertEqual(status['refill']['generated'],0)
            self.assertNotEqual(status['refill']['stopReason'],'generation_error')
        from tide.core.processes import alive
        pid=status['refill']['pid']
        deadline=time.monotonic()+5
        while alive(pid) and time.monotonic()<deadline:time.sleep(.02)
        self.assertFalse(alive(pid),'Worker must exit before removing its temporary data')


    def test_old_task_policy_skips_new_delivery_without_erasing_history(self):
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        self.seed(3)
        state = self.store.state()
        old, current, knowledge = state['cards']
        old['task'] = current['task'] = {'purpose': 'fun'}
        current['taskPolicyVersion'] = TASK_POLICY_VERSION
        self.store.save(state)
        result = self.store.show(self.request, refill=False)
        self.assertEqual({c['id'] for c in result['cards']}, {current['id'], knowledge['id']})
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(self.store.get(old['id'])['task'], old['task'])
        self.store.feedback(old['id'], 'liked')
        self.assertEqual(self.store.get(old['id'])['feedback'], 'saved')
        # A policy update must not erase an already delivered selection or receipt.
        state = self.store.state()
        for card in state['cards']:
            if card['id'] == current['id']: card['taskPolicyVersion'] = 0
        self.store.save(state)
        retry = self.store.show(self.request, request_id=result['requestId'], refill=False)
        self.assertEqual(retry['cards'], result['cards'])

    def test_display_cli_preserves_content_choices_and_cross_format_retry(self):
        from tide.app.skill_display import display_result
        self.seed(5)
        state = self.store.state()
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        state['cards'][0]['task'] = {'purpose': 'fun'}
        state['cards'][0]['taskPolicyVersion'] = TASK_POLICY_VERSION
        self.store.save(state)
        original = self.store.show(self.request, request_id='display-retry', refill=False)
        args = [sys.executable, str(ENTRY), '--data-dir', str(self.store.directory),
                '--settings-dir', str(self.store.settings_directory), 'show', '--project', str(self.root),
                '--history', 'off', '--external', 'off', '--no-refill',
                '--request-id', 'display-retry', '--format', 'display']
        out = subprocess.run(args, capture_output=True, text=True, timeout=15, check=True)
        compact = json.loads(out.stdout)
        self.assertEqual(compact, display_result(original))
        self.assertEqual(len(compact['choices']), 5)
        for n, (card, choice) in enumerate(zip(original['cards'], compact['choices']), 1):
            expected_badge = '互动项目' if n == 1 else '延伸阅读'
            self.assertIn(f"> {n} · {expected_badge}\n\n{card['presentation']}", compact['display'])
            self.assertEqual(choice['id'], card['id'])
            self.assertEqual(choice['action'], 'start' if n == 1 else 'get')
            self.assertNotIn(card['id'], compact['display'])
        self.assertEqual(set(compact), {'display', 'choices', 'requestId'})
        self.assertEqual(len(self.store.state()['exposures']), 5)
        # Original JSON command remains available and does not deliver again.
        out = subprocess.run(args[:-1]+['json'], capture_output=True, text=True, timeout=15, check=True)
        self.assertEqual(json.loads(out.stdout)['cards'], original['cards'])
        self.assertEqual(len(self.store.state()['exposures']), 5)
        self.assertTrue(self.store.get(compact['choices'][1]['id']))
        self.assertEqual(self.store.start(compact['choices'][0]['id'])['status'], 'ready')

    def test_display_empty_and_failed_background_need_no_second_lookup(self):
        from tide.app.skill_display import display_result
        for status in ('queued', 'running', 'disabled', 'failed', 'partial', 'idle'):
            result = display_result({'cards': [], 'requestId': 'empty',
                                     'refill': {'status': status, 'error': 'fixture failure'}})
            self.assertTrue(result['display'])
            self.assertEqual(result['choices'], [])
            if status in ('failed', 'partial'):
                self.assertIn('fixture failure', result['display'])
            elif status == 'disabled':
                self.assertNotIn('正在准备', result['display'])
        self.seed(2)
        def failed(_): raise OSError('unavailable')
        original = self.store.show(self.request, launch=failed)
        compact = display_result(original)
        self.assertEqual(len(compact['choices']), 2)
        from tide.app.localization import text
        language='en' if original.get('language')=='en' else 'zh-CN'
        self.assertIn(text(original['refill']['error'],language), compact['display'])
        self.assertNotIn('pid', compact)
        retry = display_result(self.store.show(self.request, request_id=original['requestId']))
        self.assertEqual(retry, compact)

    def test_display_legacy_receipt_and_invalid_state(self):
        from tide.app.skill_display import display_result
        self.seed(1)
        first = self.store.show(self.request, request_id='old-format', refill=False)
        state = self.store.state()
        del state['deliveries']['old-format']['result']['cards'][0]['kind']
        self.store.save(state)
        result = display_result(self.store.show(self.request, request_id='old-format', refill=False))
        self.assertEqual(result['choices'][0]['action'], 'get')
        self.assertIn(first['cards'][0]['presentation'], result['display'])
        self.store.path.write_text('invalid json')
        args = [sys.executable, str(ENTRY), '--data-dir', str(self.store.directory),
                'show', '--project', str(self.root), '--format', 'display', '--no-refill']
        out = subprocess.run(args, capture_output=True, text=True, timeout=15)
        self.assertEqual(out.returncode, 1)
        error = json.loads(out.stderr)
        self.assertIn(error['error'], error['display'])
        self.assertEqual(self.store.path.read_text(), 'invalid json')

    def test_web_channel_preview_does_not_consume_skill_stock(self):
        from tide.app.application import Application
        from tide.app.web_feed import WebFeedService
        self.seed(12)
        web_first = self.store.show(self.request, limit=5, request_id='web-batch-1', refill=False, channel='web')
        self.assertEqual(len(web_first['cards']), 5)
        summary_after_web = self.store.status(self.request)['inventory']
        self.assertEqual(summary_after_web['consumed'], 0)
        self.assertEqual(summary_after_web['available'], 12)
        projected = WebFeedService(Application(self.store.settings_directory, self.store.directory)).public()['topics']
        self.assertEqual({c['id'] for c in projected}, {c['id'] for c in web_first['cards']})
        web_second = self.store.show(self.request, limit=5, request_id='web-batch-2', refill=False, channel='web')
        self.assertEqual(len(web_second['cards']), 5)
        self.assertTrue({c['id'] for c in web_first['cards']}.isdisjoint(c['id'] for c in web_second['cards']))
        skill_batch = self.store.show(self.request, limit=5, request_id='skill-batch-1', refill=False)
        self.assertEqual(len(skill_batch['cards']), 5)
        summary_after_skill = self.store.status(self.request)['inventory']
        self.assertEqual(summary_after_skill['consumed'], 5)
        self.assertEqual(summary_after_skill['available'], 7)

    def test_empty_project_scope_with_excluded_sessions_does_not_fail_preparation(self):
        fake_scan = {
            'sessions': [],
            'providers': [{'source': 'Codex', 'found': 10, 'scanned': 10, 'loaded': 0,
                           'errors': 0, 'exists': True, 'emptyOrUnsupported': 1, 'excluded': 9}],
        }
        with patch('tide.recommendation.generation.evidence_preparation.SessionStore.scan', return_value=fake_scan):
            batch = self.store.prepare(project=str(self.root), history='project', external='off')
        self.assertTrue(batch['id'].startswith('batch-'))
        self.assertTrue(any('No recent sessions are available' in w for w in batch['warnings']))

    def test_display_renders_distinct_type_badges_across_categories_and_languages(self):
        from tide.app.skill_display import display_result
        from tide.recommendation.reading.card_presentation import card_type_label, card_view_tags
        paper = {'id': 'c-paper', 'title': 'Fault RCA', 'direction': '连接新发现',
                 'presentation': '**Fault RCA**\n\nSummary.\n\n来源：[Paper](https://arxiv.org/abs/2601.00001)',
                 'externalReferences': [{'url': 'https://arxiv.org/abs/2601.00001'}]}
        repo = {'id': 'c-repo', 'title': 'Video Use', 'direction': '自由探索',
                'presentation': '**Video Use**\n\nSummary.\n\n来源：[browser-use/video-use](https://github.com/browser-use/video-use)',
                'externalReferences': [{'url': 'https://github.com/browser-use/video-use'}]}
        product = {'id': 'c-prod', 'title': 'Codex Cloud', 'direction': '连接新发现',
                   'editorialReview': {'valueBasis': 'discovery'},
                   'presentation': '**Codex Cloud**\n\nSummary.\n\n来源：[OpenAI](https://openai.com/index/codex)',
                   'externalReferences': [{'url': 'https://openai.com/index/codex'}]}
        disc = {'id': 'c-disc', 'title': 'Hex Stack Smash', 'direction': '自由探索',
                'presentation': '**Hex Stack Smash**\n\nSummary.\n\n来源：[HN](https://news.ycombinator.com/item?id=99)',
                'externalReferences': [{'url': 'https://news.ycombinator.com/item?id=99'}]}
        sub = {'id': 'c-sub', 'title': 'Weekly Digest', 'direction': '连接新发现',
               'acquisition': ['subscription'],
               'presentation': '**Weekly Digest**\n\nSummary.\n\n来源：[InfoQ](https://www.infoq.cn/article/demo)',
               'externalReferences': [{'url': 'https://www.infoq.cn/article/demo', 'discoveryMethods': ['subscription']}]}
        skill = {'id': 'c-skill', 'title': 'Schema Guard', 'isSkillRecommendation': True,
                 'skillMeta': {'id': 'schema-guard', 'installCommand': 'npx skills add x'},
                 'presentation': '**Schema Guard**\n\nSummary.'}
        game = {'id': 'c-game', 'title': 'Hex Detective', 'kind': 'task',
                'task': {'purpose': 'fun'}, 'presentation': '**Hex Detective**\n\nSummary.'}
        proj = {'id': 'c-proj', 'title': 'Contrast Checker', 'kind': 'task',
                'task': {'purpose': 'useful'}, 'presentation': '**Contrast Checker**\n\nSummary.'}
        todo = {'id': 'c-todo', 'title': 'Finish migration', 'kind': 'todo',
                'presentation': '**Finish migration**\n\nSummary.'}
        cards = [
            {'id': paper['id'], 'presentation': paper['presentation'], 'kind': 'knowledge', **card_view_tags(paper)},
            {'id': repo['id'], 'presentation': repo['presentation'], 'kind': 'knowledge', **card_view_tags(repo)},
            {'id': product['id'], 'presentation': product['presentation'], 'kind': 'knowledge', **card_view_tags(product)},
            {'id': disc['id'], 'presentation': disc['presentation'], 'kind': 'knowledge', **card_view_tags(disc)},
            {'id': sub['id'], 'presentation': sub['presentation'], 'kind': 'knowledge', **card_view_tags(sub)},
            skill,
            {'id': game['id'], 'presentation': game['presentation'], 'kind': 'task', **card_view_tags(game)},
            {'id': proj['id'], 'presentation': proj['presentation'], 'kind': 'task', **card_view_tags(proj)},
            todo,
        ]
        for c in cards:
            zh_label = card_type_label(c, 'zh-CN')
            self.assertEqual(len(zh_label), 4, zh_label)
            self.assertTrue(all('\u4e00' <= ch <= '\u9fff' for ch in zh_label), zh_label)
        zh = display_result({'requestId': 'r-zh', 'language': 'zh-CN', 'cards': cards})['display']
        en = display_result({'requestId': 'r-en', 'language': 'en', 'cards': cards})['display']
        self.assertNotIn('`', zh.splitlines()[0])
        for expected in ('> 1 · 论文研究\n\n### Fault RCA',
                         '> 2 · 开源项目\n\n### Video Use',
                         '> 3 · 前沿产品\n\n### Codex Cloud',
                         '> 4 · 社区讨论\n\n### Hex Stack Smash',
                         '> 5 · 精选订阅\n\n### Weekly Digest',
                         '> 6 · 实用技能\n\n### Schema Guard',
                         '> 7 · 互动项目\n\n### Hex Detective',
                         '> 8 · 动手项目\n\n### Contrast Checker',
                         '> 9 · 待办事项\n\n### Finish migration'):
            self.assertIn(expected, zh)
        for expected in ('> 1 · Research\n\n### Fault RCA',
                         '> 2 · Open Source\n\n### Video Use',
                         '> 3 · AI Launch\n\n### Codex Cloud',
                         '> 4 · Discussion\n\n### Hex Stack Smash',
                         '> 5 · Curated\n\n### Weekly Digest',
                         '> 6 · Agent Skill\n\n### Schema Guard',
                         '> 7 · Interactive Build\n\n### Hex Detective',
                         '> 8 · Build Project\n\n### Contrast Checker',
                         '> 9 · Open Task\n\n### Finish migration'):
            self.assertIn(expected, en)


if __name__ == '__main__': unittest.main()

class RefillDemandTests(unittest.TestCase):
    def test_existing_stock_does_not_impose_an_exploration_quota(self):
        with tempfile.TemporaryDirectory() as root:
            store=FeedStore(Path(root)/'state',Path(root)/'settings')
            request={'project':root,'history':'project','external':'cached','mode':'auto'}
            scope=store.scope(request)
            job={'id':'test-demand','status':'queued','createdAt':time.time(),'request':request,'scope':scope,'target':48}
            store.save({'cards':[],'jobs':{scope:job}})
            seen=[]
            def inventory(state,scope,now,request=None,*,balance=True):
                return [] if balance else [{'references':[]},{'references':[]}]
            def generate(store,job,scope):
                seen.append(job)
                return {'generated':0,'error':'No matching material.'}
            with patch.object(store,'_inventory',side_effect=inventory):
                store.run_job('test-demand',generator=generate)
            self.assertNotIn('_explorationBudget',seen[0]['request'])
            self.assertTrue(seen[0]['bootstrap'])

    def test_material_shortfall_does_not_repeat_exhausted_pipeline(self):
        with tempfile.TemporaryDirectory() as root:
            store=FeedStore(Path(root)/'state',Path(root)/'settings')
            request={'project':root,'history':'off','external':'cached','mode':'auto'}
            scope=store.scope(request)
            store.save({'cards':[],'jobs':{scope:{'id':'retry-supply','status':'queued',
                'createdAt':time.time(),'request':request,'scope':scope,'target':48}}})
            calls=[]
            def generate(store,job,scope):
                calls.append(job)
                return {'generated':0,'error':'还差 12 张：相关材料不足。'}
            store.run_job('retry-supply',generator=generate)
            self.assertEqual(len(calls),1)
            self.assertEqual(store.state()['jobs'][scope]['status'],'failed')

    def test_show_strips_bulky_job_telemetry_and_records_delivery_metadata(self):
        from tide.recommendation.reading.behavior_feedback import record_selection
        from tide.recommendation.quality.evidence_quality import content_key
        with tempfile.TemporaryDirectory() as root:
            store=FeedStore(Path(root)/'state',Path(root)/'settings')
            request={'project':root,'history':'off','external':'off','mode':'auto',
                     'types':['knowledge'],'execution':{'agent':'codex','provider':'codex'}}
            scope=store.scope(request)
            now=time.time()
            card={'id':'card-1','title':'Compact delivery check','hook':'Fast ledger write.',
                  'why':'Verified reason.','category':'0','direction':'自由探索','references':[],
                  'presentation':'Title\n\nHook','createdAt':'2026-11-24T00:00:00Z',
                  'cacheScope':scope,'validUntil':now+3600,'sourcePolicyVersion':2,'acquisition':['search'],
                  'evidenceSupport':{'version':1,'reason':'Verified upstream fixture.'},
                  'externalReferences':[{'web_id':'w-1','url':'https://example.org/compact','title':'Compact','source':'fixture','seed':False}]}
            card['evidenceSupport']['contentKey']=content_key(card)
            job={'id':'active-job','status':'running','createdAt':now,'heartbeatAt':now,
                 'pid':os.getpid(),'request':request,'scope':scope,'target':20,
                 'calls':[{'stage':'social-search','model':'test-m','seconds':1.2,'status':'ok',
                           'queries':['q1','q2'],'workers':[{'channel':'hn','status':'ok','seconds':0.4,'queries':['q1'],'qualityDecisions':[{'ok':True}]}]}],
                 'timeline':[{'event':'wave'}]*20,'activity':[{'lane':'publish','status':'completed','cardId':'card-1'}],'waveDiagnostics':[{'wave':1}]}
            store.save({'cards':[card],'exposures':[],'jobs':{store.job_key(scope,request):job}})
            shown=store.show(request,request_id='req-compact',refill=True,launch=lambda _:SimpleNamespace(pid=os.getpid()))
            for bulky in ('calls','timeline','activity','waveDiagnostics'):
                self.assertNotIn(bulky,shown['refill'])
            persisted=store.state()
            receipt=persisted['deliveries']['req-compact']
            self.assertIsInstance(receipt.get('deliveredAt'),float)
            self.assertEqual(receipt.get('request',{}).get('execution',{}).get('agent'),'codex')
            for bulky in ('calls','timeline','activity','waveDiagnostics'):
                self.assertNotIn(bulky,receipt['result']['refill'])
            status_calls=store.status(request)['refill']['calls']
            self.assertEqual(status_calls[0]['status'],'ok')
            self.assertNotIn('queries',status_calls[0])
            self.assertNotIn('queries',status_calls[0]['workers'][0])
            record_selection(store,'card-1',now=now+1)
            events=store.state()['selectionEvents']
            self.assertEqual(events[-1]['agent'],'codex')
            self.assertEqual(events[-1]['project'],str(Path(root).resolve()))

    def test_ledger_compaction_bounds_deliveries_and_trims_old_job_history(self):
        with tempfile.TemporaryDirectory() as root:
            store=FeedStore(Path(root)/'state',Path(root)/'settings')
            deliveries={f'r-{i}':{'scope':'s','requestKey':'k','deliveredAt':float(i),
                                  'result':{'cards':[],'refill':{'status':'running','calls':[{'stage':'x'}],'timeline':[1]}}}
                        for i in range(300)}
            history=[{'id':f'j-{i}','status':'completed','createdAt':float(i),
                      'timeline':[{'t':i}],'activity':[{'step':i}],'waveDiagnostics':[{'w':i}]}
                     for i in range(60)]
            store.save({'cards':[],'deliveries':deliveries,'jobHistory':history})
            saved=store.state()
            self.assertEqual(len(saved['deliveries']),250)
            self.assertNotIn('r-0',saved['deliveries'])
            self.assertIn('r-299',saved['deliveries'])
            self.assertNotIn('calls',saved['deliveries']['r-299']['result']['refill'])
            self.assertEqual(len(saved['jobHistory']),60)
            self.assertNotIn('timeline',saved['jobHistory'][0])
            self.assertIn('timeline',saved['jobHistory'][-1])

    def test_warmup_cli_accepts_type_topic_exclude_and_count_filters(self):
        import io
        from tide.app import skill_cli
        captured = {}
        class FakeApp:
            def __init__(self, *args, **kwargs):
                self.feed = SimpleNamespace(directory=Path('/tmp'))
            def warmup(self, request, min_ready=10, timeout=900, progress=None):
                captured['request'] = request
                captured['min_ready'] = min_ready
                return {'ready': True, 'available': 4, 'readyTarget': min_ready, 'stockTarget': 100,
                        'language': 'en', 'refill': {'status': 'idle'}, 'todoRefresh': {'status': 'idle'}}
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as root, \
             patch('tide.app.application.Application', FakeApp), \
             patch('sys.stdout', buf):
            code = skill_cli.main([
                '--data-dir', root, '--settings-dir', root,
                'warmup', '--type', 'artifact', '--topic', 'compiler',
                '--exclude-topic', 'crypto', '--count', '4', '--min-ready', '4', '--wait', '0',
            ])
        self.assertEqual(code, 0)
        self.assertEqual(captured['request']['type'], 'artifact')
        self.assertEqual(captured['request']['topic'], 'compiler')
        self.assertEqual(captured['request']['excludeTopics'], ['crypto'])
        self.assertEqual(captured['request']['limit'], 4)

    def test_normalize_request_maps_warmup_cli_aliases_end_to_end(self):
        from tide.core.settings import DEFAULTS
        from tide.core.feed_request import normalize_request
        normalized = normalize_request({'type': 'artifact', 'topic': 'compiler', 'limit': 4}, DEFAULTS)
        self.assertEqual(normalized['types'], ['artifact'])
        self.assertEqual(normalized['topics'], ['compiler'])
        self.assertEqual(normalized['count'], 4)
        skill_norm = normalize_request({'type': 'skill', 'limit': 3}, DEFAULTS)
        self.assertEqual(skill_norm['types'], ['knowledge'])
        self.assertIn('skills.sh', skill_norm['topics'])
        self.assertEqual(skill_norm['count'], 3)
        reading_norm = normalize_request({'type': 'reading'}, DEFAULTS)
        self.assertEqual(reading_norm['types'], ['knowledge'])

    def test_card_publication_supports_14_day_ttl_and_caps_same_topic_ready_stock(self):
        from tide.recommendation.quality.editorial import VERSION as ED_VERSION
        with tempfile.TemporaryDirectory() as root:
            store = FeedStore(Path(root) / 'state', Path(root) / 'settings')
            samples = [
                ('Timeout cascade cuts coding agent GPU hours by 33%', 'Timeout cascade routing runs a small model first and escalates to a larger model only on failure or timeout.'),
                ('Sandbox replay isolates flaky tool-call loops in agents', 'Deterministic sandbox replay captures tool-call state transitions to reproduce agent regression loops.'),
                ('Context compaction reduces multi-file patch latency', 'Structured summary checkpoints keep agent context compact across multi-file repository edits.'),
                ('Prompt caching halves multi-turn verification cost', 'Prefix-aligned prompt caching avoids recomputing shared system instructions across verification steps.'),
            ]
            mats = [
                {'id': f'w-{idx}', 'url': f'https://example.org/agent-study-{idx}', 'title': title,
                 'text': body, 'source': f'source-{idx}.org', 'discoveryMethods': ['search']}
                for idx, (title, body) in enumerate(samples, 1)
            ]
            batch = store.prepare(root, history='off', external='off', intent={'language': 'en'},
                                  materials={'materials': mats}, context={'items': []})
            def make_cand(idx, topic, mat, ttl_hours=336):
                return {
                    'title': mat['title'],
                    'hook': mat['text'],
                    'why': f'Concrete mechanism {idx} for AI coding agents.',
                    'category': '趣味实验',
                    'direction': '自由探索',
                    'value': 0.9,
                    'expiresInHours': ttl_hours,
                    'editorialReview': {'version': ED_VERSION, 'priority': 'useful', 'valueBasis': 'explanation',
                                        'reason': 'Verified.', 'topic': topic, 'entity': '', 'concept': f'concept-{idx}'},
                    'externalReferences': [{'web_id': mat['id'], 'quote': mat['text']}],
                }
            before = time.time()
            bmats = batch['materials']
            pub = store.publish(batch['id'], {'candidates': [
                make_cand(1, 'AI coding agents', bmats[0], 336),
                make_cand(2, 'AI coding agents', bmats[1], 400),
                make_cand(3, 'AI coding agents', bmats[2], 240),
            ]})
            self.assertEqual(len(pub['cards']), 2)
            self.assertEqual(pub['rejections'].get('duplicate_topic_stock'), 1)
            # First card preserves 336h TTL, second is clamped to 336h (14 days).
            self.assertAlmostEqual(pub['cards'][0]['validUntil'], before + 336 * 3600, delta=15)
            self.assertAlmostEqual(pub['cards'][1]['validUntil'], before + 336 * 3600, delta=15)
            # Explicit --topic requests bypass the same-topic ready-stock cap.
            topic_batch = store.prepare(root, history='off', external='off',
                                        intent={'language': 'en', 'topics': ['AI coding agents']},
                                        materials={'materials': mats[3:]},
                                        context={'items': []})
            topic_batch['requestCriteria'] = {'language': 'en', 'topics': ['AI coding agents']}
            write_json(store.directory / 'batches' / (topic_batch['id'] + '.json'), topic_batch)
            pub_explicit = store.publish(topic_batch['id'], {'candidates': [make_cand(4, 'AI coding agents', topic_batch['materials'][0], 240)]})
            self.assertEqual(len(pub_explicit['cards']), 1)
            self.assertEqual(pub_explicit['rejections'].get('duplicate_topic_stock', 0), 0)

    def test_near_expiry_rescue_surfaces_strong_expiring_card_before_fresh_peer(self):
        from datetime import datetime, timezone
        from tide.feed.feed_inventory import inventory
        from tide.recommendation.quality.evidence_quality import content_key
        with tempfile.TemporaryDirectory() as root:
            store = FeedStore(Path(root) / 'state', Path(root) / 'settings')
            req = {'project': root, 'history': 'off', 'external': 'off', 'mode': 'auto', 'language': 'en', 'types': ['knowledge']}
            scope = store.scope(req)
            now = time.time()
            created_old = datetime.fromtimestamp(now - 10 * 86400, timezone.utc).isoformat()
            def strong_card(cid, title, valid_until):
                c = {
                    'id': cid, 'title': title, 'hook': f'{title} measured benchmark.',
                    'why': 'Strong standout insight.', 'category': '0', 'direction': 'Explore',
                    'references': [], 'presentation': f'{title}\n\nDetail',
                    'createdAt': created_old, 'cacheScope': scope, 'language': 'en',
                    'validUntil': valid_until, 'sourcePolicyVersion': 2, 'acquisition': ['search'],
                    'editorialReview': {'verdict': 'publish', 'priority': 'standout', 'topic': cid},
                    'evidenceSupport': {'version': 1, 'reason': 'Verified.'},
                    'externalReferences': [{'web_id': cid, 'url': f'https://example.org/{cid}', 'title': title, 'source': 'fixture', 'seed': False}],
                }
                c['evidenceSupport']['contentKey'] = content_key(c)
                return c
            fresh = strong_card('fresh-standout', 'Fresh standout systems study', now + 240 * 3600)
            expiring = strong_card('expiring-standout', 'Expiring standout systems study', now + 6 * 3600)
            state = {'cards': [fresh, expiring], 'exposures': []}
            ranked = inventory(store, state, scope, now, req, balance=False)
            self.assertEqual([c['id'] for c in ranked], ['expiring-standout', 'fresh-standout'])

    def test_prepare_batches_caps_same_topic_headroom_and_generate_skips_saturated_evidence_check(self):
        from test_material_quality import approved_sources
        from tide.recommendation.generation.skill_generation import generate, prepare_batches
        from tide.recommendation.quality.editorial import VERSION as ED_VERSION
        from tide.sources.material_quality import decision, fingerprint
        with tempfile.TemporaryDirectory() as root:
            store = FeedStore(Path(root) / 'state', Path(root) / 'settings')
            from types import SimpleNamespace
            req = {'project': root, 'history': 'off', 'external': 'cached', 'mode': 'learn', 'language': 'en', 'types': ['knowledge']}
            scope = store.scope(req)
            mats = []
            qmap = {}
            for i in range(5):
                text = f'Measured architecture benchmark {i} explaining agent memory compaction tradeoffs in production. ' * 4
                m = {'id': f'cap-m-{i}', 'url': f'https://example.org/cap/{i}', 'title': f'Agent Memory {i}',
                     'source': 'fixture', 'text': text, 'discoveryMethods': ['search']}
                rev = {**approved_sources([m])['reviews'][0], 'topic': 'Agent Memory Systems', 'concept': f'memory-compaction-{i}'}
                q = decision(rev, text)
                m['materialQuality'] = q
                qmap[fingerprint(m)] = q
                mats.append(m)
            write_json(store.settings_directory / 'material-quality.json', qmap)
            job = {'id': 'cap-job', 'count': 4, 'request': req}
            corpus = SimpleNamespace(load=lambda: {'items': mats, 'errors': []}, cached=lambda: {'items': mats, 'errors': []})
            # Prepare batches with 5 same-topic materials: wave cap bounds it to TOPIC_STOCK_CAP (2).
            with patch('tide.recommendation.generation.skill_generation.build_discovery_store', return_value=corpus), \
                 patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda rows, **_kw: rows):
                parts = prepare_batches(store, job, scope, [2, 2])
            all_part_mats = [m['id'] for p in parts for m in p['materials']]
            self.assertEqual(len(all_part_mats), 2)

            # Now saturate ready stock with 2 published cards on the same topic, then verify generate()
            # skips evidence-support LLM check for a reading card carrying the saturated editorialReview.
            now = time.time()
            state = store.state()
            state['cards'] = [
                {'id': f'ready-cap-{i}', 'title': f'Existing {i}', 'hook': f'Existing hook {i}.',
                 'cacheScope': scope, 'language': 'en', 'validUntil': now + 36000,
                 'editorialReview': {'version': ED_VERSION, 'priority': 'useful', 'valueBasis': 'explanation',
                                     'reason': 'ok', 'topic': 'Agent Memory Systems', 'entity': '', 'concept': f'old-{i}'}}
                for i in range(2)
            ]
            store.save(state)
            batch = store.prepare(root, history='off', external='off', intent={'language': 'en'},
                                  materials={'materials': [mats[2]]}, context={'items': []})
            batch['cacheScope'] = scope
            bmat = batch['materials'][0]
            bmat['materialQuality'] = mats[2]['materialQuality']
            stages = []
            def fake_model(prompt_text, schema, stage='skill-refill'):
                stages.append(stage)
                if stage == 'skill-refill':
                    return {'candidates': [{
                        'title': 'Third Agent Memory Study',
                        'hook': 'Concrete architecture benchmark explaining compaction latency under sustained load.',
                        'why': 'Relevant to agent memory.', 'category': '工程实战', 'direction': '自由探索',
                        'value': 0.9, 'matchesRequest': True,
                        'externalReferences': [{'web_id': bmat['id'], 'quote': bmat['text'][:80]}],
                    }]}, 'fixture'
                raise AssertionError(f'Unexpected downstream LLM stage called on saturated reading card: {stage}')
            fake_model.calls = []
            res = generate(store, {'id': 'sat-job', 'count': 1, 'request': req}, scope, fake_model, batch)
            self.assertEqual(stages, ['skill-refill'])
            self.assertEqual(res['generated'], 0)
            self.assertEqual(res['rejections'].get('duplicate_topic_stock'), 1)

    def test_prepare_past_retains_earlier_task_cards_beyond_thirty_recent_reading_cards(self):
        with tempfile.TemporaryDirectory() as root:
            store = FeedStore(Path(root) / 'state', Path(root) / 'settings')
            now = time.time()
            state = store.state()
            old_task = {
                'id': 'old-task-1', 'title': 'Async State Race Lab', 'direction': '继续深挖',
                'validUntil': now + 36000, 'editorialReview': {'topic': 'Software Testing', 'concept': 'replay race'},
                'task': {'format': 'tool', 'purpose': 'useful', 'materials': 'sample', 'outcome': 'ok', 'steps': ['a', 'b']},
            }
            newer_reading = [
                {'id': f'read-{i}', 'title': f'Reading {i}', 'direction': '自由探索', 'validUntil': now + 36000}
                for i in range(35)
            ]
            state['cards'] = [old_task, *newer_reading]
            store.save(state)
            batch = store.prepare(root, history='off', external='off', intent={'language': 'en'}, context={'items': []})
            past_by_id = {row['id']: row for row in batch['past']}
            self.assertIn('old-task-1', past_by_id)
            self.assertEqual(past_by_id['old-task-1'].get('kind'), 'task')


