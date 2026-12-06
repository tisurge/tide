"""Tests for workflow-driven opportunistic skill discovery and hands-on artifact mixing."""
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.app.application import Application
from tide.core.settings import write_json
from tide.recommendation.generation.skill_generation import prepare_batches
from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
from tide.recommendation.rules.candidate_rules import rank_candidates
from tide.sources.article_text import _github_raw_markdown_url
from tide.sources.social_discovery import QueryGuard
from tide.sources.skill_discovery import (
    SKILL_DELIVERY_WINDOW,
    discover_skills_sh,
    installed_skill_names,
    is_skill_recommendation,
    workflow_skill_queries,
)


class SkillDiscoveryAndArtifactMixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = Application(self.root / 'data')
        self.app.settings.set('defaults.language', 'zh-CN')
        self.store = self.app.feed

    def test_installed_skill_names_and_privacy_guarded_workflow_queries(self):
        fake_home = self.root / 'home'
        proj = self.root / 'proj'
        (fake_home / '.agents/skills/playwright-cli').mkdir(parents=True)
        (fake_home / '.agents/skills/playwright-cli/SKILL.md').write_text(
            '---\nname: playwright-cli\ndescription: Browser automation\n---\n', encoding='utf-8')
        (proj / '.trae/skills/custom-linter').mkdir(parents=True)
        (proj / '.trae/skills/custom-linter/SKILL.md').write_text(
            '---\nname: custom-linter\n---\n', encoding='utf-8')

        installed = installed_skill_names(project=proj, home=fake_home)
        self.assertIn('tide', installed)
        self.assertIn('playwright-cli', installed)
        self.assertIn('custom-linter', installed)

        public_vocab = [
            'playwright browser testing', 'pull request review',
            'database schema migration', 'sql query optimization',
        ] * 3
        guard = QueryGuard(public_vocab, names=['secret-internal-service', 'corp-monorepo'])
        product = {
            'privateTerms': ['secret-internal-service'],
            'items': [
                {
                    'id': 'w-installed', 'kind': 'topic', 'subject': 'playwright cli',
                    'keywords': ['playwright cli'], 'supportCount': 4, 'updated': '2026-11-22T01:00:00Z',
                },
                {
                    'id': 'w-private', 'kind': 'goal', 'subject': 'secret-internal-service deploy',
                    'keywords': ['secret-internal-service deploy'], 'supportCount': 3, 'updated': '2026-11-22T02:00:00Z',
                },
                {
                    'id': 'w-pr', 'kind': 'topic', 'subject': 'pull request review',
                    'keywords': ['pull request review'], 'supportCount': 3, 'updated': '2026-11-22T03:00:00Z',
                },
                {
                    'id': 'w-db', 'kind': 'goal', 'subject': 'database schema migration',
                    'keywords': ['database schema migration'], 'supportCount': 2, 'updated': '2026-11-21T03:00:00Z',
                },
            ],
        }
        queries = workflow_skill_queries(product, installed=installed, guard=guard, limit=2)
        self.assertEqual(len(queries), 2)
        self.assertTrue(any('pull request review' in q for q in queries), queries)
        self.assertTrue(any('database schema migration' in q for q in queries), queries)
        self.assertFalse(any('playwright' in q for q in queries), queries)
        self.assertFalse(any('secret-internal-service' in q for q in queries), queries)

    def test_github_blob_markdown_maps_to_raw_content_url(self):
        self.assertEqual(
            _github_raw_markdown_url('https://github.com/vercel-labs/agent-skills/blob/main/skills/react/SKILL.md'),
            'https://raw.githubusercontent.com/vercel-labs/agent-skills/main/skills/react/SKILL.md',
        )
        self.assertEqual(_github_raw_markdown_url('https://github.com/vercel-labs/agent-skills/issues/1'), '')

    def test_sample_artifacts_validate_and_surface_in_mixed_auto_delivery(self):
        minigame = {
            'title': '动手做一个两分钟可玩的轨道弹弓小游戏',
            'category': '创意小游戏',
            'hook': '拖动发射角度让探测器借行星引力绕桩得分，直观感受引力弹弓为什么既能加速又能拐弯。单页即可直接开玩。',
            'direction': '自由探索',
            'value': 0.85,
            'references': [],
            'externalReferences': [],
            'interestIds': [],
            'task': {
                'purpose': 'fun',
                'format': 'webpage',
                'materials': 'sample',
                'deliverable': '单页可交互的引力弹弓闯关小游戏（index.html）',
                'curiosity': '亲手调节切入角与初速度，看探测器如何借双星引力完成极限变轨得分',
                'firstStep': '生成包含两颗行星引力场与拖拽发射轨迹预览的 HTML 画布',
                'doneWhen': '可以用鼠标拖拽发射并完成至少三个不同星历关卡的得分结算',
                'steps': ['绘制双星引力场与实时轨迹预测线', '加入三个障碍与目标轨道关卡并计分'],
            },
        }
        skill_artifact = {
            **minigame,
            'title': '把高频接口回归比对沉淀成可复用 Skill',
            'category': '工作流提效',
            'direction': '继续深挖',
            'task': {
                **minigame['task'],
                'purpose': 'useful',
                'format': 'skill',
                'deliverable': '可复用的接口响应快照比对 SKILL.md',
            },
        }
        ranked = rank_candidates(
            {'candidates': [minigame, skill_artifact]},
            sources=[], past=[], limit=4, materials=[],
            require_external_links=True,
            understanding=[{'id': 'u1', 'kind': 'topic', 'subject': 'API regression diff'}],
        )
        self.assertEqual(len(ranked), 2)

        # Verify prepare_batches marks one shard artifactFocus when ready stock has 0 artifacts,
        # and FeedStore.show mixes a ready artifact into a 5-card batch ahead of deeper knowledge stock.
        request = self.app.request({'project': str(self.root), 'history': 'off', 'external': 'off',
                                    'types': ['knowledge', 'artifact', 'todo'], 'count': 5})
        scope = self.store.scope(request)
        now = time.time()
        state = self.store.state()
        knowledge_cards = [
            {
                'id': f'idea-{i:024x}',
                'title': f'阅读卡片 {i} ' + hashlib.sha256(str(i).encode()).hexdigest()[:8],
                'hook': '一段有具体结论的阅读内容。' * 4,
                'presentation': f'**阅读卡片 {i}**\n\n内容摘要',
                'createdAt': '2026-11-22T00:00:00+00:00',
                'cacheScope': scope,
                'baseScope': self.store.base_scope(request),
                'createdAt': now + 10,
                'language': 'zh-CN',
                'validUntil': now + 7200,
                'recommendationGeneration': 1,
                'category': f'cat-{i}',
                'direction': '连接新发现',
                'acquisition': ['search'],
                'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{i}', 'title': f'Src {i}', 'url': f'https://host{i}.org/{i}'}],
                'references': [],
            }
            for i in range(8)
        ]
        artifact_card = {
            **knowledge_cards[0],
            'id': 'idea-' + ('a' * 24),
            'createdAt': now - 60,
            'title': '单页引力弹弓闯关小游戏',
            'presentation': '**单页引力弹弓闯关小游戏**\n\n产物：index.html',
            'category': 'cat-game',
            'externalReferences': [],
            'task': minigame['task'],
            'taskPolicyVersion': TASK_POLICY_VERSION,
        }
        # Place artifact_card at the very end behind 8 knowledge cards.
        state['cards'] = [*knowledge_cards, artifact_card]
        self.store.save(state)

        from test_material_quality import approved_sources
        mats = [{'title': f'Obs {i}', 'source': 'fixture', 'url': f'https://example.org/m/{i}',
                 'text': f'Concrete experiment finding {i}. ' * 6} for i in range(8)]
        req_with_mats = {**request, 'materials': {'materials': mats}}
        with patch('tide.core.providers.ModelClient.__call__',
                   side_effect=lambda prompt, schema, stage: (approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture')):
            parts = prepare_batches(self.store, {'id': 'j1', 'createdAt': now, 'request': req_with_mats},
                                    self.store.scope(req_with_mats), [4, 4])
        self.assertTrue(parts[-1].get('artifactFocus'))

        shown = self.store.show(request, limit=5, refill=False)
        self.assertEqual(len(shown['cards']), 5)
        self.assertEqual(sum(1 for c in shown['cards'] if c.get('kind') == 'task'), 1)
        self.assertEqual(shown['cards'][-1]['id'], artifact_card['id'])

    def test_skills_sh_public_search_privacy_dedup_and_evidence_gate(self):
        fake_home = self.root / 'home2'
        proj = self.root / 'proj2'
        (fake_home / '.cursor/skills/playwright-cli').mkdir(parents=True)
        (fake_home / '.cursor/skills/playwright-cli/SKILL.md').write_text(
            '---\nname: playwright-cli\n---\n', encoding='utf-8')
        (fake_home / '.claude/skills/pr-review-pro').mkdir(parents=True)
        (fake_home / '.claude/skills/pr-review-pro/SKILL.md').write_text(
            '---\nname: pr-review-pro\n---\n', encoding='utf-8')
        proj.mkdir(parents=True)

        public_vocab = [
            'database schema migration',
            'pull request review',
            'flaky test debugging',
        ] * 3
        guard = QueryGuard(public_vocab, names=['acme-internal-gateway', 'secret-codename'])
        product = {
            'privateTerms': ['acme-internal-gateway'],
            'items': [
                {
                    'id': 'one-off', 'kind': 'topic', 'subject': 'flaky test debugging',
                    'keywords': ['flaky test debugging'], 'supportCount': 1, 'updated': '2026-11-23T01:00:00Z',
                },
                {
                    'id': 'private-pain', 'kind': 'goal', 'subject': 'acme-internal-gateway migration',
                    'keywords': ['acme-internal-gateway'], 'supportCount': 4, 'updated': '2026-11-23T02:00:00Z',
                },
                {
                    'id': 'repeated-db', 'kind': 'goal', 'subject': 'database schema migration',
                    'keywords': ['database schema migration'], 'supportCount': 3, 'updated': '2026-11-23T03:00:00Z',
                },
            ],
        }

        requested_urls = []
        detail_html = (
            '<html><body><header>Header nav</header><main>'
            '<h1>schema-migration-guard</h1>'
            '<p>Skills / prisma / agent-skills / schema-migration-guard</p>'
            '<pre>npx skills add https://github.com/prisma/agent-skills --skill schema-migration-guard</pre>'
            '<h2>Summary</h2>'
            '<p>Detects destructive DDL changes, lock-heavy column rewrites, and missing backfill steps '
            'before applying SQL migrations in PostgreSQL and MySQL production databases.</p>'
            '<h2>SKILL.md</h2>'
            '<p>Run expand-and-contract checks on every migration file, flag table-rewriting ALTER statements, '
            'and generate safe two-phase rollout plans with rollback verification queries.</p>'
            '<section class="mt-16"><h2>Related skills</h2><p>unrelated-footer-skill should never enter excerpt</p></section>'
            '</main></body></html>'
        ).encode('utf-8')

        def fake_fetch(url, limit=512 * 1024):
            requested_urls.append(url)
            if url.startswith('https://skills.sh/api/search?'):
                body = json.dumps({
                    'skills': [
                        {
                            'id': 'microsoft/playwright-cli/playwright-cli',
                            'source': 'microsoft/playwright-cli',
                            'skillId': 'playwright-cli',
                            'name': 'playwright-cli',
                            'installs': 95000,
                        },
                        {
                            'id': 'acme/tiny-repo/low-install-skill',
                            'source': 'acme/tiny-repo',
                            'skillId': 'low-install-skill',
                            'name': 'low-install-skill',
                            'installs': 12,
                        },
                        {
                            'id': 'acme/stub-repo/empty-doc-skill',
                            'source': 'acme/stub-repo',
                            'skillId': 'empty-doc-skill',
                            'name': 'empty-doc-skill',
                            'installs': 800,
                        },
                        {
                            'id': 'prisma/agent-skills/schema-migration-guard',
                            'source': 'prisma/agent-skills',
                            'skillId': 'schema-migration-guard',
                            'name': 'schema-migration-guard',
                            'installs': 4200,
                        },
                    ],
                }).encode('utf-8')
                return url, 'application/json', body
            if 'empty-doc-skill' in url:
                return url, 'text/html', b'<html><main><h1>empty-doc-skill</h1><p>Too short.</p></main></html>'
            if url == 'https://www.skills.sh/prisma/agent-skills/schema-migration-guard':
                return url, 'text/html', detail_html
            raise OSError('HTTP 404')

        discovered = discover_skills_sh(
            self.root / 'data',
            product,
            project=proj,
            home=fake_home,
            guard=guard,
            limit=2,
            fetcher=fake_fetch,
        )
        self.assertEqual(discovered['queries'], ['database schema migration'])
        self.assertTrue(all('acme-internal-gateway' not in u and 'flaky' not in u for u in requested_urls))
        self.assertEqual(len(discovered['items']), 1)
        mat = discovered['items'][0]
        self.assertEqual(mat['url'], 'https://skills.sh/prisma/agent-skills/schema-migration-guard')
        self.assertTrue(mat['isSkillRecommendation'])
        self.assertEqual(
            mat['skillMeta']['installCommand'],
            'npx skills add https://github.com/prisma/agent-skills --skill schema-migration-guard',
        )
        self.assertIn('expand-and-contract checks', mat['text'])
        self.assertNotIn('unrelated-footer-skill', mat['text'])

        # Publish through card_publication and verify get <id> returns installGuide for the current Agent.
        batch_id = 'batch-' + ('b' * 24)
        request = self.app.request({'project': str(proj), 'history': 'off', 'external': 'cached'})
        scope = self.store.scope(request)
        write_json(self.store.directory / 'batches' / (batch_id + '.json'), {
            'id': batch_id,
            'project': str(proj),
            'cacheScope': scope,
            'baseScope': self.store.base_scope(request),
            'limit': 4,
            'mode': 'auto',
            'sessions': [],
            'materials': [mat],
            'understanding': {'version': 1, 'items': product['items']},
            'requestCriteria': {'language': 'zh-CN'},
            'taskPolicyVersion': TASK_POLICY_VERSION,
        })
        from tide.recommendation.quality.card_publication import publish
        published = publish(self.store, batch_id, {
            'candidates': [{
                'title': '数据库迁移防锁表检查：schema-migration-guard Skill',
                'category': '工作流工具',
                'hook': '你在多个会话里反复处理数据库 schema 迁移，这个公开 Skill 能在执行前自动拦截重写整表的 DDL 与缺失回填步骤。',
                'direction': '连接新发现',
                'value': 0.82,
                'references': [],
                'externalReferences': [{
                    'web_id': mat['id'],
                    'quote': 'Detects destructive DDL changes, lock-heavy column rewrites, and missing backfill steps',
                }],
                'interestIds': ['repeated-db'],
            }],
        })
        self.assertEqual(len(published['cards']), 1)
        card = published['cards'][0]
        self.assertTrue(card['isSkillRecommendation'])
        self.assertIn('npx skills add https://github.com/prisma/agent-skills --skill schema-migration-guard', card['presentation'])
        detail = self.app.get(card['id'], agent='cursor', project=str(proj))
        self.assertIn('installGuide', detail)
        self.assertEqual(
            detail['installGuide']['installCommand'],
            'npx skills add https://github.com/prisma/agent-skills --skill schema-migration-guard',
        )

    def test_global_persistent_one_in_fifteen_sliding_window_and_explicit_bypass(self):
        self.assertEqual(SKILL_DELIVERY_WINDOW, 15)
        request_codex = self.app.request({
            'project': str(self.root), 'agent': 'codex', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 5,
        })
        scope = self.store.scope(request_codex)
        base_scope = self.store.base_scope(request_codex)
        now = time.time()

        def make_card(idx, *, skill=False):
            cid = f"idea-{'s' if skill else 'k'}{idx:023x}"
            url = f'https://skills.sh/org/repo/skill-{idx}' if skill else f'https://pub{idx}.example.org/post-{idx}'
            card = {
                'id': cid,
                'title': f"{'公开 Skill' if skill else '深度文章'} {idx} " + hashlib.sha256(cid.encode()).hexdigest()[:8],
                'hook': '具体可核实的技术机制与实验数据摘要。' * 3,
                'presentation': f'**Card {idx}**\n\nBody',
                'createdAt': now + (100 - idx),
                'cacheScope': scope,
                'baseScope': base_scope,
                'language': 'zh-CN',
                'validUntil': now + 7200,
                'recommendationGeneration': 1,
                'category': f'cat-{idx}',
                'direction': '连接新发现',
                'acquisition': ['search'],
                'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{idx}', 'title': f'Ref {idx}', 'url': url}],
                'references': [],
            }
            if skill:
                card['isSkillRecommendation'] = True
                card['skillMeta'] = {
                    'id': f'org/repo/skill-{idx}',
                    'name': f'skill-{idx}',
                    'skillId': f'skill-{idx}',
                    'source': 'org/repo',
                    'installs': 1500,
                    'url': url,
                    'repositoryUrl': 'https://github.com/org/repo',
                    'installCommand': f'npx skills add https://github.com/org/repo --skill skill-{idx}',
                }
            return card

        skill_cards = [make_card(1, skill=True), make_card(2, skill=True), make_card(3, skill=True)]
        regular_cards = [make_card(10 + i, skill=False) for i in range(20)]
        state = self.store.state()
        state['cards'] = [skill_cards[0], skill_cards[1], skill_cards[2], *regular_cards]
        self.store.save(state)

        # Batch 1 (codex, cards 1..5): at most 1 Skill card delivered; S2 and S3 held back.
        b1 = self.app.recommend({
            'project': str(self.root), 'agent': 'codex', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 5,
        }, refill=False)
        self.assertEqual(len(b1['cards']), 5)
        self.assertEqual(sum(1 for c in b1['cards'] if c.get('isSkillRecommendation')), 1)

        # Batch 2 (trae, cards 6..10): 0 Skill cards allowed.
        b2 = self.app.recommend({
            'project': str(self.root), 'agent': 'trae', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 5,
        }, refill=False)
        self.assertEqual(len(b2['cards']), 5)
        self.assertEqual(sum(1 for c in b2['cards'] if c.get('isSkillRecommendation')), 0)

        # Batch 3 (new process / traex, cards 11..15): still within 15 cards of S1 at index 0, so 0 Skill cards!
        reloaded_app = Application(self.root / 'data')
        b3 = reloaded_app.recommend({
            'project': str(self.root), 'agent': 'traex', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 5,
        }, refill=False)
        self.assertEqual(len(b3['cards']), 5)
        self.assertEqual(sum(1 for c in b3['cards'] if c.get('isSkillRecommendation')), 0)

        # Batch 4 (cards 16..20): 14 non-skill cards now separate index 0 from index 15 -> S2 is allowed once!
        b4 = reloaded_app.recommend({
            'project': str(self.root), 'agent': 'codex', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 5,
        }, refill=False)
        self.assertEqual(len(b4['cards']), 5)
        self.assertEqual(sum(1 for c in b4['cards'] if c.get('isSkillRecommendation')), 1)

        exposures = reloaded_app.feed.state()['exposures']
        self.assertEqual(len(exposures), 20)
        for start_idx in range(0, len(exposures) - SKILL_DELIVERY_WINDOW + 1):
            window_slice = exposures[start_idx:start_idx + SKILL_DELIVERY_WINDOW]
            self.assertLessEqual(
                sum(1 for entry in window_slice if is_skill_recommendation(entry)),
                1,
                f'Window starting at {start_idx} exceeded 1 Skill card',
            )

        # Explicit user tool/skill request bypasses the 1-in-15 cooldown immediately for S3.
        b_explicit = reloaded_app.recommend({
            'project': str(self.root), 'agent': 'codex', 'history': 'off', 'external': 'off',
            'types': ['knowledge'], 'count': 3,
            'userMessage': '推荐好用的 Agent Skill 工具',
        }, refill=False)
        self.assertTrue(any(c.get('isSkillRecommendation') for c in b_explicit['cards']))

    def test_workflow_queries_unlock_cross_session_chinese_observations_without_isolated_noise(self):
        from tide.sources.skill_discovery import SLUG_RE, workflow_skill_queries
        self.assertIsNone(SLUG_RE.match('skill with spaces'))
        self.assertIsNotNone(SLUG_RE.match('playwright-cli'))
        product = {
            'privateTerms': [],
            'items': [
                {'id': 'o1', 'sessionId': 'sess-1', 'kind': 'goal', 'subject': '前端 UI 对比度与自动化巡检',
                 'keywords': ['自动化测试 frontend testing'],
                 'searchPlan': {'domain': 'frontend', 'topic': 'browser automation testing'},
                 'supportCount': 1, 'current': True},
                {'id': 'o2', 'sessionId': 'sess-2', 'kind': 'topic', 'subject': '验证本地页面与自动化测试',
                 'keywords': ['前端 UI testing'],
                 'searchPlan': {'domain': 'frontend', 'topic': 'ui regression testing'},
                 'supportCount': 1, 'current': True},
                {'id': 'o3', 'sessionId': 'sess-3', 'kind': 'topic', 'subject': 'rust borrow checker lifetimes',
                 'keywords': ['borrow checker'], 'supportCount': 1, 'current': True},
            ],
        }
        queries = workflow_skill_queries(product, installed=set(), limit=4, require_repeated=True)
        self.assertTrue(queries)
        self.assertTrue(any('frontend' in q or 'automation' in q or 'testing' in q for q in queries), queries)
        self.assertFalse(any('rust' in q for q in queries), queries)

    def test_generic_token_false_match_rejected_tight_query_fallback_and_install_ranking(self):
        from tide.sources.skill_discovery import discover_skills_sh, _tight_skill_query

        self.assertEqual(_tight_skill_query('LLM model routing'), 'model routing')
        self.assertEqual(_tight_skill_query('cross-platform regression testing'), 'regression testing')
        self.assertEqual(_tight_skill_query('model routing'), '')

        product = {
            'privateTerms': [],
            'items': [],
            'synthesis': {
                'version': 1,
                'workflows': [
                    {
                        'id': 'wf-bench', 'name': 'Benchmark evidence', 'cadence': 'on_demand',
                        'distinctSessions': 4, 'lastSeen': '2026-11-30',
                        'publicTerms': ['benchmark evidence analysis'],
                    },
                    {
                        'id': 'wf-route', 'name': 'Model routing', 'cadence': 'event_driven',
                        'distinctSessions': 3, 'lastSeen': '2026-11-29',
                        'publicTerms': ['LLM model routing'],
                    },
                ],
                'themes': [], 'activeProjects': [],
            },
        }
        seen_urls = []
        def fake_fetch(url, limit=256 * 1024):
            seen_urls.append(url)
            if 'q=benchmark+evidence+analysis' in url:
                payload = {'skills': [
                    {'id': 'affaan-m/ecc/benchmark-methodology', 'skillId': 'benchmark-methodology',
                     'name': 'benchmark-methodology', 'source': 'affaan-m/ecc', 'installs': 6900},
                    {'id': 'postplusai/postplus-skills/shot-by-shot-analysis', 'skillId': 'shot-by-shot-analysis',
                     'name': 'shot-by-shot-analysis', 'source': 'postplusai/postplus-skills', 'installs': 500},
                ]}
                return (url, 'application/json', json.dumps(payload).encode())
            if 'q=LLM+model+routing' in url:
                payload = {'skills': [
                    {'id': 'smallorg/smallrepo/model-router', 'skillId': 'model-router',
                     'name': 'model-router', 'source': 'smallorg/smallrepo', 'installs': 101},
                ]}
                return (url, 'application/json', json.dumps(payload).encode())
            if 'q=model+routing' in url:
                payload = {'skills': [
                    {'id': 'community/skills/model-routing', 'skillId': 'model-routing',
                     'name': 'model-routing', 'source': 'community/skills', 'installs': 650},
                ]}
                return (url, 'application/json', json.dumps(payload).encode())
            if 'benchmark-methodology' in url:
                body = '---\nname: benchmark-methodology\ndescription: Rigorous LLM benchmark methodology and evidence checks.\n---\n# Benchmark Methodology\n' + ('Run reproducible benchmark suites and verify evaluation baselines. ' * 6)
                return (url, 'text/markdown', body.encode())
            if 'model-routing' in url:
                body = '---\nname: model-routing\ndescription: Route prompts across LLM models by cost and latency.\n---\n# Model Routing\n' + ('Configure model routing policies, fallback thresholds, and latency budgets. ' * 6)
                return (url, 'text/markdown', body.encode())
            body = '---\nname: generic\ndescription: Generic video editing shot analysis workflow.\n---\n# Shot Analysis\n' + ('Break down video frames shot by shot for film editing. ' * 6)
            return (url, 'text/markdown', body.encode())

        res = discover_skills_sh(
            self.root / 'skills-cache', product, home=self.root / 'empty-home',
            limit=2, fetcher=fake_fetch,
        )
        picked_ids = [item['skillMeta']['id'] for item in res['items']]
        self.assertEqual(picked_ids, ['affaan-m/ecc/benchmark-methodology', 'community/skills/model-routing'])
        res_all = discover_skills_sh(
            self.root / 'skills-cache', product, home=self.root / 'empty-home',
            limit=4, fetcher=fake_fetch,
        )
        all_ids = [item['skillMeta']['id'] for item in res_all['items']]
        self.assertNotIn('postplusai/postplus-skills/shot-by-shot-analysis', all_ids)

    def test_prepare_batches_appends_dedicated_tasks_shard_when_artifacts_scarce(self):
        now = time.time()
        request = self.app.request({
            'project': str(self.root), 'history': 'all', 'external': 'off',
            'types': ['knowledge', 'artifact', 'todo'], 'count': 5,
        })
        scope = self.store.scope(request)
        # Seed 8 knowledge cards and 0 artifact cards in ready stock.
        state = self.store.state()
        state['cards'] = [
            {
                'id': f'k-{i:024x}', 'title': f'Card {i}', 'hook': 'Concrete finding ' * 4,
                'presentation': f'**Card {i}**', 'createdAt': now, 'cacheScope': scope,
                'baseScope': self.store.base_scope(request), 'language': 'zh-CN',
                'validUntil': now + 7200, 'recommendationGeneration': 1, 'category': '研究', 'direction': '连接新发现',
                'acquisition': ['search'], 'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{i}', 'title': f'Src {i}', 'url': f'https://host{i}.org/{i}'}],
                'references': [],
            }
            for i in range(8)
        ]
        self.store.save(state)
        fake_batch_id = 'batch-111111111111111111111111'
        fake_batch = {
            'id': fake_batch_id, 'createdAt': '2026-11-30T00:00:00+00:00',
            'project': str(self.root), 'cacheScope': scope, 'limit': 4, 'mode': 'auto',
            'sessions': [], 'poolOwner': fake_batch_id, 'warnings': [],
            'materials': [{'id': f'web-{i}', 'title': f'M {i}', 'text': 'Body ' * 8, 'url': f'https://ex.org/{i}'} for i in range(4)],
            'understanding': {'version': 'u1', 'items': [{'id': 'i1', 'kind': 'interest', 'subject': 'LLM routing', 'text': 'Routing'}]},
            'past': [], 'supply': {},
        }
        (self.store.directory / 'batches').mkdir(parents=True, exist_ok=True)
        write_json(self.store.directory / 'batches' / f'{fake_batch_id}.json', fake_batch)
        with patch.object(self.store, 'prepare', return_value=fake_batch):
            parts = prepare_batches(self.store, {'id': 'j-art', 'createdAt': now, 'request': request}, scope, [4])
        # Reading shard + 1 dedicated mode='tasks' shard with read-only context materials (poolOwner=None).
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0]['mode'], 'auto')
        self.assertEqual(parts[1]['mode'], 'tasks')
        self.assertEqual(len(parts[1]['materials']), 4)
        self.assertIsNone(parts[1]['poolOwner'])
        self.assertEqual(parts[1]['limit'], 2)
        self.assertTrue(parts[1]['artifactFocus'])
        env = json.loads((self.store.directory / 'batches' / f"{parts[1]['id']}.json").read_text(encoding='utf-8'))
        self.assertEqual(env['mode'], 'tasks')
        self.assertEqual(len(env['materials']), 4)

    def test_dedicated_tasks_shard_works_without_sessions_and_prioritizes_playful_web_finds(self):
        from types import SimpleNamespace
        from tide.sources.material_quality import decision
        now = time.time()
        request = self.app.request({
            'project': str(self.root), 'history': 'off', 'external': 'cached',
            'types': ['knowledge', 'artifact'], 'count': 5,
        })
        scope = self.store.scope(request)
        state = self.store.state()
        state['cards'] = [
            {
                'id': f'k-{i:024x}', 'title': f'Card {i}', 'hook': 'Concrete finding ' * 4,
                'presentation': f'**Card {i}**', 'createdAt': now, 'cacheScope': scope,
                'baseScope': self.store.base_scope(request), 'language': 'zh-CN',
                'validUntil': now + 7200, 'recommendationGeneration': 1, 'category': '研究', 'direction': '连接新发现',
                'acquisition': ['search'], 'sourcePolicyVersion': 2,
                'externalReferences': [{'web_id': f'w-{i}', 'title': f'Src {i}', 'url': f'https://host{i}.org/{i}'}],
                'references': [],
            }
            for i in range(8)
        ]
        self.store.save(state)
        dry_mats = [
            {'id': f'dry-{i}', 'title': f'Distributed Consensus Study {i}', 'text': 'Consensus latency ' * 8,
             'url': f'https://sys.example.org/{i}'}
            for i in range(3)
        ]
        playful_text = 'A tiny browser pixel aquarium where fish react to mouse ripples and lo-fi chimes.' * 3
        playful_mat = {
            'id': 'fun-web-1', 'title': 'Show HN: Lo-Fi Pixel Aquarium Toy',
            'url': 'https://toy.example.org/aquarium', 'text': playful_text,
            'materialQuality': decision({
                'verdict': 'accept', 'priority': 'standout', 'valueBasis': 'experience',
                'reason': 'Delightful playable browser toy.', 'topic': 'Creative Coding',
                'entity': 'Pixel Aquarium', 'concept': 'Interactive browser aquarium toy',
                'finding': 'Interactive pixel fish respond to ripples and chimes.',
                'readerQuestion': 'What makes a cozy browser toy fun?',
                'quote': 'A tiny browser pixel aquarium where fish react to mouse ripples',
            }, playful_text),
        }
        fake_batch_id = 'batch-333333333333333333333333'
        fake_batch = {
            'id': fake_batch_id, 'createdAt': '2026-12-02T00:00:00+00:00',
            'project': str(self.root), 'cacheScope': scope, 'limit': 4, 'mode': 'auto',
            'sessions': [], 'poolOwner': fake_batch_id, 'warnings': [],
            'materials': dry_mats,
            # Zero user session understanding: fun hands-on builds still generate!
            'understanding': {'version': 'u0', 'items': []},
            'past': [], 'supply': {},
        }
        (self.store.directory / 'batches').mkdir(parents=True, exist_ok=True)
        write_json(self.store.directory / 'batches' / f'{fake_batch_id}.json', fake_batch)
        fake_corpus = SimpleNamespace(cached=lambda: {'items': [playful_mat]})
        with patch.object(self.store, 'prepare', return_value=fake_batch), \
             patch('tide.recommendation.generation.skill_generation.build_discovery_store', return_value=fake_corpus):
            parts = prepare_batches(self.store, {'id': 'j-fun', 'createdAt': now, 'request': request}, scope, [4])
        self.assertEqual([p['mode'] for p in parts], ['auto', 'tasks'])
        # The playful internet find is placed first ahead of dry systems papers.
        self.assertEqual(parts[1]['materials'][0]['id'], 'fun-web-1')
        env = json.loads((self.store.directory / 'batches' / f"{parts[1]['id']}.json").read_text(encoding='utf-8'))
        self.assertEqual(env['materials'][0]['id'], 'fun-web-1')


if __name__ == '__main__':
    unittest.main()
