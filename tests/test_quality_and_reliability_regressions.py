"""Focused regression tests for bug fixes, recommendation quality, and hot-path optimizations."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.app.application import Application
from tide.app.pipeline_inspector import PipelineInspector
from tide.app.web_feed import WebFeedService
from tide.core import processes
from tide.core.settings import SettingsStore, write_json
from tide.recommendation.reading import behavior_feedback
from tide.core import feed_policy
from tide.feed.feed_inventory import inventory
from tide.feed.skill_cache import FeedStore
from tide.recommendation.generation import material_pool
from tide.recommendation.quality import editorial, evidence_quality, preference_policy
from tide.recommendation.reading.card_presentation import _detect_intent
from tide.recommendation.reading.engagement import _EXPLICIT_PICK_RE
from tide.recommendation.rules import candidate_rules, diversity, feed_ranking
from tide.sessions import session_parser, session_scope, snapshots, user_synthesis
from tide.sources import material_quality, provenance, social_discovery, source_identity
from tide.todos import todo_generation, todo_store
from tide.web import server as web_server


class QualityAndReliabilityRegressionTests(unittest.TestCase):
    # --- Wave 1: Core, Web, Todos, Channel Parity ---

    def test_linux_detached_zombie_is_finished_even_before_pid_one_reaps_it(self):
        from unittest.mock import mock_open
        with patch.object(sys, 'platform', 'linux'), patch.object(os, 'name', 'posix'), patch.object(
                os, 'waitpid', create=True, side_effect=ChildProcessError), patch(
                'builtins.open', mock_open(read_data=b'123 (name with ) inside) Z 1 2')), patch.object(os, 'kill') as signal:
            self.assertFalse(processes.alive(123))
            signal.assert_not_called()

    def test_alive_reaps_direct_child_zombie_process(self):
        proc = subprocess.Popen([sys.executable, '-c', 'pass'])
        try:
            # Give the trivial child a moment to exit into zombie state (without proc.wait()).
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if not processes.alive(proc.pid):
                    break
                time.sleep(0.02)
            self.assertFalse(processes.alive(proc.pid))
        finally:
            try:
                proc.wait(timeout=1)
            except Exception:
                pass

    def test_web_projection_sorts_topics_by_recency_before_slicing_60(self):
        cards = [
            {
                'id': f'idea-{i:024x}',
                'title': f'Old card {i}',
                'hook': 'Hook',
                'presentation': 'Body',
                'webShownAt': 1000 + i,
                'deliveredAt': 1000 + i,
                'createdAt': f'2026-01-{(i % 28) + 1:02d}T00:00:00Z',
            }
            for i in range(70)
        ]
        # Place the newest card at index 0 to verify recency sorting rather than tail slicing.
        newest = {
            'id': 'idea-' + 'f' * 24,
            'title': 'Newest card at head',
            'hook': 'Fresh',
            'presentation': 'Fresh body',
            'webShownAt': 99999,
            'createdAt': '2026-11-30T00:00:00Z',
        }
        with tempfile.TemporaryDirectory() as td:
            app = Application(Path(td))
            app.feed.save({'cards': [newest, *cards]})
            proj = WebFeedService(app).public()
        self.assertEqual(len(proj['topics']), 60)
        self.assertEqual(proj['topics'][0]['id'], newest['id'])

    def test_web_todo_delivery_isolated_from_skill_view_and_pacing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            feed = FeedStore(root / 'skill', root)
            req = {'project': str(root), 'history': 'project', 'external': 'cached',
                   'mode': 'auto', 'language': 'zh-CN', 'types': ['knowledge', 'todo']}
            scope = feed.scope(req)
            base_scope = feed.base_scope(req)
            from tide.todos.todo_store import TodoStore
            todos = TodoStore(root / 'skill', root)
            todo_scope = todos.scope(req)
            now = time.time()
            cards = [{
                'id': f'idea-{i:024x}',
                'title': f'Distinct knowledge topic alpha{i}',
                'hook': f'Summary {i}.',
                'presentation': f'**Topic {i}**\n\nSummary {i}.',
                'createdAt': '2026-11-30T00:00:00Z',
                'cacheScope': scope, 'baseScope': base_scope, 'language': 'zh-CN',
                'validUntil': now + 7200, 'category': '研究', 'direction': '自由探索', 'acquisition': ['search'], 'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{i}', 'url': f'https://host{i}.org/a/{i}', 'title': f'Src {i}'}],
                'references': [],
            } for i in range(15)]
            todo_item = {
                'id': 'todo-1', 'scope': todo_scope, 'project': str(root),
                'subject': 'Finish benchmark script', 'title': '完成压测脚本',
                'summary': '补齐本地压测。', 'nextStep': '运行脚本核对结果。',
                'status': 'open', 'certainty': 'confirmed', 'userIntent': True,
                'version': 2, 'checkedAt': now, 'eventAt': now - 60, 'updatedAt': now - 60,
                'createdAt': '2026-11-30T00:00:00Z',
                'presentation': '**完成压测脚本**\n\n补齐本地压测。',
                'shownVersion': 1, 'deliveredLanguage': 'zh-CN',
                'deliveredView': {'title': '旧技能标题', 'summary': '旧摘要', 'nextStep': '旧步骤'},
            }
            feed.save({'cards': cards, 'todos': {'todo-1': todo_item}})
            web_res = feed.show(req, limit=5, refill=False, channel='web')
            self.assertTrue(any(c.get('id') == 'todo-1' for c in web_res['cards']))
            after_web = feed.state()['todos']['todo-1']
            # Web delivery writes webShownVersion and leaves Skill's shownVersion/deliveredView intact.
            self.assertEqual(after_web.get('webShownVersion'), 2)
            self.assertEqual(after_web.get('shownVersion'), 1)
            self.assertEqual(after_web.get('deliveredView', {}).get('title'), '旧技能标题')
            # Skill delivery still sees todo-1 because Web receipts do not consume Skill pacing.
            skill_res = feed.show(req, limit=5, refill=False, channel='skill')
            self.assertTrue(any(c.get('id') == 'todo-1' for c in skill_res['cards']))

    def test_todo_user_override_survives_preference_config_change(self):
        now = time.time()
        item = {
            'id': 'todo-override-1', 'scope': 'sc', 'project': '/tmp/p',
            'subject': 'Audit release', 'title': '核对发布清单',
            'summary': '核对发布前各项检查。', 'nextStep': '跑完检查。',
            'status': 'open', 'certainty': 'confirmed', 'userIntent': True,
            'version': 1, 'checkedAt': now, 'eventAt': now - 30, 'updatedAt': now - 30,
            'userOverrideAt': now - 10, 'preferenceConfigKey': 'stale-config-key',
            'presentation': '**核对发布清单**\n\n核对发布前各项检查。',
        }
        ready = todo_store.ready_items(
            {'todos': {'todo-override-1': item}}, 'sc', now,
            {'language': 'zh-CN', 'project': '/tmp/p'},
            configured={'prefer': ['Rust'], 'less': [], 'exclude': []},
        )
        self.assertEqual([t['id'] for t in ready], ['todo-override-1'])

    def test_localization_exempts_pipeline_and_diagnostics_endpoints(self):
        # Verify server.py passes localize=False for /api/feed/pipeline and /api/diagnostics.
        src = Path(web_server.__file__).read_text(encoding='utf-8')
        self.assertIn("if path == '/api/feed/pipeline':", src)
        self.assertIn('self.send(200, self.services.application.pipeline(body), localize=False)', src)
        self.assertIn('support_report', src)
        self.assertIn('localize=False)', src)

    def test_pipeline_inspector_escapes_sqlite_like_wildcards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            import sqlite3
            db = root / 'session-context' / 'sessions.sqlite3'
            db.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(db) as conn:
                conn.execute('CREATE TABLE transcripts (path TEXT PRIMARY KEY, data TEXT, updated_at REAL)')
                conn.execute("""INSERT INTO transcripts VALUES ('s1', '{"title": "100% deterministic"}', 1.0)""")
                conn.execute("""INSERT INTO transcripts VALUES ('s2', '{"title": "100x heuristic"}', 2.0)""")
            inspector = PipelineInspector(root, root / 'skill')
            res = inspector.inspect('sqlite:transcripts', query='100%')
            self.assertEqual(res['total'], 1)
            self.assertEqual(res['rows'][0]['key'], 's1')

    # --- Wave 2: Sessions, Snapshots, User Synthesis ---

    def test_snapshots_tokens_splits_ascii_words_and_preserves_tech_and_numbers(self):
        toks = snapshots.tokens('How CUDA KV cache works in Python 3.12 with AI and RL')
        self.assertIn('cuda', toks)
        self.assertIn('kv', toks)
        self.assertIn('ai', toks)
        self.assertIn('rl', toks)
        self.assertIn('python', toks)
        self.assertIn('3', toks)
        self.assertIn('12', toks)
        self.assertNotIn('howcudakvcacheworksinpython312withaiandrl', toks)
        # Digits inside hyphenated IDs must not double-emit as standalone numbers.
        id_toks = snapshots.tokens('Fresh web web-gen-0-1')
        self.assertIn('web-gen-0-1', id_toks)
        self.assertNotIn('0', id_toks)
        self.assertNotIn('1', id_toks)

    def test_session_parser_strips_embedded_system_reminder_and_parses_bare_utc(self):
        cleaned = session_parser.clean_text(
            'Inspect memory leak.\n<system-reminder>Internal prompt</system-reminder>\nAlso check CPU.'
        )
        self.assertIn('Inspect memory leak.', cleaned)
        self.assertIn('Also check CPU.', cleaned)
        self.assertNotIn('Internal prompt', cleaned)
        ts = session_parser.cursor_timestamp('<timestamp>Monday, Nov 30, 2026, 10:20 AM (UTC)</timestamp>')
        self.assertEqual(ts, '2026-11-30T10:20:00+00:00')

    def test_session_scope_excludes_remote_host_workspace(self):
        cfg = {'excludedProjects': ['devbox::/srv/secret-app']}
        remote_session = {'id': 'r1', 'remote': True, 'hostId': 'devbox', 'cwd': '/srv/secret-app/sub'}
        other_host = {'id': 'r2', 'remote': True, 'hostId': 'otherbox', 'cwd': '/srv/secret-app/sub'}
        self.assertTrue(session_scope.excluded_project(remote_session, cfg))
        self.assertFalse(session_scope.excluded_project(other_host, cfg))

    def test_user_synthesis_affinity_ignores_boilerplate_and_handles_cjk_and_boundaries(self):
        synthesis = {
            'version': user_synthesis.VERSION,
            'themes': [{
                'id': 'th-1', 'name': 'CUDA KV Cache', 'activity': 'building',
                'summary': 'Recent project focus on Triton kernels and 强化学习 optimization',
                'publicTerms': ['CUDA', 'Triton', '强化学习', 'Go'],
                'distinctSessions': 3, 'distinctDays': 3, 'lastSeen': '2026-11-30',
            }],
            'workflows': [], 'activeProjects': [],
        }
        scorer = user_synthesis.card_affinity_scorer(synthesis)
        unrelated_boilerplate = {
            'title': 'Recent project focus on gardening tips',
            'hook': 'Current topic and recent project overview for tomatoes.',
            'editorialReview': {'topic': 'gardening', 'entity': 'Google'},
        }
        related_tech = {
            'title': 'Triton kernel fusion for CUDA KV cache',
            'hook': 'Reducing HBM bandwidth bottlenecks.',
            'editorialReview': {'topic': 'CUDA', 'entity': 'Triton'},
        }
        related_cjk = {
            'title': '大模型强化学习中的奖励塑形机制',
            'hook': '分析强化学习训练稳定性。',
            'editorialReview': {'topic': '强化学习', 'entity': ''},
        }
        self.assertEqual(scorer(unrelated_boilerplate), 0.0)
        self.assertGreater(scorer(related_tech), 0.08)
        self.assertGreater(scorer(related_cjk), 0.05)

    # --- Wave 3: Sources, QueryGuard, Provenance, MaterialPool ---

    def test_query_guard_supports_mixed_tech_cjk_and_hyphenated_compounds(self):
        g = social_discovery.QueryGuard()
        self.assertEqual(g.keyword('LLM 推理优化'), 'LLM 推理优化')
        self.assertEqual(g.keyword('Agent 记忆系统'), 'Agent 记忆系统')
        self.assertEqual(g.keyword('Multi-Agent 2026'), 'Multi-Agent 2026')
        self.assertEqual(g.keyword('GPT-4o 评测'), 'GPT-4o')
        self.assertEqual(g.keyword('问候 greeting'), '')

    def test_provenance_canonical_keys_and_no_skill_deadlock(self):
        self.assertEqual(
            provenance.article_key('https://arxiv.org/pdf/2501.12345v2.pdf'),
            provenance.article_key('https://alphaxiv.org/abs/2501.12345?utm_source=x'),
        )
        self.assertEqual(
            provenance.article_key('https://huggingface.co/papers/2501.12345'),
            provenance.article_key('https://arxiv.org/abs/2501.12345'),
        )
        self.assertEqual(
            provenance.article_key('https://example.org:443/post?fbclid=abc&id=7'),
            provenance.article_key('https://example.org/post?id=7'),
        )
        # When skill window is full (allow_skill=False), a pure-subscription skill card must not deadlock normal search cards.
        sub_skill = {
            'id': 'c-skill', 'acquisition': ['subscription'], 'isSkillRecommendation': True,
            'externalReferences': [{'url': 'https://skills.sh/org/tool', 'acquisition': ['subscription']}],
        }
        normal = {
            'id': 'c-search', 'acquisition': ['search'],
            'externalReferences': [{'url': 'https://example.org/post', 'acquisition': ['search']}],
        }
        state = {
            'cards': [],
            'exposures': [{'id': 'prev-skill', 'isSkillRecommendation': True, 'acquisition': ['search']}],
        }
        balanced = provenance.subscription_balanced([sub_skill, normal], state, request={})
        self.assertEqual([c['id'] for c in balanced], ['c-search'])

    def test_unsupported_language_detects_japanese_and_korean(self):
        self.assertTrue(source_identity.is_unsupported_language_material({
            'title': 'Rustで高速なKVストアを実装する', 'url': 'https://zenn.dev/a/articles/1',
        }))
        self.assertTrue(source_identity.is_unsupported_language_material({
            'title': '대규모 언어 모델 추론 최적화 가이드', 'url': 'https://velog.io/post/1',
        }))
        self.assertFalse(source_identity.is_unsupported_language_material({
            'title': 'How to build a fast KV store in Rust', 'url': 'https://example.org/kv',
        }))

    def test_material_pool_p0_3_rejected_context_does_not_clobber_other_context(self):
        with tempfile.TemporaryDirectory() as td:
            pool = material_pool.MaterialPool(Path(td))
            now = time.time()
            item = {
                'id': 'web-ctx-1', 'title': 'Memory allocator design in Rust',
                'url': 'https://example.org/rust-alloc', 'source': 'example.org',
                'text': 'Detailed technical benchmark of slab allocation in Rust.',
                'published': '2026-11-29T00:00:00Z', 'method': 'search', 'acquisition': ['search'],
                'materialQuality': {
                    'version': 1, 'decision': 'accept', 'topic': 'rust allocator',
                    'concept': 'slab memory layout', 'payoff': 'lower fragmentation',
                    'conditions': 'when allocating fixed sizes', 'readerQuestion': 'How do slab allocators reduce fragmentation?',
                },
            }
            ctx_a = [{'subject': 'Rust memory allocator', 'text': 'Working on Rust slab allocator'}]
            ctx_b = [{'subject': 'Linux kernel allocator', 'text': 'Studying slab allocator tradeoffs'}]
            # Lease and reject under context A
            leased = pool.take([item], [], ctx_a, 'owner-a', 1, now=now, reserve=True)
            self.assertEqual([m['id'] for m in leased], ['web-ctx-1'])
            pool.finish(leased, 'owner-a', rejected=[{'id': 'web-ctx-1', 'reason': 'unrelated'}])
            # Must stay hidden under context A, but selectable under context B!
            picked_a = pool.take([item], [], ctx_a, 'owner-a2', 1, now=now, reserve=False)
            picked_b = pool.take([item], [], ctx_b, 'owner-b', 1, now=now, reserve=False)
            self.assertEqual(picked_a, [])
            self.assertEqual([m['id'] for m in picked_b], ['web-ctx-1'])

    def test_material_pool_caps_skills_per_delivery_window(self):
        with tempfile.TemporaryDirectory() as td:
            pool = material_pool.MaterialPool(Path(td))
            now = time.time()
            skills = [
                {
                    'id': f'sk-{i}', 'title': f'Skill {i}: workflow automation {i}',
                    'url': f'https://skills.sh/org/skill-{i}', 'source': 'skills.sh',
                    'text': f'Automates recurring developer step {i}.',
                    'published': '2026-11-29T00:00:00Z', 'method': 'search', 'acquisition': ['search'],
                    'isSkillRecommendation': True,
                    'skillMeta': {'name': f'skill-{i}'},
                }
                for i in range(3)
            ]
            normal = {
                'id': 'art-1', 'title': 'Rust compiler incremental cache design',
                'url': 'https://blog.rust-lang.org/incr-cache', 'source': 'rust-lang.org',
                'text': 'How rustc tracks dependency hashes.',
                'published': '2026-11-29T00:00:00Z', 'method': 'search', 'acquisition': ['search'],
            }
            picked = pool.take([*skills, normal], [], [], 'owner-1', 4, now=now, reserve=True)
            self.assertEqual(sum(1 for m in picked if m.get('isSkillRecommendation')), 1)
            self.assertTrue(any(m['id'] == 'art-1' for m in picked))
            # Explicit skill request overrides the cap.
            picked_explicit = pool.take(skills, [], [], 'owner-2', 3, now=now, reserve=False, allow_multiple_skills=True)
            self.assertEqual(len(picked_explicit), 2)  # 1 leased by owner-1, remaining 2 eligible

    def test_material_quality_typographic_quote_repair_and_bilingual_same_question(self):
        source_text = 'We noticed that “speculative decoding” cuts tail latency by 2.1x on batch-1 workloads.'
        repaired = material_quality._span_in_source('"speculative decoding" cuts tail latency', source_text)
        self.assertIsNotNone(repaired)
        self.assertIn(repaired, source_text)
        self.assertTrue(material_quality.same_question(
            {'readerQuestion': '为什么推测解码能降低大模型推理尾延迟？'},
            {'readerQuestion': '推测解码如何降低大模型推理尾延迟？'},
        ))

    # --- Wave 4A & 4B: Editorial, Preferences, Evidence, Presentation, Engagement, Ranking, Diversity ---

    def test_editorial_retry_sentinel_does_not_corrupt_index_zero(self):
        candidates = [
            {'title': 'Card A', 'hook': 'Hook A', 'why': 'Why A', 'category': '工程', 'direction': '继续深挖',
             'task': {'purpose': 'useful', 'format': 'script', 'materials': 'sample',
                      'deliverable': 'Tool A', 'curiosity': 'C', 'firstStep': 'S1', 'doneWhen': 'D1', 'steps': ['a']}},
            {'title': 'Card B', 'hook': 'Hook B', 'why': 'Why B', 'category': '研究', 'direction': '继续深挖',
             'task': {'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                      'deliverable': 'Toy B', 'curiosity': 'C', 'firstStep': 'S2', 'doneWhen': 'D2', 'steps': ['b']}},
        ]
        calls = []

        def fake_model(prompt, schema, stage):
            calls.append(stage)
            if len(calls) == 1:
                # Card 0 valid reject, Card 1 malformed missing required field -> triggers retry ONLY for Card 1.
                return {'reviews': [
                    {'index': 0, 'decision': 'reject', 'priority': 'useful', 'topic': 'tool', 'entity': 'A',
                     'readerQuestion': 'What?', 'novelty': 'dup', 'reason': 'redundant'},
                    {'index': 1, 'decision': 'approve', 'priority': 'standout', 'topic': '', 'entity': '',
                     'readerQuestion': '', 'novelty': '', 'reason': ''},
                ]}, 'fake'
            # Malformed retry returns out-of-range index 99; sentinel -1 must NOT overwrite Card 0!
            return {'reviews': [
                {'index': 99, 'decision': 'approve', 'priority': 'standout', 'topic': 'toy', 'entity': 'B',
                 'readerQuestion': 'How does toy B work?', 'novelty': 'new', 'reason': 'fun'},
            ]}, 'fake'

        res = editorial.review({'candidates': candidates}, fake_model, [], [], [], {}, allow_partial=True, max_retries=1)
        # Card 0 was rejected in pass 1 and must NOT have been overwritten by the bogus index-99 retry!
        self.assertEqual([c['title'] for c in res['candidates']], [])

    def test_preference_policy_current_config_key_deterministic_score_and_exclusions(self):
        cfg = {'prefer': ['Rust'], 'less': ['Crypto'], 'exclude': ['Go', 'game', 'AI代理']}
        pol = preference_policy.current_policy({}, 'scope-x', cfg)
        self.assertEqual(pol['configKey'], preference_policy.digest(cfg))
        self.assertEqual(pol['version'], 'pending-configuration')
        # Deterministic prefer/less scoring when preferenceAssessment is absent.
        full_pol = {
            'version': 'v1', 'configKey': preference_policy.digest(cfg),
            'rules': [
                {'id': 'r1', 'subject': 'Rust', 'effect': 'prefer', 'origin': 'configuration'},
                {'id': 'r2', 'subject': 'Crypto', 'effect': 'less', 'origin': 'configuration'},
            ],
        }
        self.assertEqual(preference_policy.score({'title': 'Rust async runtime internals'}, full_pol), 1)
        self.assertEqual(preference_policy.score({'title': 'Crypto exchange outage postmortem'}, full_pol), -1)
        # Exclusions: plural 'games', compact mixed ASCII+CJK spacing, case-sensitive 2-char 'Go' vs lowercase 'go'.
        self.assertTrue(preference_policy.matches_excluded(['Best indie games of 2026'], ['game']))
        self.assertTrue(preference_policy.matches_excluded(['构建可靠的 AI 代理系统'], ['AI代理']))
        self.assertTrue(preference_policy.matches_excluded(['Building a scheduler in Go'], ['Go']))
        self.assertFalse(preference_policy.matches_excluded(['Where to go next with Python'], ['Go']))

    def test_evidence_quality_typographic_quotes_and_centered_excerpt(self):
        prefix = 'A' * 9000 + ' '
        quote = '“zero-copy IPC” reduces serialization overhead by 4x'
        suffix = ' ' + 'B' * 3000
        mat = {'id': 'w1', 'title': 'IPC', 'url': 'https://example.org/ipc', 'text': prefix + quote + suffix}
        excerpt = evidence_quality.public_excerpt(mat, quote='"zero-copy IPC" reduces serialization overhead by 4x')
        self.assertIn('zero-copy IPC', excerpt)
        self.assertLessEqual(len(excerpt), 8000)

    def test_candidate_rules_rejects_bool_value_and_intent_and_engagement_boundaries(self):
        ranked = candidate_rules.rank_candidates(
            {'candidates': [{'title': 'T', 'hook': 'H', 'why': 'W', 'category': 'c', 'direction': '自由探索',
                             'value': True, 'references': [], 'externalReferences': []}]},
            sources=[], past=[], limit=5,
        )
        self.assertEqual(ranked, [])
        # Open-tech connection-direction card without interests or connection scope is not mislabeled 'related'.
        self.assertNotEqual(_detect_intent({'direction': '连接新发现', 'interestIds': [], 'references': [], 'externalReferences': []}), 'related')
        # Explicit pick digit boundary: #10 must not falsely match item #1, while #2 matches #2.
        self.assertIsNone(_EXPLICIT_PICK_RE.search('展开 #10 吧'))
        m2 = _EXPLICIT_PICK_RE.search('展开 #2 吧')
        self.assertIsNotNone(m2)
        self.assertEqual(m2.group(2), '2')

    def test_behavior_feedback_additive_soft_score_and_exploration(self):
        now = time.time()
        cards = [
            {'id': f'c-{i}', 'title': f'Alpha rust topic {i}' if i == 3 else f'Beta java topic {i}',
             'hook': 'Details', 'category': 'rust' if i == 3 else 'java',
             'externalReferences': [{'url': f'https://pub{i}.org/{i}'}]}
            for i in range(6)
        ]
        # Positive history on 'rust' gives c-3 a positive behavioral adjustment (+up to 0.15).
        state = {
            'cards': [{'id': 'past-1', 'title': 'Alpha rust allocator', 'hook': 'Rust', 'category': 'rust',
                       'deliveredAt': now - 60, 'feedback': 'saved', 'externalReferences': []}],
            'behavior': {'past-1': {'feedback': {'value': 'saved', 'at': now - 60}}},
        }
        # All cards share explicit tier 0, with slightly differing soft scores.
        soft = {f'c-{i}': 0.10 - i * 0.01 for i in range(6)}
        ranked = behavior_feedback.rank(cards, state, preference=lambda c: 0, now=now, soft_score=lambda c: soft[c['id']])
        # With additive soft_score + behavioral boost, c-3 (rust) climbs ahead of higher-soft beta cards!
        self.assertLess([c['id'] for c in ranked].index('c-3'), 3)

    def test_diversity_publishers_saturation_guard_and_intra_batch_entity_fatigue(self):
        # Multi-author hosting platforms split by author/owner.
        self.assertEqual(diversity.publisher({'url': 'https://github.com/alice/tool'}), 'github.com/alice')
        self.assertEqual(diversity.publisher({'url': 'https://github.com/bob/tool'}), 'github.com/bob')
        self.assertEqual(diversity.publisher({'url': 'https://huggingface.co/deepseek-ai/r1'}), 'huggingface.co/deepseek-ai')
        self.assertEqual(diversity.publisher({'url': 'https://alice.substack.com/p/1'}), 'alice.substack.com')
        self.assertEqual(diversity.publisher({'url': 'https://bob.substack.com/p/1'}), 'bob.substack.com')
        self.assertEqual(diversity.publisher({'url': 'https://mp.weixin.qq.com/s/abc', 'feedId': 'acct1'}), 'mp.weixin.qq.com/acct1')
        # Single generic modifier in saturated topics must not block unrelated topics.
        self.assertFalse(diversity.topic_matches_saturated('Postgres storage guide', {'guide'}))
        # Intra-batch _entity_matches separates 'vLLM' and 'vLLM v0.8' so an unrelated card comes second.
        c1 = {'id': '1', 'editorialReview': {'topic': 'inference', 'entity': 'vLLM'}, 'externalReferences': [{'url': 'https://a.org/1'}]}
        c2 = {'id': '2', 'editorialReview': {'topic': 'serving', 'entity': 'vLLM v0.8'}, 'externalReferences': [{'url': 'https://b.org/2'}]}
        c3 = {'id': '3', 'editorialReview': {'topic': 'compilers', 'entity': 'LLVM'}, 'externalReferences': [{'url': 'https://c.org/3'}]}
        spread = diversity.spread_cards([c1, c2, c3])
        self.assertEqual([c['id'] for c in spread[:2]], ['1', '3'])

    def test_feed_ranking_terms_and_inventory_count_only_parity(self):
        t = feed_ranking.terms('Multi-Agent RL fine-tuning for KV cache')
        self.assertTrue({'multi-agent', 'multi', 'agent', 'rl', 'fine-tuning', 'fine', 'tuning', 'kv'}.issubset(t))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            feed = FeedStore(root / 'skill', root)
            req = {'project': str(root), 'history': 'project', 'external': 'cached',
                   'mode': 'auto', 'language': 'zh-CN', 'types': ['knowledge', 'artifact']}
            scope = feed.scope(req)
            base_scope = feed.base_scope(req)
            now = time.time()
            cards = [{
                'id': f'idea-{i:024x}', 'title': f'Unique topic item alpha{i}', 'hook': 'Hook',
                'presentation': 'Body', 'cacheScope': scope, 'baseScope': base_scope, 'language': 'zh-CN',
                'validUntil': now + 3600, 'createdAt': '2026-11-30T00:00:00Z',
                'sourcePolicyVersion': 2,
                'externalReferences': [{'url': f'https://host{i}.org/x/{i}'}], 'references': [],
            } for i in range(12)]
            st = {'cards': cards, 'exposures': []}
            full = inventory(feed, st, scope, now, req)
            fast = inventory(feed, st, scope, now, req, count_only=True)
            self.assertEqual(len(full), 12)
            self.assertEqual(len(fast), 12)


if __name__ == '__main__':
    unittest.main()
