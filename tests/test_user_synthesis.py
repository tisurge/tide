"""Tests for product-agnostic cross-session user synthesis and its consumers."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tide.core.settings import write_json
from tide.sessions import user_synthesis


def _obs(idx, sid, *, days_ago=1, kind='topic', intent='operation', subject='Release check', text='Run release check', project='/repo/tide'):
    stamp = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    return {
        'id': f'obs-{idx}',
        'sessionId': sid,
        'project': project,
        'updated': stamp,
        'kind': kind,
        'learningIntent': intent,
        'subject': subject,
        'text': text,
        'keywords': [subject],
        'current': True,
        'reported': False,
        'supportCount': 1,
    }


def _product(items, private_terms=()):
    return {
        'version': 'v-test',
        'items': items,
        'privateTerms': list(private_terms),
    }


class UserSynthesisTests(unittest.TestCase):
    def test_refresh_verifies_distinct_sessions_strips_private_terms_and_respects_cooldowns(self):
        now = datetime.now(timezone.utc).timestamp()
        items = [
            _obs(1, 's1', days_ago=10, subject='Tide audit and release', text='Audit repo and publish release'),
            _obs(2, 's2', days_ago=5, subject='Tide release sync', text='Build release wheel and sync Codex/Trae skills'),
            _obs(3, 's3', days_ago=1, subject='Agent judge rubric', kind='interest', intent='research', text='Compare LLM judge rubrics'),
            _obs(4, 's4', days_ago=2, subject='Trajectory evaluation', kind='topic', intent='research', text='Calibrate agent trajectory scoring'),
            _obs(5, 's4', days_ago=2, subject='One-off typo fix', text='Fixed a typo once in one session'),
        ]
        product = _product(items, private_terms=['InternalGateway'])
        calls = []

        def fake_model(prompt, schema, stage='user-synthesis'):
            calls.append(stage)
            payload = json.loads(prompt.split('\n')[-1])
            by_subj = {o['subj']: o['id'] for o in payload['observations']}
            return ({
                'workflows': [
                    {
                        'name': 'Tide audit and release pipeline',
                        'description': 'Audit repository, build release bundles and sync skills.',
                        'observationIds': [by_subj['Tide audit and release'], by_subj['Tide release sync'], 'fabricated-id'],
                        'cadence': 'event_driven',
                        'triggerHint': 'After code changes before release',
                        'toolsOrSkills': ['tide', 'codejudge'],
                        'publicTerms': ['release verification', 'InternalGateway sync', 'skill publishing'],
                        'projectScope': 'tide',
                    },
                    {
                        'name': 'Hallucinated single-session habit',
                        'description': 'Must be dropped because it only has one distinct session.',
                        'observationIds': [by_subj['One-off typo fix'], by_subj['Trajectory evaluation']],
                        'cadence': 'periodic',
                        'triggerHint': 'Daily',
                        'toolsOrSkills': [],
                        'publicTerms': ['typo check'],
                        'projectScope': 'tide',
                    },
                ],
                'themes': [
                    {
                        'name': 'Agent trajectory evaluation',
                        'summary': 'Comparing LLM judge rubrics and trajectory evaluation.',
                        'observationIds': [by_subj['Agent judge rubric'], by_subj['Trajectory evaluation']],
                        'activity': 'high',
                        'publicTerms': ['agent evaluation', 'llm judge rubric'],
                    },
                    {
                        'name': 'Single-session theme',
                        'summary': 'Should be dropped.',
                        'observationIds': [by_subj['One-off typo fix']],
                        'activity': 'low',
                        'publicTerms': ['typo'],
                    },
                ],
                'activeProjects': [
                    {
                        'project': 'Tide',
                        'summary': 'Iterative recommendation quality and release engineering.',
                        'currentStage': 'Active iteration',
                        'observationIds': [by_subj['Tide audit and release'], by_subj['Tide release sync']],
                    },
                ],
            }, 'mock-model')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = user_synthesis.refresh(root, 'scope-a', product, fake_model, installed_skills=['tide'], now=now)
            self.assertEqual(calls, ['user-synthesis'])
            self.assertEqual(result['version'], user_synthesis.VERSION)
            self.assertEqual(len(result['workflows']), 1)
            wf = result['workflows'][0]
            self.assertEqual(wf['name'], 'Tide audit and release pipeline')
            self.assertEqual(wf['distinctSessions'], 2)
            self.assertEqual(wf['distinctDays'], 2)
            self.assertEqual(wf['observationIds'], ['obs-1', 'obs-2'])
            # Private term must be stripped from publicTerms.
            self.assertEqual(wf['publicTerms'], ['release verification', 'skill publishing'])
            self.assertEqual(len(result['themes']), 1)
            self.assertEqual(result['themes'][0]['distinctSessions'], 2)
            self.assertEqual(len(result['activeProjects']), 1)

            # Same fingerprint -> immediate cache hit, zero model calls.
            cached_again = user_synthesis.refresh(root, 'scope-a', product, fake_model, now=now + 60)
            self.assertEqual(len(calls), 1)
            self.assertEqual(cached_again['fingerprint'], result['fingerprint'])

            # Small addition within 24h cooldown (< 6 new sessions) -> no refresh yet.
            small_add = _product([*items, _obs(6, 's5', days_ago=0, subject='Minor edit', text='Small edit')])
            user_synthesis.refresh(root, 'scope-a', small_add, fake_model, now=now + 7200)
            self.assertEqual(len(calls), 1)

            # >= 6 new sessions after >= 1h triggers early refresh.
            many_new = _product([
                *items,
                *(_obs(10 + i, f's-new-{i}', days_ago=0, subject=f'New task {i}', text=f'Task {i}') for i in range(6)),
            ])
            user_synthesis.refresh(root, 'scope-a', many_new, fake_model, now=now + 7200)
            self.assertEqual(len(calls), 2)

            # Failure preserves previous valid synthesis and sets failure cooldown.
            def failing_model(*_a, **_kw):
                raise RuntimeError('transient timeout')

            after_fail = user_synthesis.refresh(
                root, 'scope-a',
                _product([*many_new['items'], _obs(99, 's-after', days_ago=0, subject='Another', text='Another')]),
                failing_model, now=now + 30 * 3600,
            )
            self.assertEqual(after_fail['workflows'][0]['name'], 'Tide audit and release pipeline')
            # Still inside failure cooldown -> fake_model is NOT called.
            user_synthesis.refresh(root, 'scope-a', many_new, fake_model, now=now + 30 * 3600 + 300)
            self.assertEqual(len(calls), 2)

    def test_minimum_session_threshold_skips_synthesis(self):
        items = [_obs(1, 's1', days_ago=1), _obs(2, 's2', days_ago=2)]
        self.assertFalse(user_synthesis.is_due(_product(items)))

    def test_writer_view_filters_excluded_entries(self):
        synth = {
            'version': user_synthesis.VERSION,
            'workflows': [
                {'id': 'wf-1', 'name': 'Rust async profiling', 'description': 'Profile tokio tasks',
                 'cadence': 'on_demand', 'triggerHint': '', 'toolsOrSkills': [], 'publicTerms': ['rust profiling'],
                 'projectScope': 'srv', 'distinctSessions': 3, 'distinctDays': 2, 'lastSeen': '2026-11-29'},
                {'id': 'wf-2', 'name': 'Lark doc cleanup', 'description': 'Polish Lark wiki docs',
                 'cadence': 'on_demand', 'triggerHint': '', 'toolsOrSkills': ['lark-doc'], 'publicTerms': ['markdown polish'],
                 'projectScope': 'docs', 'distinctSessions': 4, 'distinctDays': 3, 'lastSeen': '2026-11-28'},
            ],
            'themes': [
                {'id': 'th-1', 'name': 'Poker probability', 'summary': 'Texas holdem odds',
                 'activity': 'medium', 'publicTerms': ['poker odds'], 'distinctSessions': 5, 'distinctDays': 4, 'lastSeen': '2026-11-27'},
                {'id': 'th-2', 'name': 'Agent evaluation', 'summary': 'LLM judge benchmarks',
                 'activity': 'high', 'publicTerms': ['agent evaluation'], 'distinctSessions': 8, 'distinctDays': 6, 'lastSeen': '2026-11-29'},
            ],
            'activeProjects': [
                {'id': 'proj-1', 'project': 'PokerBot', 'summary': 'Poker solver', 'currentStage': 'paused', 'distinctSessions': 2, 'lastSeen': '2026-11-20'},
                {'id': 'proj-2', 'project': 'Tide', 'summary': 'Recommendation feed', 'currentStage': 'active', 'distinctSessions': 6, 'lastSeen': '2026-11-29'},
            ],
        }
        view = user_synthesis.writer_view(
            synth,
            exclude_fn=lambda fields: any('poker' in str(f or '').lower() or 'rust' in str(f or '').lower() for f in fields),
        )
        self.assertEqual([w['name'] for w in view['workflows']], ['Lark doc cleanup'])
        self.assertEqual([t['name'] for t in view['themes']], ['Agent evaluation'])
        self.assertEqual([p['project'] for p in view['activeProjects']], ['Tide'])

    def test_consumers_reuse_synthesis_in_interest_mixer_skill_queries_inspector_and_cache_clear(self):
        from tide.app.application import Application
        from tide.sessions.user_understanding import interest_mixer
        from tide.sources.skill_discovery import workflow_skill_queries
        from tide.app.pipeline_inspector import PipelineInspector
        from tide.core.cache_control import clear, CONFIRM

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp))
            root = app.directory
            state_dir = app.feed.directory
            state_dir.mkdir(parents=True, exist_ok=True)
            write_json(root / 'user-understanding.json', {
                'scope-1': {
                    'privateTerms': ['SecretCorp'],
                    'items': [
                        {'id': 'obs-a', 'kind': 'topic', 'subject': 'LLM judge calibration', 'supportCount': 1, 'updated': '2026-11-28T00:00:00Z', 'current': True},
                        {'id': 'obs-b', 'kind': 'interest', 'subject': 'Trajectory eval tree', 'supportCount': 1, 'updated': '2026-11-29T00:00:00Z', 'current': True},
                        {'id': 'obs-c', 'kind': 'topic', 'subject': 'SQLite WAL tuning', 'supportCount': 1, 'updated': '2026-11-27T00:00:00Z', 'current': True},
                    ],
                },
            })
            synth_entry = {
                'version': user_synthesis.VERSION,
                'fingerprint': 'fp-1',
                'updatedAt': 2000000000,
                'workflows': [
                    {
                        'id': 'wf-1',
                        'name': '飞书文档批量润色与同步',
                        'description': 'Repeatedly polish and sync Lark wiki docs.',
                        'cadence': 'on_demand',
                        'triggerHint': 'When updating docs',
                        'toolsOrSkills': ['lark-doc'],
                        'publicTerms': ['release verification', 'SecretCorp internal'],
                        'projectScope': 'docs',
                        'observationIds': ['obs-a', 'obs-b'],
                        'distinctSessions': 4,
                        'distinctDays': 3,
                        'firstSeen': '2026-11-20',
                        'lastSeen': '2026-11-29',
                    },
                ],
                'themes': [
                    {
                        'id': 'th-1',
                        'name': 'Agent 轨迹评测与校准',
                        'summary': 'Merged theme across evaluation sessions.',
                        'activity': 'high',
                        'publicTerms': ['agent evaluation'],
                        'observationIds': ['obs-a', 'obs-b'],
                        'distinctSessions': 12,
                        'distinctDays': 7,
                        'firstSeen': '2026-11-01',
                        'lastSeen': '2026-11-29',
                    },
                ],
                'activeProjects': [],
            }
            write_json(root / user_synthesis.FILENAME, {'scope-1': synth_entry})

            # 1. Interest Mixer elevates synthesized theme and collapses covered fragments.
            mixer = interest_mixer(root, preferences={'prefer': [], 'less': [], 'exclude': []})
            texts = [row['text'] for row in mixer['items']]
            self.assertEqual(texts[0], 'Agent 轨迹评测与校准')
            self.assertEqual(mixer['items'][0]['supportCount'], 12)
            self.assertNotIn('LLM judge calibration', texts)
            self.assertNotIn('Trajectory eval tree', texts)
            self.assertIn('SQLite WAL tuning', texts)

            # 2. Skill discovery reuses synthesized workflows' publicTerms with privacy & installed dedup.
            queries = workflow_skill_queries(
                {'items': [], 'privateTerms': ['SecretCorp'], 'synthesis': synth_entry},
                installed=['tide'],
                limit=2,
            )
            self.assertEqual(queries, ['release verification'])

            # 3. Pipeline Inspector exposes user-synthesis.json under understanding stage.
            inspector = PipelineInspector(root, state_dir)
            overview = inspector.overview()
            synth_row = next((r for r in overview['datasets'] if r['id'].endswith('user-synthesis.json')), None)
            self.assertIsNotNone(synth_row)
            self.assertEqual(synth_row['stage'], 'understanding')
            self.assertEqual(synth_row['status'], 'ready')

            # 4. Cache clearing of sessions group removes user-synthesis.json cleanly.
            clear(app, confirmation=CONFIRM, groups=['sessions'])
            self.assertFalse((root / user_synthesis.FILENAME).exists())

    def test_skill_generation_injects_filtered_user_synthesis_and_omits_on_explicit_topic(self):
        from tide.app.application import Application
        from tide.recommendation.generation.skill_generation import _generate
        from tide.sources.material_quality import decision
        from test_material_quality import approved_sources

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp))
            app.settings.update({'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': ['Poker']}})
            store = app.feed
            req = app.request({'project': tmp, 'history': 'off', 'external': 'off', 'types': ['knowledge'], 'count': 1})
            scope = store.scope(req)
            mat = {
                'id': 'web-1', 'title': 'FlashAttention-4', 'source': 'Blog', 'url': 'https://example.org/fa4',
                'text': 'Measured 1.8x throughput gain in FP8 kernel scheduling on Hopper GPUs with deterministic reduction.',
                'discoveryMethods': ['search'],
            }
            mat['materialQuality'] = decision(approved_sources([mat])['reviews'][0], mat['text'])
            synth = {
                'version': user_synthesis.VERSION,
                'fingerprint': 'fp-gen',
                'workflows': [
                    {'id': 'wf-1', 'name': 'Release preflight checks', 'description': 'Run full tests before release',
                     'cadence': 'event_driven', 'triggerHint': 'Before release', 'toolsOrSkills': ['tide'],
                     'publicTerms': ['release check'], 'projectScope': 'tide', 'distinctSessions': 3, 'distinctDays': 3, 'lastSeen': '2026-11-29'},
                ],
                'themes': [
                    {'id': 'th-1', 'name': 'Poker odds', 'summary': 'Holdem hand odds', 'activity': 'medium',
                     'publicTerms': ['poker odds'], 'distinctSessions': 4, 'distinctDays': 4, 'lastSeen': '2026-11-28'},
                    {'id': 'th-2', 'name': 'GPU inference kernels', 'summary': 'FP8 scheduling and KV cache', 'activity': 'high',
                     'publicTerms': ['gpu inference'], 'distinctSessions': 9, 'distinctDays': 7, 'lastSeen': '2026-11-29'},
                ],
                'activeProjects': [],
            }
            batch_id = 'batch-' + 'a' * 24
            (store.directory / 'batches').mkdir(parents=True, exist_ok=True)
            batch = {
                'id': batch_id, 'limit': 1, 'mode': 'auto', 'sessions': [], 'materials': [mat],
                'poolOwner': batch_id, 'past': [], 'preferencePolicy': None, 'warnings': [],
                'understanding': {'items': [], 'synthesis': synth},
            }
            write_json(store.directory / 'batches' / f'{batch_id}.json', {
                **batch, 'cacheScope': scope, 'baseScope': store.base_scope(req),
            })
            seen_payloads = []
            def capture_model(prompt, schema, stage='skill-refill'):
                if stage == 'skill-refill':
                    seen_payloads.append(json.loads(prompt.split('\n')[-1]))
                    return ({'candidates': [], 'rejected': []}, 'mock')
                return ({}, 'mock')
            capture_model.calls = []

            # 1. Plain reading-only shard omits userSynthesis to avoid prompt bloat (upstream retrieval handles ranking).
            _generate(store, {'id': 'job-1', 'count': 1, 'request': req}, scope, model=capture_model, batch=batch)
            self.assertEqual(len(seen_payloads), 1)
            self.assertNotIn('userSynthesis', seen_payloads[0])

            # 2. artifactFocus shard injects exclusion-filtered userSynthesis (Poker filtered out).
            art_batch_id = 'batch-' + 'c' * 24
            art_batch = {**batch, 'id': art_batch_id, 'poolOwner': art_batch_id, 'artifactFocus': True}
            write_json(store.directory / 'batches' / f'{art_batch_id}.json', {
                **art_batch, 'cacheScope': scope, 'baseScope': store.base_scope(req),
            })
            _generate(store, {'id': 'job-2', 'count': 1, 'request': req}, scope, model=capture_model, batch=art_batch)
            self.assertEqual(len(seen_payloads), 2)
            us = seen_payloads[1].get('userSynthesis', {})
            self.assertEqual([w['name'] for w in us.get('workflows', [])], ['Release preflight checks'])
            self.assertEqual([t['name'] for t in us.get('themes', [])], ['GPU inference kernels'])

            # 3. Skill recommendation shard also injects filtered userSynthesis.
            skill_mat = {**mat, 'id': 'web-skill', 'isSkillRecommendation': True, 'skillMeta': {'name': 'eval-kit'}}
            skill_batch_id = 'batch-' + 'd' * 24
            skill_batch = {**batch, 'id': skill_batch_id, 'poolOwner': skill_batch_id, 'materials': [skill_mat]}
            write_json(store.directory / 'batches' / f'{skill_batch_id}.json', {
                **skill_batch, 'cacheScope': scope, 'baseScope': store.base_scope(req),
            })
            _generate(store, {'id': 'job-3', 'count': 1, 'request': req}, scope, model=capture_model, batch=skill_batch)
            self.assertEqual(len(seen_payloads), 3)
            self.assertIn('userSynthesis', seen_payloads[2])

            # 4. Explicit --topic request omits unrelated historical userSynthesis even with artifactFocus.
            topic_req = app.request({'project': tmp, 'history': 'off', 'external': 'off', 'types': ['knowledge'], 'count': 1, 'topics': ['WebAssembly']})
            topic_scope = store.scope(topic_req)
            topic_batch_id = 'batch-' + 'b' * 24
            topic_batch = {**art_batch, 'id': topic_batch_id, 'poolOwner': topic_batch_id}
            write_json(store.directory / 'batches' / f'{topic_batch_id}.json', {
                **topic_batch, 'cacheScope': topic_scope, 'baseScope': store.base_scope(topic_req),
            })
            _generate(store, {'id': 'job-4', 'count': 1, 'request': topic_req}, topic_scope, model=capture_model, batch=topic_batch)
            self.assertEqual(len(seen_payloads), 4)
            self.assertNotIn('userSynthesis', seen_payloads[3])

    def test_synthesis_leads_web_search_queries_and_material_pool_selection(self):
        from tide.sessions.user_understanding import profiles as interest_profiles, synthesized_interests
        from tide.sources.social_discovery import QueryGuard, connection_queries
        from tide.recommendation.generation.material_pool import MaterialPool

        raw_items = [
            {
                'id': 'obs-oneoff', 'kind': 'interest', 'subject': 'Ceramic pottery chemistry',
                'text': 'One-off chat on pottery', 'keywords': ['ceramic pottery'], 'searchQueries': ['ceramic pottery'],
                'searchEligible': True, 'learningIntent': 'curiosity', 'supportCount': 1,
                'updated': '2026-11-30T01:00:00Z', 'sessionId': 's-oneoff', 'project': 'p1',
            },
            {
                'id': 'obs-covered-1', 'kind': 'interest', 'subject': 'Eval rubric detail',
                'text': 'Eval detail', 'keywords': ['eval rubric'], 'searchQueries': ['eval rubric'],
                'searchEligible': True, 'learningIntent': 'research', 'supportCount': 1,
                'updated': '2026-11-30T01:00:00Z', 'sessionId': 's1', 'project': 'p1',
            },
        ]
        synth = {
            'version': user_synthesis.VERSION,
            'themes': [
                {
                    'id': 'th-eval', 'name': 'Agent 评测与模型路由', 'summary': 'Repeated agent eval work',
                    'activity': 'high', 'publicTerms': ['Agent evaluation', 'Model routing', 'LLM benchmarking'],
                    'observationIds': ['obs-covered-1'], 'distinctSessions': 18, 'distinctDays': 10, 'lastSeen': '2026-11-30',
                },
            ],
            'workflows': [],
            'activeProjects': [],
        }
        guard = QueryGuard()
        prod = {'items': raw_items, 'privateTerms': [], 'synthesis': synth}
        queries = connection_queries(interest_profiles(prod), limit=3, guard=guard)
        self.assertEqual(queries[0], 'Agent evaluation')
        self.assertIn('ceramic pottery', queries)

        # Transient user intent still precedes synthesized themes.
        transient_prod = {
            **prod,
            'items': [
                {
                    'id': 'tr-1', 'kind': 'interest', 'subject': 'Rust runtime',
                    'text': 'Explicit request', 'keywords': ['rust runtime'], 'searchQueries': ['rust runtime'],
                    'searchEligible': True, 'learningIntent': 'research', 'supportCount': 1,
                    'updated': '2026-11-30T02:00:00Z', 'transient': True,
                },
                *raw_items,
            ],
        }
        self.assertEqual(connection_queries(interest_profiles(transient_prod), limit=2, guard=guard)[0], 'rust runtime')

        # MaterialPool prioritizes high-session synthesized theme articles without 1/N publicTerms dilution.
        with tempfile.TemporaryDirectory() as tmp:
            pool = MaterialPool(Path(tmp))
            mats = [
                {'id': 'm-glaze', 'title': 'Ceramic pottery kiln firing guide', 'text': 'Ceramic pottery formulas for studio kilns. ' * 8,
                 'url': 'https://example.org/pottery', 'source': 'PotteryBlog', 'discoveryMethods': ['search']},
                {'id': 'm-routing', 'title': 'Model routing across frontier LLMs', 'text': 'Model routing reduces inference latency and cost. ' * 8,
                 'url': 'https://example.org/routing', 'source': 'InfraBlog', 'discoveryMethods': ['search']},
            ]
            context = [*synthesized_interests({'synthesis': synth}), *raw_items]
            picked = pool.take(mats, [], context, 'owner-1', 2, reserve=False)
            self.assertEqual([m['id'] for m in picked], ['m-routing', 'm-glaze'])

    def test_prose_private_terms_preserve_secrets_without_poisoning_public_vocabulary(self):
        from tide.sources.social_discovery import QueryGuard

        prose_terms = [
            'Agent session 是内部工作术语。',
            "User's default npm registry is the private mirror npm.internal.example, which returns 403 for the Claude Code package.",
            'Nebula、Kestrel、CorpIO、monorepo-alpha 为内部系统。',
            '内部 coding agent 代码仓，本次涉及 built_in_cw 与 compaction_test2 分支。',
        ]
        guard = QueryGuard(names=prose_terms)
        # Real internal identifiers inside prose stay blocked.
        for secret in ('npm.internal.example', 'Nebula gateway', 'Kestrel metrics', 'CorpIO stream', 'monorepo-alpha repo', 'built_in_cw', 'compaction_test2'):
            with self.subTest(secret=secret):
                self.assertEqual(guard.search_phrase(secret), '')
        # Standard public tech phrases are NOT poisoned by prose explanations.
        for phrase in ('Agent evaluation', 'LLM benchmarking', 'Software debugging', 'Regression testing', 'Architecture design', 'Model routing'):
            with self.subTest(phrase=phrase):
                self.assertEqual(guard.search_phrase(phrase), phrase)
        # Short explicit local names still override dictionary words unconditionally.
        strict = QueryGuard(names=['intelligent', 'router'])
        self.assertEqual(strict.search_phrase('Intelligent UI generation'), '')
        self.assertEqual(strict.search_phrase('Model router design'), '')

    def test_discover_skills_sh_round_robins_across_workflow_queries(self):
        from tide.sources.skill_discovery import discover_skills_sh
        from tide.sources.social_discovery import QueryGuard

        synth = {
            'version': user_synthesis.VERSION,
            'workflows': [
                {'id': 'wf-1', 'name': 'Agent eval', 'description': 'Eval', 'cadence': 'on_demand',
                 'publicTerms': ['Model routing'], 'distinctSessions': 12, 'distinctDays': 6, 'lastSeen': '2026-11-30'},
                {'id': 'wf-2', 'name': 'Cost analysis', 'description': 'Cost', 'cadence': 'on_demand',
                 'publicTerms': ['Inference cost'], 'distinctSessions': 5, 'distinctDays': 4, 'lastSeen': '2026-11-29'},
            ],
            'themes': [],
            'activeProjects': [],
        }
        long_excerpt_routing = '<h1>model-routing</h1><p>' + 'Route prompts across fast and strong models with automatic fallback rules and latency budgets. ' * 4 + '</p>'
        long_excerpt_noise = '<h1>lead-scoring</h1><p>' + 'Score sales CRM leads and assign outbound account executives in HubSpot pipelines. ' * 4 + '</p>'
        long_excerpt_cost = '<h1>inference-cost-calc</h1><p>' + 'Estimate LLM inference cost per token across GPU clusters and batch sizes. ' * 4 + '</p>'

        def fake_fetch(url, limit=512 * 1024):
            if 'Model+routing' in url:
                rows = [
                    {'id': 'acme/skills/model-routing', 'source': 'acme/skills', 'skillId': 'model-routing', 'name': 'model-routing', 'installs': 600},
                    {'id': 'sales/revops/lead-scoring', 'source': 'sales/revops', 'skillId': 'lead-scoring', 'name': 'lead-scoring', 'installs': 25000},
                ]
                return url, 'application/json', json.dumps({'skills': rows}).encode('utf-8')
            if 'Inference+cost' in url:
                rows = [
                    {'id': 'finops/skills/inference-cost-calc', 'source': 'finops/skills', 'skillId': 'inference-cost-calc', 'name': 'inference-cost-calc', 'installs': 1500},
                ]
                return url, 'application/json', json.dumps({'skills': rows}).encode('utf-8')
            if 'model-routing' in url:
                return url, 'text/html', f'<html><main>{long_excerpt_routing}</main></html>'.encode('utf-8')
            if 'lead-scoring' in url:
                return url, 'text/html', f'<html><main>{long_excerpt_noise}</main></html>'.encode('utf-8')
            if 'inference-cost-calc' in url:
                return url, 'text/html', f'<html><main>{long_excerpt_cost}</main></html>'.encode('utf-8')
            raise OSError('404')

        with tempfile.TemporaryDirectory() as tmp:
            res = discover_skills_sh(
                tmp,
                {'items': [], 'privateTerms': [], 'synthesis': synth},
                guard=QueryGuard(),
                limit=2,
                fetcher=fake_fetch,
            )
        ids = [it['skillMeta']['id'] for it in res['items']]
        self.assertEqual(ids, ['acme/skills/model-routing', 'finops/skills/inference-cost-calc'])

    def test_skill_discovery_blocks_meta_installers_and_unmentioned_vendor_skills(self):
        from tide.sources.skill_discovery import (
            is_meta_installer_skill,
            is_unmentioned_platform_skill,
            profile_platform_tokens,
        )

        self.assertTrue(is_meta_installer_skill('setup-personal-skills', 'setup-personal-skills', 'author/skills/setup-personal-skills'))
        self.assertFalse(is_meta_installer_skill('diagnosing-bugs', 'diagnosing-bugs', 'author/skills/diagnosing-bugs'))

        prod_general = {
            'items': [{'kind': 'interest', 'subject': 'Agent evaluation', 'text': 'Benchmarking LLM agents', 'keywords': ['agent eval'], 'current': True}],
            'synthesis': {},
        }
        tokens_general = profile_platform_tokens(prod_general)
        for sp, src, slug in [
            ('microsoft/azure-skills/azure-diagnostics', 'microsoft/azure-skills', 'azure-diagnostics'),
            ('vendor/opc-skills/seo-geo', 'vendor/opc-skills', 'seo-geo'),
            ('vendor/superpowers/ai-image-generation', 'vendor/superpowers', 'ai-image-generation'),
            ('nvidia/skills/jetson-inference-mem-tune', 'nvidia/skills', 'jetson-inference-mem-tune'),
            ('sec/agents/anti-reversing-techniques', 'sec/agents', 'anti-reversing-techniques'),
        ]:
            self.assertTrue(is_unmentioned_platform_skill(sp, src, slug, slug, tokens_general), sp)
        for sp, src, slug in [
            ('author/skills/diagnosing-bugs', 'author/skills', 'diagnosing-bugs'),
            ('author/ecc/agent-self-evaluation', 'author/ecc', 'agent-self-evaluation'),
            ('author/agents/llm-evaluation', 'author/agents', 'llm-evaluation'),
        ]:
            self.assertFalse(is_unmentioned_platform_skill(sp, src, slug, slug, tokens_general), sp)

        # When the user's own profile mentions Azure, Azure skills are allowed.
        prod_azure = {
            'items': [{'kind': 'topic', 'subject': 'Azure Kubernetes debugging', 'text': 'Diagnose Azure AKS pods', 'keywords': ['azure'], 'current': True}],
            'synthesis': {},
        }
        tokens_azure = profile_platform_tokens(prod_azure)
        self.assertFalse(is_unmentioned_platform_skill(
            'microsoft/azure-skills/azure-diagnostics', 'microsoft/azure-skills', 'azure-diagnostics', 'azure-diagnostics', tokens_azure
        ))

    def test_clean_public_terms_demotes_broad_umbrella_labels(self):
        cleaned = user_synthesis._clean_public_terms(
            ['AI research', 'LLM model routing', 'Software engineering', 'Inference cost'],
            private_terms=[],
            limit=3,
        )
        self.assertEqual(cleaned[:2], ['LLM model routing', 'Inference cost'])
        self.assertEqual(cleaned[2], 'AI research')

    def test_unsupported_language_filter_and_stock_aware_paper_cap(self):
        from tide.sources.source_identity import is_unsupported_language_material, is_paper_item
        from tide.recommendation.generation.material_pool import MaterialPool

        self.assertTrue(is_unsupported_language_material({
            'title': 'Piattaforma NVIDIA HGX | NVIDIA',
            'url': 'https://www.nvidia.com/it-it/data-center/hgx/',
            'text': 'NVIDIA HGX integra otto GPU con interconnessioni NVLink ad alta velocità.',
        }))
        self.assertTrue(is_unsupported_language_material({
            'title': 'Plateforme NVIDIA HGX | NVIDIA',
            'url': 'https://www.nvidia.com/fr-fr/data-center/hgx/',
            'text': 'Une plateforme pour les charges de travail IA avec des performances élevées.',
        }))
        self.assertFalse(is_unsupported_language_material({
            'title': 'Naïve Bayes and Müller’s method in Python',
            'url': 'https://example.org/en/naive-bayes',
            'text': 'This engineering post benchmarks how Python implementations compare on latency and accuracy.',
        }))
        self.assertFalse(is_unsupported_language_material({
            'title': 'LLM 模型推理成本实测分析',
            'url': 'https://example.org/zh/inference-cost',
            'text': '本文对比了不同量化精度与批大小下的推理延迟与每百万 token 成本变化。',
        }))

        # Paper-heavy fresh ready stock tightens MaterialPool paper_cap when non-papers are available.
        now = 2_000_000_000.0
        paper_heavy_past = [
            {
                'id': f'p-{i}', 'deliveredAt': None, 'validUntil': now + 7200,
                'externalReferences': [{'url': f'https://arxiv.org/abs/2611.{i:05d}', 'source': 'arXiv'}],
            }
            for i in range(6)
        ] + [
            {
                'id': f'b-{i}', 'deliveredAt': None, 'validUntil': now + 7200,
                'externalReferences': [{'url': f'https://blog{i}.example.org/post', 'source': f'Blog{i}'}],
            }
            for i in range(4)
        ]
        pool_items = [
            {
                'id': f'arx-{i}', 'title': f'Agent routing paper {i}',
                'text': 'Agent evaluation and model routing benchmark results across multiple tool tasks. ' * 4,
                'url': f'https://arxiv.org/abs/2612.{i:05d}', 'source': 'arXiv', 'discoveryMethods': ['search'],
            }
            for i in range(4)
        ] + [
            {
                'id': f'eng-{i}', 'title': f'Production agent evaluation postmortem {i}',
                'text': 'Production lessons from agent evaluation and model routing reliability tests. ' * 4,
                'url': f'https://eng{i}.example.org/post', 'source': f'Eng{i}', 'discoveryMethods': ['search'],
            }
            for i in range(6)
        ]
        context = [{'kind': 'interest', 'searchEligible': True, 'subject': 'Agent evaluation', 'keywords': ['agent evaluation'], 'updated': '2026-11-30T00:00:00Z'}]
        with tempfile.TemporaryDirectory() as tmp:
            picked = MaterialPool(Path(tmp)).take(pool_items, paper_heavy_past, context, 'own-1', 6, now=now, reserve=False)
        self.assertEqual(len(picked), 6)
        self.assertLessEqual(sum(1 for m in picked if is_paper_item(m)), 1)

    def test_evidence_support_splits_and_recovers_on_transient_transport_failure(self):
        from tide.recommendation.quality.evidence_quality import checked

        materials = [
            {'id': 'w1', 'title': 'Doc 1', 'text': 'Measured 4x lower cold-start latency using host DRAM weight snapshots.'},
            {'id': 'w2', 'title': 'Doc 2', 'text': 'Routing 70% of prompts to smaller models cut token cost by 52%.'},
        ]
        candidates = [
            {'title': 'Cold start', 'hook': 'Host DRAM weight snapshots cut cold-start latency 4x.',
             'externalReferences': [{'web_id': 'w1', 'quote': 'Measured 4x lower cold-start latency'}]},
            {'title': 'Model routing', 'hook': 'Routing 70% of prompts to smaller models cut token cost 52%.',
             'externalReferences': [{'web_id': 'w2', 'quote': 'cut token cost by 52%'}]},
        ]
        calls = []
        def flaky_model(prompt, schema, stage='evidence-support'):
            payload = json.loads(prompt.split('\n')[-1])
            idxs = [c['index'] for c in payload['candidates']]
            calls.append(idxs)
            if len(idxs) > 1:
                raise TimeoutError('transient batch timeout')
            return ({'items': [{'index': idxs[0], 'supported': True, 'reason': 'Verified against excerpt.'}]}, 'mock')

        supported, rejections, assessments = checked(
            candidates, flaky_model, materials, allow_partial=True, max_retries=1,
        )
        self.assertEqual(calls, [[0, 1], [0], [1]])
        self.assertEqual(len(supported), 2)
        self.assertEqual(rejections, {})
        self.assertEqual(set(assessments.keys()), {0, 1})

    def test_evidence_preparation_refreshes_synthesis_in_background_executor_only(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from tide.app.application import Application

        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp))
            store = app.feed
            existing_items = [
                _obs(1, 's1', days_ago=4, subject='Release checks', text='Audit and release'),
                _obs(2, 's2', days_ago=2, subject='Release sync', text='Sync Codex and Trae'),
                _obs(3, 's3', days_ago=1, subject='Eval rubric', text='Review rubric'),
            ]
            synth_calls = []
            def fake_refresh(directory, scope, product, model, **kw):
                synth_calls.append((scope, len(product.get('items', []))))
                return {}

            context = {'sessions': [{'messages': [{'role': 'user', 'text': 'Check release sync.'}]}]}
            corpus = SimpleNamespace(cached=lambda: {'items': []}, load=lambda: {'items': []})
            with ThreadPoolExecutor(max_workers=1) as executor, \
                 patch('tide.sessions.user_understanding.build', return_value=_product(existing_items)), \
                 patch('tide.sessions.session_context.SessionContext.analyze', return_value={'calls': 0, 'errors': []}), \
                 patch('tide.sessions.user_synthesis.refresh', side_effect=fake_refresh):
                store.prepare(
                    tmp, history='project', external='off', context=context,
                    discovery=corpus, analysis_model=lambda *a, **kw: ({}, 'mock'),
                    reserve_inputs=True, understanding_executor=executor,
                )
                future = getattr(store, '_understanding_future', None)
                self.assertIsNotNone(future)
                future.result(timeout=5)
            self.assertEqual(len(synth_calls), 1)
            self.assertEqual(synth_calls[0][1], 3)

    def test_card_affinity_scorer_and_delivery_ranking_promote_synthesized_themes(self):
        import time
        from tide.app.application import Application
        from tide.core.settings import write_json
        from tide.sessions.user_synthesis import FILENAME, card_affinity_scorer

        synth = {
            'version': 1,
            'themes': [
                {
                    'id': 'th-llm',
                    'name': '大模型推理成本、路由与评测',
                    'summary': '关注推理成本、模型路由与评测基准',
                    'activity': 'high',
                    'publicTerms': ['LLM inference cost', 'LLM model routing', 'LLM benchmark evaluation'],
                    'observationIds': ['obs-llm-1'],
                    'distinctSessions': 8,
                    'lastSeen': '2026-11-30',
                },
            ],
            'workflows': [
                {
                    'id': 'wf-rel',
                    'name': '跨端发布与质量回归',
                    'description': '每次发布前验证测试与多端同步',
                    'cadence': 'event_driven',
                    'triggerHint': '发布前',
                    'toolsOrSkills': [],
                    'publicTerms': ['software release validation'],
                    'projectScope': 'tide',
                    'observationIds': ['obs-rel-1'],
                    'distinctSessions': 3,
                    'lastSeen': '2026-11-30',
                },
            ],
            'activeProjects': [],
        }
        scorer = card_affinity_scorer(synth)
        self.assertGreaterEqual(scorer({'interestIds': ['obs-llm-1']}), 0.22)
        self.assertGreaterEqual(
            scorer({
                'title': '大模型推理烧钱的真凶是 KV 缓存',
                'editorialReview': {'topic': 'LLM inference cost by KV cache', 'entity': 'KV Cache', 'concept': 'memory'},
                'interestIds': [],
            }),
            0.18,
        )
        self.assertEqual(
            scorer({
                'title': 'Z世代白酒消费趋势',
                'editorialReview': {'topic': 'Baijiu consumption', 'entity': 'Moutai', 'concept': 'demographics'},
                'interestIds': ['obs-oneoff'],
            }),
            0.0,
        )

        with tempfile.TemporaryDirectory() as tmp:
            from tide.recommendation.quality.editorial import VERSION as EDITORIAL_VERSION
            root = Path(tmp)
            app = Application(root)
            req = app.request({'project': str(root), 'history': 'all', 'external': 'cached', 'language': 'zh-CN'})
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()
            write_json(root / 'user-understanding.json', {
                scope: {
                    'version': 'v1', 'updatedAt': now, 'privateTerms': [],
                    'items': [
                        {'id': 'obs-oneoff', 'kind': 'interest', 'subject': 'Moutai', 'text': 'One-off chat',
                         'keywords': ['Moutai'], 'supportCount': 1, 'updated': '2026-11-29T00:00:00Z', 'current': True},
                    ],
                },
            })
            write_json(root / FILENAME, {scope: synth})
            state = app.feed.state()
            state['exposures'] = [{
                'id': 'exp-oneoff', 'title': '茅台年轻化战略复盘', 'interestIds': ['obs-oneoff'],
                'editorialReview': {'entity': 'Moutai', 'topic': 'Baijiu'},
                'externalReferences': [{'url': 'https://old.example.org/moutai'}],
            }]
            state['cards'] = [
                {
                    'id': 'card-oneoff', 'title': '白酒消费占比变化', 'hook': '单次闲聊相关文章。' * 4,
                    'presentation': '**One-off**', 'createdAt': now - 3600, 'validUntil': now + 7200,
                    'recommendationGeneration': 1,
                    'cacheScope': scope, 'baseScope': base_scope, 'language': 'zh-CN', 'category': 'consumer',
                    'direction': '连接新发现', 'acquisition': ['search'], 'references': [],
                    'interestIds': ['obs-oneoff'], 'sourcePolicyVersion': 2,
                    'editorialReview': {'version': EDITORIAL_VERSION, 'priority': 'useful', 'topic': 'Baijiu demand', 'entity': 'Moutai'},
                    'externalReferences': [{'url': 'https://one.example.org/a'}],
                },
                {
                    'id': 'card-core', 'title': '大模型推理成本与 KV 缓存瓶颈实测', 'hook': '深度分析推理延迟与显存占用。' * 4,
                    'presentation': '**Core**', 'createdAt': now - 1800, 'validUntil': now + 7200,
                    'recommendationGeneration': 1,
                    'cacheScope': scope, 'baseScope': base_scope, 'language': 'zh-CN', 'category': 'ai',
                    'direction': '连接新发现', 'acquisition': ['search'], 'references': [],
                    'interestIds': [], 'sourcePolicyVersion': 2,
                    'editorialReview': {'version': EDITORIAL_VERSION, 'priority': 'standout', 'topic': 'LLM inference cost', 'entity': 'KV Cache'},
                    'externalReferences': [{'url': 'https://two.example.org/b'}],
                },
            ]
            app.feed.save(state)
            ranked = app.feed._inventory(app.feed.state(), scope, now, req)
            self.assertEqual([c['id'] for c in ranked[:2]], ['card-core', 'card-oneoff'])

    def test_cooled_single_session_ids_demotes_and_skips_unengaged_one_offs(self):
        import time
        from tide.sessions.user_understanding import cooled_single_session_ids, diverse_interests

        prod = {
            'privateTerms': [],
            'items': [
                {'id': 'o-skip', 'kind': 'interest', 'subject': 'One-off A', 'text': 'One-off A',
                 'keywords': ['one off a'], 'searchEligible': True, 'learningIntent': 'curiosity',
                 'supportCount': 1, 'updated': '2026-11-30T00:00:00Z', 'sessionId': 's1', 'project': '/p1'},
                {'id': 'o-demote', 'kind': 'interest', 'subject': 'One-off B', 'text': 'One-off B',
                 'keywords': ['one off b'], 'searchEligible': True, 'learningIntent': 'curiosity',
                 'supportCount': 1, 'updated': '2026-11-30T00:00:00Z', 'sessionId': 's2', 'project': '/p2'},
                {'id': 'o-engaged', 'kind': 'interest', 'subject': 'One-off Engaged', 'text': 'One-off Engaged',
                 'keywords': ['engaged topic'], 'searchEligible': True, 'learningIntent': 'curiosity',
                 'supportCount': 1, 'updated': '2026-11-29T00:00:00Z', 'sessionId': 's3', 'project': '/p3'},
                {'id': 'o-fresh', 'kind': 'interest', 'subject': 'Fresh Interest', 'text': 'Fresh Interest',
                 'keywords': ['fresh topic'], 'searchEligible': True, 'learningIntent': 'curiosity',
                 'supportCount': 1, 'updated': '2026-11-28T00:00:00Z', 'sessionId': 's4', 'project': '/p4'},
                {'id': 'o-multi', 'kind': 'interest', 'subject': 'Recurring Interest', 'text': 'Recurring Interest',
                 'keywords': ['recurring topic'], 'searchEligible': True, 'learningIntent': 'research',
                 'supportCount': 2, 'updated': '2026-11-27T00:00:00Z', 'sessionId': 's5', 'project': '/p5'},
            ],
        }
        cards = [
            *[{'id': f'skip-{i}', 'interestIds': ['o-skip']} for i in range(3)],
            *[{'id': f'dem-{i}', 'interestIds': ['o-demote']} for i in range(2)],
            *[{'id': f'eng-{i}', 'interestIds': ['o-engaged']} for i in range(3)],
            *[{'id': f'mul-{i}', 'interestIds': ['o-multi']} for i in range(4)],
        ]
        state = {'behavior': {'eng-0': {'selection': {'value': 'selected', 'at': time.time()}}}}
        demote, skip = cooled_single_session_ids(prod, cards, state)
        self.assertEqual(skip, {'o-skip'})
        self.assertEqual(demote, {'o-demote'})
        ordered = [o['id'] for o in diverse_interests(prod, cooled_ids=demote, skip_ids=skip)]
        self.assertNotIn('o-skip', ordered)
        self.assertEqual(ordered[-1], 'o-demote')
        self.assertIn('o-engaged', ordered[:3])
        self.assertIn('o-multi', ordered)

    def test_public_words_accepts_refined_synthesis_terms_and_plan_b_workflows(self):
        from tide.sources.social_discovery import QueryGuard
        from tide.sessions.user_synthesis import actionable_workflows, writer_view

        guard = QueryGuard(names=[])
        for phrase in (
            'recommendation system quality',
            'cross-platform software reliability',
            'cold-start performance',
            'weekly work summary',
            'poker hand probabilities',
            'LLM decision making',
        ):
            self.assertTrue(guard.search_phrase(phrase), f'Expected QueryGuard to allow {phrase!r}')

        synth = {
            'version': 1,
            'workflows': [
                {'id': 'wf-p', 'name': 'Weekly status digest', 'description': 'Collect weekly progress',
                 'cadence': 'periodic', 'triggerHint': 'Every Friday', 'toolsOrSkills': [],
                 'publicTerms': ['weekly work summary'], 'projectScope': 'all', 'distinctSessions': 2, 'lastSeen': '2026-11-30'},
                {'id': 'wf-e', 'name': 'Pre-release check', 'description': 'Run checks before release',
                 'cadence': 'event_driven', 'triggerHint': 'Before release', 'toolsOrSkills': [],
                 'publicTerms': ['software release validation'], 'projectScope': 'tide', 'distinctSessions': 3, 'lastSeen': '2026-11-30'},
                {'id': 'wf-installed', 'name': 'Playwright check', 'description': 'Browser check',
                 'cadence': 'on_demand', 'triggerHint': 'UI check', 'toolsOrSkills': ['playwright-cli'],
                 'publicTerms': ['browser automation'], 'projectScope': 'web', 'distinctSessions': 2, 'lastSeen': '2026-11-29'},
                {'id': 'wf-sprint', 'name': 'One-off migration', 'description': 'Short sprint',
                 'cadence': 'project_phase', 'triggerHint': 'During sprint', 'toolsOrSkills': [],
                 'publicTerms': ['schema migration'], 'projectScope': 'db', 'distinctSessions': 2, 'lastSeen': '2026-11-28'},
            ],
            'themes': [],
            'activeProjects': [],
        }
        actionable = actionable_workflows(synth, installed_skills=['tide', 'playwright-cli'])
        self.assertEqual([w['id'] for w in actionable], ['wf-p', 'wf-e'])
        self.assertEqual(actionable[0]['automationHint'], 'scheduled_task_or_digest')
        self.assertEqual(actionable[1]['automationHint'], 'hook_or_verification_script')
        wv = writer_view(synth, installed_skills=['tide', 'playwright-cli'])
        self.assertEqual([w['id'] for w in wv.get('actionableWorkflows', [])], ['wf-p', 'wf-e'])

    def test_cold_ramp_refreshes_after_5min_when_prior_synthesis_had_under_20_sessions(self):
        from datetime import datetime, timezone
        now = 2_000_000_000.0
        recent_iso = datetime.fromtimestamp(now - 60, timezone.utc).isoformat()
        def _obs(n):
            return {
                'items': [
                    {'id': f'obs-{i}', 'kind': 'topic', 'subject': f'Topic {i}',
                     'sessionId': f's-{i}', 'evidence': [{'sessionId': f's-{i}'}], 'updated': recent_iso}
                    for i in range(n)
                ]
            }
        small_prev = {
            'version': user_synthesis.VERSION,
            'fingerprint': 'old-fp',
            'updatedAt': now - 360,
            'sessionCount': 5,
            'sessionIds': [f's-{i}' for i in range(5)],
        }
        # Only 4 new sessions (< 6): not due yet.
        self.assertFalse(user_synthesis.is_due(_obs(9), small_prev, now=now))
        # 7 new sessions (>= max(6, 5)) after 6 minutes (>= 300s): due during cold ramp!
        self.assertTrue(user_synthesis.is_due(_obs(12), small_prev, now=now))
        # Too soon (< 300s): still gated.
        self.assertFalse(user_synthesis.is_due(_obs(12), {**small_prev, 'updatedAt': now - 120}, now=now))
        # Steady-state (>= 20 prior sessions): respects full 1-hour interval.
        steady_prev = {
            'version': user_synthesis.VERSION,
            'fingerprint': 'old-fp',
            'updatedAt': now - 600,
            'sessionCount': 22,
            'sessionIds': [f's-{i}' for i in range(22)],
        }
        self.assertFalse(user_synthesis.is_due(_obs(35), steady_prev, now=now))
        self.assertTrue(user_synthesis.is_due(_obs(30), {**steady_prev, 'updatedAt': now - 3700}, now=now))

    def test_first_synthesis_failure_enforces_one_hour_cooldown_while_cached_stays_empty(self):
        from datetime import datetime, timezone
        now = 2_000_000_000.0
        recent_iso = datetime.fromtimestamp(now - 60, timezone.utc).isoformat()
        product = {
            'privateTerms': [],
            'items': [
                {'id': f'obs-{i}', 'kind': 'topic', 'subject': f'Distributed tracing {i}',
                 'text': f'Tracing overhead analysis {i}', 'project': '/tmp/proj',
                 'sessionId': f's-{i}', 'updated': recent_iso}
                for i in range(user_synthesis.MIN_SESSIONS + 1)
            ],
        }
        calls = []
        def flaky_model(prompt, schema, stage=None):
            calls.append(len(calls) + 1)
            if len(calls) == 1:
                raise RuntimeError('transient transport timeout')
            return ({
                'workflows': [],
                'themes': [{
                    'name': 'Distributed Tracing',
                    'summary': 'Analyzing tracing overhead.',
                    'status': 'active',
                    'evidenceIds': ['o0', 'o1', 'o2'],
                    'publicTerms': ['distributed tracing'],
                }],
                'activeProjects': [],
            }, 'test-model')

        with tempfile.TemporaryDirectory() as tmp:
            # Round 1: initial attempt fails and persists failedAt without version.
            first = user_synthesis.refresh(tmp, 'scope-cool', product, flaky_model, now=now)
            self.assertEqual(first, {})
            self.assertEqual(len(calls), 1)
            self.assertEqual(user_synthesis.cached(tmp, 'scope-cool'), {})

            # Round 2: 1 second later must honor the 1-hour failure cooldown (still 1 call!).
            second = user_synthesis.refresh(tmp, 'scope-cool', product, flaky_model, now=now + 1)
            self.assertEqual(second, {})
            self.assertEqual(len(calls), 1)

            # Round 3: after cooldown expires, refresh succeeds and cached() returns versioned data.
            third = user_synthesis.refresh(
                tmp, 'scope-cool', product, flaky_model,
                now=now + user_synthesis.FAILURE_COOLDOWN_SECONDS + 1,
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(third.get('version'), user_synthesis.VERSION)
            self.assertEqual(user_synthesis.cached(tmp, 'scope-cool').get('version'), user_synthesis.VERSION)


if __name__ == '__main__':
    unittest.main()
