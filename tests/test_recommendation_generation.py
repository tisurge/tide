"""Tests for dual-channel Web/Skill refill parity, continuation, and language-scoped paper caps."""
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.core.settings import SettingsStore
from tide.feed.refill_continuation import continue_refill


def _card(idx, scope, base_scope, *, url=None, title=None, topic=None, delivered_at=None, web_shown_at=None):
    now = time.time()
    title = title or f'Systems insight {idx} ' + hashlib.sha256(f'{idx}'.encode()).hexdigest()[:8]
    url = url or f'https://pub{idx}.example.org/post-{idx}'
    row = {
        'id': 'idea-' + hashlib.sha256(f'{idx}-{title}'.encode()).hexdigest()[:24],
        'title': title,
        'hook': f'Concrete engineering breakdown {idx}. ' * 3,
        'why': 'Directly verifiable systems engineering lesson.',
        'category': '工程实践',
        'direction': '自由探索',
        'references': [],
        'createdAt': '2026-11-30T00:00:00Z',
        'cacheScope': scope,
        'baseScope': base_scope,
        'language': 'zh-CN',
        'validUntil': now + 7200,
        'presentation': f'**{title}**\n\nConcrete body {idx}.',
        'sourcePolicyVersion': 2,
        'acquisition': ['search'],
        'externalReferences': [{'web_id': f'web-{idx}', 'url': url, 'title': title, 'source': f'pub{idx}.example.org', 'seed': False}],
    }
    if topic:
        row['editorialReview'] = {
            'version': 3, 'priority': 'useful', 'valueBasis': 'explanation',
            'reason': 'Useful', 'topic': topic, 'entity': '', 'concept': f'c-{idx}',
        }
    if delivered_at is not None:
        row['deliveredAt'] = delivered_at
    if web_shown_at is not None:
        row['webShownAt'] = web_shown_at
    return row


class DualChannelRefillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = Application(self.root / 'settings', self.root / 'state')
        SettingsStore(self.root / 'settings').set('defaults.language', 'zh-CN')
        SettingsStore(self.root / 'settings').set('generation.stockTarget', 5)
        self.req = self.app.request({'project': str(self.root), 'history': 'off', 'external': 'off', 'types': ['knowledge']})
        self.scope = self.app.feed.scope(self.req)
        self.base_scope = self.app.feed.base_scope(self.req)

    def test_web_exhausting_stock_refills_and_serves_second_batch_while_preserving_skill_stock(self):
        initial = [_card(i, self.scope, self.base_scope) for i in range(5)]
        self.app.feed.save({'cards': initial})

        spawned = []
        batch1 = self.app.feed.show(
            self.req, limit=5, request_id='web-b1', refill=True, channel='web',
            launch=lambda jid: (spawned.append(jid), SimpleNamespace(pid=os.getpid()))[1],
        )
        self.assertEqual(len(batch1['cards']), 5)
        self.assertEqual(batch1['remaining'], 0)
        self.assertEqual(len(spawned), 1)
        job_id = spawned[0]

        waves_run = []

        def fake_gen(store, job, scope):
            waves_run.append(job['count'])
            with store.transaction() as st:
                base = len(st['cards'])
                for offset in range(5):
                    st['cards'].append(_card(100 + base + offset, scope, self.base_scope))
            return {'generated': 5}

        self.app.feed.run_job(job_id, generator=fake_gen)
        job_after = self.app.feed.state()['jobs'][self.app.feed.job_key(self.scope, self.req)]
        self.assertEqual(job_after['status'], 'completed')
        self.assertEqual(job_after['stopReason'], 'stock_filled')
        self.assertEqual(len(waves_run), 1)

        batch2 = self.app.feed.show(self.req, limit=5, request_id='web-b2', refill=False, channel='web')
        self.assertEqual(len(batch2['cards']), 5)
        self.assertTrue({c['id'] for c in batch1['cards']}.isdisjoint(c['id'] for c in batch2['cards']))

        # Skill channel keeps independent delivery state across all 10 cards.
        skill_b1 = self.app.feed.show(self.req, limit=5, request_id='skill-b1', refill=False, channel='skill')
        skill_b2 = self.app.feed.show(self.req, limit=5, request_id='skill-b2', refill=False, channel='skill')
        self.assertEqual(len(skill_b1['cards']), 5)
        self.assertEqual(len(skill_b2['cards']), 5)

    def test_shared_skill_web_continuation_continues_when_web_is_still_empty(self):
        now = time.time()
        cards = [_card(i, self.scope, self.base_scope, web_shown_at=now - 30) for i in range(5)]
        job_key = self.app.feed.job_key(self.scope, self.req)
        old_job = {
            'id': 'job-shared-1',
            'status': 'completed',
            'stopReason': 'wave_limit',
            'generated': 5,
            'target': 5,
            'continuationCount': 0,
            'channel': 'skill',
            'channels': ['skill', 'web'],
            'request': self.req,
            'scope': self.scope,
            'createdAt': now - 60,
        }
        self.app.feed.save({'cards': cards, 'exposures': [], 'jobs': {job_key: old_job}, 'jobHistory': []})
        spawned = []
        result = continue_refill(
            self.app.feed, 'job-shared-1', self.scope, self.req,
            launch=lambda jid: (spawned.append(jid), SimpleNamespace(pid=os.getpid()))[1],
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(spawned), 1)
        new_job = self.app.feed.state()['jobs'][job_key]
        self.assertEqual(new_job['channel'], 'web')
        self.assertIn('web', new_job['channels'])

    def test_refresh_only_worker_continues_when_web_joins_mid_wave(self):
        from tide.feed.refill_worker import run_job
        now = time.time()
        cards = [_card(i, self.scope, self.base_scope, web_shown_at=now - 30) for i in range(10)]
        self.app.settings.update({'generation': {'stockTarget': 10}})
        job_key = self.app.feed.job_key(self.scope, self.req)
        job = {
            'id': 'job-refresh-join',
            'status': 'queued',
            'scope': self.scope,
            'request': self.req,
            'channel': 'skill',
            'channels': ['skill'],
            'refreshOnly': True,
            'target': 10,
            'generated': 0,
            'createdAt': now - 5,
            'updatedAt': now - 5,
        }
        self.app.feed.save({
            'cards': cards,
            'jobs': {job_key: job},
            'stockUnderstanding': {self.scope: 'v1'},
        })

        prepare_calls = []
        gen_calls = []

        def fake_prepare(store, j, scope, counts):
            prepare_calls.append(len(prepare_calls))
            st = store.state()
            live = st['jobs'][job_key]
            live['refreshOnly'] = False
            live['channels'] = ['skill', 'web']
            store.save(st)
            return [{'understanding': {'version': 'v1'}, 'materials': [], 'poolOwner': None}]

        def fake_wave(store, j, scope, parts=None):
            idx = len(gen_calls)
            gen_calls.append(idx)
            st = store.state()
            added = []
            for k in range(5):
                cid = f'web-gen-{idx}-{k}'
                c = _card(100 + idx * 10 + k, self.scope, self.base_scope, title=f'Fresh web {cid}')
                c['id'] = cid
                st['cards'].append(c)
                added.append(c)
            store.save(st)
            return [{'generated': 5, 'accepted': added, 'rejected': [], 'understandingVersion': 'v1'}]

        with patch('tide.core.providers.ModelClient.require_cli', return_value=None), \
             patch('tide.recommendation.generation.skill_generation.prepare_batches', side_effect=fake_prepare), \
             patch('tide.recommendation.generation.skill_generation.generate_shards', side_effect=fake_wave), \
             patch('tide.recommendation.generation.skill_generation.generate_wave', side_effect=fake_wave), \
             patch('tide.feed.refill_continuation.prepare_continue_in_state', return_value=(None, None)):
            run_job(self.app.feed, 'job-refresh-join')

        self.assertEqual(len(gen_calls), 2)
        final_job = self.app.feed.state()['jobs'][job_key]
        self.assertEqual(final_job.get('stopReason'), 'stock_filled')

    def test_shared_refill_continuation_preserves_starved_web_when_pending_skill_request_exists(self):
        now = time.time()
        cards = [_card(i, self.scope, self.base_scope, web_shown_at=now - 30) for i in range(6)]
        job_key = self.app.feed.job_key(self.scope, self.req)
        pending_skill_req = {**self.req, 'count': 6}
        old_job = {
            'id': 'job-shared-pending',
            'status': 'partial',
            'stopReason': 'wave_limit',
            'generated': 5,
            'target': 5,
            'continuationCount': 0,
            'channel': 'web',
            'channels': ['web', 'skill'],
            'pendingRequest': pending_skill_req,
            'pendingChannel': 'skill',
            'request': self.req,
            'scope': self.scope,
            'createdAt': now - 60,
        }
        self.app.feed.save({'cards': cards, 'exposures': [], 'jobs': {job_key: old_job}, 'jobHistory': []})
        spawned = []
        result = continue_refill(
            self.app.feed, 'job-shared-pending', self.scope, self.req,
            launch=lambda jid: (spawned.append(jid), SimpleNamespace(pid=os.getpid()))[1],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result['status'], 'queued')
        self.assertEqual(len(spawned), 1)
        new_job = self.app.feed.state()['jobs'][job_key]
        self.assertEqual(new_job['channel'], 'web')
        self.assertIn('web', new_job['channels'])

    def test_english_prepare_uses_matching_language_scope_for_paper_ratio(self):
        en_req = self.app.request({
            'project': str(self.root), 'history': 'off', 'external': 'cached',
            'types': ['knowledge'], 'language': 'en',
        })
        en_scope = self.app.feed.scope(en_req)
        en_base = self.app.feed.base_scope(en_req)
        self.assertNotEqual(en_scope, en_base)

        en_papers = []
        for i in range(6):
            c = _card(
                i, en_scope, en_base,
                url=f'https://arxiv.org/abs/2611.0000{i}',
                title=f'Arxiv paper on inference batching {i}',
            )
            c['language'] = 'en'
            c['externalReferences'][0]['source'] = 'arxiv.org'
            en_papers.append(c)
        self.app.feed.save({'cards': en_papers})

        candidates = [
            {
                'id': f'cand-paper-{i}', 'url': f'https://arxiv.org/abs/2611.9999{i}',
                'title': f'New paper on KV cache quantization {i}',
                'text': f'Empirical study of KV cache quantization tradeoffs {i}. ' * 6,
                'source': 'arxiv.org', 'discoveryMethods': ['search'],
            }
            for i in range(3)
        ] + [
            {
                'id': f'cand-blog-{i}', 'url': f'https://eng{i}.example.dev/post-{i}',
                'title': f'Engineering postmortem on queue backpressure {i}',
                'text': f'Concrete production debugging guide for queue backpressure {i}. ' * 6,
                'source': f'eng{i}.example.dev', 'discoveryMethods': ['search'],
            }
            for i in range(4)
        ]
        corpus = SimpleNamespace(
            cached=lambda: {'items': candidates},
            load=lambda: {'items': candidates},
        )
        batch = self.app.feed.prepare(
            str(self.root), history='off', external='cached', limit=4,
            discovery=corpus, reserve_inputs=False, intent=en_req,
        )
        from tide.sources.source_identity import is_paper_item
        picked = batch['materials']
        self.assertTrue(picked)
        self.assertEqual(batch['cacheScope'], en_scope)
        self.assertEqual([m for m in picked if is_paper_item(m)], [])

    def test_refresh_only_worker_joined_by_web_completes_on_final_wave_without_cooldown(self):
        from tide.feed.refill_worker import run_job
        now = time.time()
        cards = [_card(i, self.scope, self.base_scope, web_shown_at=now - 30) for i in range(10)]
        self.app.settings.update({'generation': {'stockTarget': 10, 'maxWaves': 1}})
        job_key = self.app.feed.job_key(self.scope, self.req)
        job = {
            'id': 'job-refresh-final-wave',
            'status': 'queued',
            'scope': self.scope,
            'request': self.req,
            'channel': 'skill',
            'channels': ['skill'],
            'refreshOnly': True,
            'target': 10,
            'generated': 0,
            'createdAt': now - 5,
            'updatedAt': now - 5,
        }
        self.app.feed.save({
            'cards': cards,
            'jobs': {job_key: job},
            'stockUnderstanding': {self.scope: 'v1'},
        })

        def fake_prepare(store, j, scope, counts):
            st = store.state()
            live = st['jobs'][job_key]
            live['refreshOnly'] = False
            live['channels'] = ['skill', 'web']
            store.save(st)
            return [{'understanding': {'version': 'v1'}, 'materials': [], 'poolOwner': None}]

        def fake_wave(store, j, scope, parts=None):
            st = store.state()
            added = []
            for k in range(10):
                cid = f'final-web-{k}'
                c = _card(200 + k, self.scope, self.base_scope, title=f'Final wave card {k}')
                c['id'] = cid
                st['cards'].append(c)
                added.append(c)
            store.save(st)
            return [{'generated': 10, 'accepted': added, 'rejected': [], 'understandingVersion': 'v1'}]

        with patch('tide.core.providers.ModelClient.require_cli', return_value=None), \
             patch('tide.recommendation.generation.skill_generation.prepare_batches', side_effect=fake_prepare), \
             patch('tide.recommendation.generation.skill_generation.generate_shards', side_effect=fake_wave), \
             patch('tide.feed.refill_continuation.prepare_continue_in_state', return_value=(None, None)):
            run_job(self.app.feed, 'job-refresh-final-wave')

        final_job = self.app.feed.state()['jobs'][job_key]
        self.assertEqual(final_job['status'], 'completed')
        self.assertEqual(final_job['stopReason'], 'stock_filled')
        self.assertEqual(final_job['retryAt'], 0)


if __name__ == '__main__':
    unittest.main()
