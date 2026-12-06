import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.core.providers import ModelClient
from tide.core.settings import DEFAULTS, validate_settings, read_json
from tide.sources.social_discovery import OpenDiscoveryStore
from tide.sources.search_policy import tasks, prompt, filter_results, worker_slot

class SearchPolicyTests(unittest.TestCase):
    def test_keyword_api_can_use_public_bilingual_terms_with_a_chinese_plan(self):
        from tide.sources.social_discovery import connection_terms, QueryGuard
        profile = {'searchPlan': {'domain': '边缘计算', 'topic': '离线推理'},
                   'keywords': ['内部代号 SecretWidget', '离线推理 offline inference']}
        guard = QueryGuard(names=['SecretWidget'])
        self.assertEqual(connection_terms([profile], guard=guard)[0][0], '边缘计算 离线推理')
        self.assertEqual(connection_terms([profile], guard=guard, latin_required=True),
                         [('offline inference', ['offline inference'])])

    def test_open_search_rotates_domains_without_turning_exposure_into_interest(self):
        from tide.sources.search_policy import EXPLORATION_AREAS
        for previous in ('Antarctic ice cores', 'game rendering internals'):
            covered=set()
            for round in range(12):
                plan=tasks({'mode':'open','round':round,'recentSubjects':[previous]*60})
                self.assertEqual(sum(t['limit'] for t in plan),12)
                areas=[a for t in plan for a in t['explorationAreas']]
                self.assertEqual(len(set(areas)),12)
                covered.update(plan[-1]['explorationAreas'])
                self.assertNotIn(previous,areas)
            self.assertEqual(covered,set(EXPLORATION_AREAS))
        self.assertNotIn('explorationAreas',tasks(['LLM routing'])[0])

    def test_open_policy_upgrade_refreshes_directions_and_retains_unused_evidence(self):
        from tide.core.settings import write_json
        from tide.sources.search_policy import VERSION, TECH_SCOPE_POLICY_VERSION
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);calls=[]
            def search(request):
                calls.append(request)
                return {'searchCount':1,'queries':['fresh tech topic'],'results':[
                    {'url':'https://example.org/new','title':'New inference engine','snippet':'A supported engineering account with substantial benchmark evidence worth reading.'}]}
            store=OpenDiscoveryStore(path,search,clock=lambda:100000)
            old={'id':'old','title':'Prior urban study','url':'https://example.org/old',
                 'fetchedAt':'1970-01-02T03:46:39+00:00'}
            # Pre-tech-scope caches (< TECH_SCOPE_POLICY_VERSION) must never leak via cached() or survive upgrade.
            write_json(store.path,{'checkedAt':99999,'ttl':86400,'policyVersion':TECH_SCOPE_POLICY_VERSION-1,'items':[old]})
            self.assertEqual(store.cached()['items'],[])
            result=store.load()
            self.assertEqual(len(calls),1)
            self.assertNotIn('old',[m['id'] for m in result['items']])
            self.assertEqual(result['items'][0]['scope'],'open-tech')
            self.assertEqual(result['policyVersion'],VERSION)
            store.load();self.assertEqual(len(calls),1)
            # Subsequent policy upgrades within the tech-scoped epoch retain unused recent evidence.
            with patch('tide.sources.search_policy.VERSION', VERSION + 1):
                upgraded = store.load()
            self.assertEqual(len(calls), 2)
            self.assertIn(result['items'][0]['id'], [m['id'] for m in upgraded['items']])
            self.assertEqual(upgraded['policyVersion'], VERSION + 1)

    def test_free_exploration_retired_and_open_discovery_is_strictly_tech_scoped(self):
        from tide.sources.search_policy import EXPLORATION_AREAS
        from tide.sources.social_discovery import TOPICS
        from tide.sources.material_quality import tech_scoped_material, screen, EDITORIAL_SCOPE, VERSION as MQ_VER
        from tide.core.reading_policy import VERSION as TASTE_VER
        from tide.recommendation.generation.skill_generation import _generation_schema
        from tide.recommendation.reading.card_presentation import card_type_label, card_view_tags

        joined_areas = ' '.join(EXPLORATION_AREAS).lower()
        joined_topics = ' '.join(TOPICS).lower()
        self.assertIn('playable indie web games', joined_areas)
        self.assertIn('interactive explainers', joined_areas)
        self.assertIn('creative coding', joined_areas)
        for banned in ('archaeology', 'food', 'cities', 'nature', 'wildlife', 'built environment'):
            self.assertNotIn(banned, joined_areas)
            self.assertNotIn(banned, joined_topics)
        open_prompt = prompt(tasks({'mode': 'open', 'round': 0})[-1])
        self.assertIn('AI, technology', open_prompt)
        self.assertIn('urban planning', open_prompt)

        # Generation schema no longer offers the legacy exploration direction.
        direction_enum = _generation_schema('zh-CN')['properties']['candidates']['items']['properties']['direction']['enum']
        self.assertNotIn('自由探索', direction_enum)
        self.assertEqual(direction_enum, ['继续深挖', '连接新发现'])

        # Presentation layer never renders legacy exploration / Discovery labels.
        legacy = {'id': 'old-1', 'title': 'Legacy card', 'direction': '自由探索', 'recommendationIntent': 'explore', 'externalReferences': []}
        self.assertEqual(card_type_label(legacy, 'zh-CN'), '延伸阅读')
        self.assertEqual(card_type_label(legacy, 'en'), 'Reading')
        self.assertNotIn('recommendationIntent', card_view_tags(legacy))

        # open-tech items receive AI/technology selectionScope during quality review.
        open_item = {'id': 'ot-1', 'url': 'https://example.org/ai-kernel', 'title': 'FlashAttention-4 kernel',
                     'text': 'Measured 1.8x throughput gain in FP8 kernel scheduling on Hopper GPUs with deterministic reduction.',
                     'discoveryMethods': ['search'], 'scope': 'open-tech'}
        self.assertTrue(tech_scoped_material(open_item))
        seen_prompts = []
        def fake_model(p, schema, stage='material-quality'):
            seen_prompts.append(p)
            return ({'reviews': [{
                'url': open_item['url'], 'verdict': 'accept', 'priority': 'useful', 'valueBasis': 'discovery',
                'reason': 'Concrete GPU kernel speedup.', 'topic': 'GPU kernels', 'entity': 'FlashAttention-4',
                'concept': 'FP8 scheduling', 'finding': 'FP8 scheduling yields 1.8x throughput on Hopper.',
                'readerQuestion': 'How does FP8 scheduling speed up attention?',
                'quote': 'Measured 1.8x throughput gain in FP8 kernel scheduling on Hopper GPUs',
            }]}, 'mock')
        with tempfile.TemporaryDirectory() as tmp:
            ready, _ = screen([open_item], fake_model, Path(tmp))
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]['materialQuality']['editorialScope'], EDITORIAL_SCOPE)
        self.assertEqual(ready[0]['materialQuality']['version'], MQ_VER)
        self.assertEqual(ready[0]['materialQuality']['tasteVersion'], TASTE_VER)
        self.assertIn('"selectionScope": "AI and technology reporting"', seen_prompts[0])

    def test_all_public_topics_reach_each_distinct_source_lane(self):
        queries=['topic '+str(i) for i in range(6)]
        plan=tasks(queries)
        self.assertEqual(len(plan),6)
        for lane in ('x','reddit','web'):
            self.assertCountEqual([q for task in plan if task['channel']==lane for q in task['queries']],queries)
        self.assertEqual(sum(t['limit'] for t in plan),18)
        self.assertEqual(tasks(['site:github.com agents'])[0]['channel'],'web')
        self.assertEqual(tasks(['site:x.com agents'])[0]['channel'],'x')

    def test_search_only_english_instructions_with_bounded_open_plan(self):
        plan=tasks({'mode':'open','recentSubjects':['optics']})
        self.assertEqual(sum(t['limit'] for t in plan),12)
        for task in plan:
            text=prompt(task)
            self.assertIn('Start immediately',text)
            self.assertIn('qualify worthwhile reading',text)
            self.assertIn('Do not retry',text)
            self.assertTrue(text.isascii())

    def test_source_lane_and_direct_collection_filter(self):
        rows=[{'url':u} for u in ['https://github.com/a/b','https://x.com/a/status/1',
                                 'https://reddit.com/r/a/comments/abc','https://author.example/post']]
        for lane in ('x','reddit','blog'):
            kept,skipped=filter_results(rows,lane)
            self.assertEqual(len(kept),1)
            self.assertEqual(skipped,3)

    def test_targeted_web_keeps_original_sources_without_extra_search_budget(self):
        task=next(t for t in tasks(['model routing']) if t['channel']=='web')
        text=prompt(task)
        self.assertNotIn('do not spend searches on them',text)
        self.assertNotIn('directCollectionHosts',text)
        urls=['https://github.com/org/repo', 'https://arxiv.org/abs/2601.12345',
              'https://author.example/post', 'https://reddit.com/r/ml/comments/abc']
        kept,_=filter_results([{'url':u} for u in urls],'web')
        self.assertEqual([r['url'] for r in kept], urls[:3])
        self.assertEqual(sum(t['limit'] for t in tasks(['model routing'])),3)

    def test_parallel_partial_failure_preserves_success_and_cache_only_completed(self):
        barrier=threading.Barrier(3)
        def fake(client,text,schema,search=False,seconds=None):
            self.assertEqual(seconds,120)
            barrier.wait(timeout=5)
            task=json.loads(text.split('\n')[-1])
            if task['channel']=='x':raise RuntimeError('source unavailable')
            return {'results':[], 'quality':{'reviews':[]}, 'queries':task['queries'], 'searchCount':1},'cheap',{}
        with tempfile.TemporaryDirectory() as tmp, patch.object(ModelClient,'_codex',fake):
            client=ModelClient(DEFAULTS)
            store=OpenDiscoveryStore(Path(tmp),client.search_public)
            store.search_connection_items(['one','two','three'])
            data=read_json(Path(tmp)/'targeted-discoveries.json',{})
            self.assertEqual(len(data['workers']),3)
            self.assertEqual(store.query_status(['one','two','three'])['misses'],['one','two','three'])
            self.assertEqual(data['workers'][0]['status'],'failed')

    def test_shared_slots_limit_capacity_and_release(self):
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                for _ in range(6):stack.enter_context(worker_slot(threading.Event(),tmp))
                with self.assertRaisesRegex(RuntimeError,'capacity'):
                    with worker_slot(threading.Event(),tmp,timeout=0):pass
            with worker_slot(threading.Event(),tmp,timeout=0):pass

    def test_config_limits(self):
        for value in (0,7,True,'3'):
            with self.assertRaises(ValueError):validate_settings({'searchConcurrency':value})
        self.assertEqual(validate_settings({'searchModel':'cheap','searchConcurrency':2})['searchModel'],'cheap')

    def test_previous_lane_policy_is_researched_without_losing_materials(self):
        from tide.core.settings import write_json
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);store=OpenDiscoveryStore(path,lambda _: {},clock=lambda:1000)
            write_json(path/'targeted-discoveries.json',{'policyVersion':2,
                'queryCache':{'model routing':{'query':'model routing','fetchedAt':999,'ids':['article']}}})
            self.assertEqual(store.query_status(['model routing'])['misses'],['model routing'])
            self.assertEqual(store.query_caches()[0]['model routing']['ids'],['article'])

    def test_open_web_can_select_primary_sources_with_same_query_budget(self):
        plan=tasks({'mode':'open'})
        self.assertEqual([t['channel'] for t in plan],['x','reddit','web'])
        self.assertEqual(sum(t['limit'] for t in plan),12)
        self.assertNotIn('directCollectionHosts',prompt(plan[-1]))

    def test_exhausted_pool_refreshes_after_cooldown_and_preserves_unused_sources(self):
        from tide.sources.social_discovery import CombinedDiscoveryStore
        now=[100000];calls=[]
        def searcher(request):
            calls.append(request)
            i=len(calls)
            return {'searchCount':1,'queries':['public subject'], 'results':[
                {'url':f'https://example.org/{i}','title':f'Subject {i}','snippet':'A substantial public finding with enough evidence to evaluate the reading payoff.'}]}
        with tempfile.TemporaryDirectory() as tmp:
            social=OpenDiscoveryStore(Path(tmp),searcher,clock=lambda:now[0])
            combined=CombinedDiscoveryStore(None,social)
            combined.discover_open();cooling=combined.replenish_open()
            self.assertEqual(len(calls),1)
            self.assertEqual(cooling['searchRetryAt'],now[0]+60)
            now[0]+=61
            fresh=combined.replenish_open()
            self.assertEqual(len(calls),2)
            self.assertGreater(calls[1]['round'],calls[0]['round'])
            self.assertEqual(len(fresh['items']),2)
            combined.replenish_open();self.assertEqual(len(calls),2)

    def test_overlapping_open_searches_keep_both_batches_and_newest_status(self):
        def result(label):
            return {'searchCount':1, 'queries':[label], 'results':[{'url':'https://example.org/'+label,
                    'title':label, 'snippet':'A concrete public result with a substantial excerpt about the experiment.'}]}
        with tempfile.TemporaryDirectory() as tmp:
            other = OpenDiscoveryStore(Path(tmp), lambda _: result('new'), clock=lambda:100010)
            def slow_search(_):
                other.load(refresh=True)
                return result('old')
            store = OpenDiscoveryStore(Path(tmp), slow_search, clock=lambda:100000)
            store.load(refresh=True)
            saved = json.loads(store.path.read_text())
            self.assertEqual({item['title'] for item in saved['items']}, {'old', 'new'})
            self.assertEqual((saved['checkedAt'], saved['queries']), (100010, ['new']))

    def test_search_receives_real_date_instead_of_model_guess(self):
        from datetime import datetime, timedelta, timezone
        now=datetime.now(timezone.utc)
        payload=json.loads(prompt(tasks(['model routing'])[0]).split('\n')[-1])
        self.assertEqual(payload['asOfDate'],now.date().isoformat())
        self.assertEqual(payload['recentAfter'],(now-timedelta(days=45)).date().isoformat())

    def test_unavailable_optional_lane_backs_off_without_weakening_quality(self):
        from tide.sources.search_workers import lane_due, observe_lane, _LANE_HEALTH
        client=ModelClient(DEFAULTS);task=tasks(['ocean navigation'])[0]
        with patch.dict(_LANE_HEALTH,{},clear=True):
            self.assertTrue(lane_due(client,task,100))
            for now in (100,101):observe_lane(client,task,{'status':'completed','laneMatchedCount':0},now)
            self.assertFalse(lane_due(client,task,102))
            self.assertTrue(lane_due(client,task,702))
            self.assertTrue(lane_due(client,tasks(['site:x.com ocean navigation'])[0],102))
            other=ModelClient({**DEFAULTS,'provider':'traex-cli'})
            self.assertTrue(lane_due(other,task,102))
            observe_lane(client,task,{'status':'completed','laneMatchedCount':2,'qualifiedCount':0},702)
            self.assertTrue(lane_due(client,task,703))

    def test_deferred_lane_does_not_discard_web_results_or_mark_itself_completed(self):
        from tide.sources.search_workers import _LANE_HEALTH, observe_lane
        client=ModelClient(DEFAULTS);task=tasks(['ocean navigation'])[0]
        with patch.dict(_LANE_HEALTH,{},clear=True):
            for _ in range(2):observe_lane(client,task,{'status':'completed','laneMatchedCount':0},__import__('time').time())
            def fake(client,text,schema,search=False,seconds=None):
                row=json.loads(text.split('\n')[-1]);self.assertNotEqual(row['channel'],'x')
                return {'results':[], 'quality':{'reviews':[]},'queries':row['queries'],'searchCount':1},'fixture',{}
            with patch.object(ModelClient,'_codex',fake):result=client.search_public(['ocean navigation'])
            self.assertEqual(result['workers'][0]['status'],'backoff')
            self.assertEqual(result['completedQueries'],['ocean navigation'])
            self.assertGreater(client.calls[-1]['startedAt'],0)

    def test_web_lane_acquires_contended_slots_ahead_of_social_lanes_while_preserving_report_order(self):
        executed_order = []
        def fake(client, text, schema, search=False, seconds=None):
            row = json.loads(text.split('\n')[-1])
            executed_order.append(row['channel'])
            return {'results': [], 'quality': {'reviews': []}, 'queries': row.get('queries', ['q']), 'searchCount': 1}, 'fixture', {}
        with patch.object(ModelClient, '_codex', fake):
            client = ModelClient({**DEFAULTS, 'searchConcurrency': 1})
            report = client.search_public(['model routing'])
        self.assertEqual(executed_order[0], 'web')
        self.assertEqual([w['channel'] for w in report['workers']], ['x', 'reddit', 'web'])

    def test_persistent_empty_optional_lane_backs_off_exponentially_and_web_results_still_complete_query(self):
        from tide.sources.search_workers import lane_due, observe_lane, _LANE_HEALTH
        client = ModelClient(DEFAULTS)
        task = tasks(['distributed sqlite'])[0]
        with patch.dict(_LANE_HEALTH, {}, clear=True):
            # 2 failures -> 600s, 3 failures -> 1800s, 4 failures -> 3600s
            observe_lane(client, task, {'status': 'completed', 'laneMatchedCount': 0}, 100)
            observe_lane(client, task, {'status': 'completed', 'laneMatchedCount': 0}, 101)
            self.assertFalse(lane_due(client, task, 700))
            self.assertTrue(lane_due(client, task, 702))
            observe_lane(client, task, {'status': 'completed', 'laneMatchedCount': 0}, 702)
            self.assertFalse(lane_due(client, task, 2500))
            self.assertTrue(lane_due(client, task, 2503))
            observe_lane(client, task, {'status': 'completed', 'laneMatchedCount': 0}, 2503)
            self.assertFalse(lane_due(client, task, 6100))
            self.assertTrue(lane_due(client, task, 6104))

        # When web succeeds with real results, an optional x failure does not drop the query from completedQueries.
        seen_seconds = {}
        def fake_traex(client, text, schema, search=False, seconds=None):
            row = json.loads(text.split('\n')[-1])
            seen_seconds[row['channel']] = seconds
            if row['channel'] == 'x':
                raise RuntimeError('x unreachable')
            if row['channel'] == 'web':
                return {
                    'results': [{'url': 'https://example.org/sqlite-wal', 'title': 'WAL Internals', 'snippet': 'Measured write contention.'}],
                    'quality': {'reviews': []},
                    'queries': row['queries'],
                    'searchCount': 1,
                }, 'deepseek-v4.1-flash', {}
            return {'results': [], 'quality': {'reviews': []}, 'queries': row['queries'], 'searchCount': 1}, 'deepseek-v4.1-flash', {}

        traex_client = ModelClient({**DEFAULTS, 'provider': 'traex'})
        with patch.dict(_LANE_HEALTH, {}, clear=True), patch.object(ModelClient, '_traex', fake_traex):
            report = traex_client.search_public(['distributed sqlite'])
        self.assertEqual(seen_seconds.get('x'), 45)
        self.assertEqual(seen_seconds.get('reddit'), 45)
        self.assertEqual(seen_seconds.get('web'), 90)
        self.assertEqual(report['completedQueries'], ['distributed sqlite'])

    def test_low_quality_source_detector_precision_and_zero_false_positives(self):
        from tide.sources.source_identity import (
            explicit_howto_request,
            low_quality_source_reason,
            needs_live_quality_verification,
        )

        # Unambiguous low-value sources are deterministically flagged
        self.assertEqual(
            low_quality_source_reason({'url': 'https://support.huaweicloud.com/usermanual-ma/ma_01.html', 'title': '用户指南'}),
            'vendor_manual',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://support.huaweicloud.com/usermanual-ma/ma_02.html', 'title': '模型调用'}),
            'vendor_manual',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://bbs.huaweicloud.com/blogs/445566', 'title': '华为云模型灰度部署实践'}),
            'content_farm_host',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://www.cnblogs.com/xuhe2/p/19000.html', 'title': 'Codex解决新模型无法使用/model选择的问题 - xuhe2 - 博客园'}),
            'content_farm_host',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://example.org/post', 'title': 'Codex解决新模型无法使用/model选择的问题'}),
            'trivial_troubleshooting_title',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://example.org/post', 'title': '如何评估团队消息同步是否到位：除发送量还能看哪些指标'}),
            'seo_glossary_title',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://example.org/post', 'title': '合并请求审批是什么，主要控制哪些合入风险'}),
            'seo_glossary_title',
        )
        self.assertEqual(
            low_quality_source_reason({'url': 'https://unknown-vendor.example/page', 'title': '用户指南 - 华为云'}),
            'generic_manual_title',
        )

        # High-signal engineering blogs, papers, project overviews, and mixed platforms are NOT hard-blocked
        clean_items = [
            {'url': 'https://workbuddybench.com/overview.html', 'title': 'Overview — Tencent WorkBuddy Bench'},
            {'url': 'https://blog.cloudflare.com/pingora-open-source/', 'title': 'How we built Pingora'},
            {'url': 'https://aws.amazon.com/blogs/architecture/prime-video/', 'title': 'Scaling Prime Video audio/video monitoring'},
            {'url': 'https://cloud.google.com/blog/topics/developers-practitioners/borg', 'title': 'How Borg manages fleet scheduling'},
            {'url': 'https://anthropic.com/engineering/building-effective-agents', 'title': 'Building effective agents'},
            {'url': 'https://github.blog/engineering/architecture-optimization/', 'title': 'Partitioning GitHub MySQL'},
            {'url': 'https://arxiv.org/abs/2605.15341', 'title': 'Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization'},
            {'url': 'https://zhuanlan.zhihu.com/p/123456', 'title': '深入解析 DeepSeek-V3 MLA 显存优化与算子融合实践'},
            {'url': 'https://juejin.cn/post/7345678', 'title': '我们把 Node.js 内存泄漏排查到 V8 隐藏类退化'},
            {'url': 'https://mp.weixin.qq.com/s/abcdef', 'title': '晚点独家：推理引擎重构的真实取舍'},
        ]
        for item in clean_items:
            self.assertEqual(low_quality_source_reason(item), '', f'Unexpected false positive on {item}')

        # Gray-zone items trigger live page verification + independent screening rather than hard-blocking
        self.assertTrue(needs_live_quality_verification({
            'url': 'https://newcloud.example/docs/model-call', 'title': '模型调用', 'evidenceType': 'search-snippet',
        }))
        self.assertTrue(needs_live_quality_verification({
            'url': 'https://zhuanlan.zhihu.com/p/123456', 'title': '深入解析 MLA 优化', 'evidenceType': 'search-snippet',
        }))
        self.assertFalse(needs_live_quality_verification({
            'url': 'https://simonwillison.net/2026/Nov/10/sqlite-vec/', 'title': 'Exploring SQLite vector indexing tradeoffs', 'evidenceType': 'search-snippet',
        }))
        self.assertFalse(needs_live_quality_verification({
            'url': 'https://github.com/org/repo/blob/main/docs/design.md', 'title': 'Design Notes', 'evidenceType': 'search-snippet',
        }))

        # filter_results drops junk by default on open web and keeps clean blogs
        rows = [
            {'url': 'https://support.huaweicloud.com/usermanual-ma/ma_01.html', 'title': '用户指南'},
            {'url': 'https://bbs.huaweicloud.com/blogs/445566', 'title': '华为云模型灰度部署实践'},
            {'url': 'https://example.org/seo', 'title': '合并请求审批是什么，主要控制哪些合入风险'},
            {'url': 'https://blog.cloudflare.com/pingora/', 'title': 'How we built Pingora'},
        ]
        kept, skipped = filter_results(rows, 'web')
        self.assertEqual([r['url'] for r in kept], ['https://blog.cloudflare.com/pingora/'])
        self.assertEqual(skipped, 3)

        # Explicit troubleshooting/docs userMessage opens the escape hatch
        self.assertFalse(explicit_howto_request({'userMessage': '给我推点 AI Infra 新动态'}))
        self.assertTrue(explicit_howto_request({'userMessage': 'Codex /model 选不到新模型怎么解决'}))
        self.assertTrue(explicit_howto_request({'userMessage': 'how to fix model_catalog_json error'}))

    def test_feed_inventory_excludes_cached_low_quality_source_cards_without_touching_good_cards(self):
        import time
        from tide.core.reading_policy import VERSION as EDITORIAL_VERSION
        from tide.feed.feed_inventory import inventory
        from tide.feed.skill_cache import FeedStore
        from tide.recommendation.quality.preference_policy import seal, refresh
        from tide.sources.provenance import VERSION as SOURCE_POLICY_VERSION

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = FeedStore(root / 'skill', root)
            req = {'project': 'all', 'language': 'zh-CN'}
            scope = store.scope(req)
            base_scope = store.base_scope(req)
            refresh(store, scope, [], {'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': []}}, None, req)
            now = time.time()

            def make_card(cid, title, url, ref_title):
                card = {
                    'id': cid,
                    'title': title,
                    'hook': '一段有实质内容的测试卡片描述文本，用来验证库存过滤行为是否精确。',
                    'cacheScope': scope,
                    'baseScope': base_scope,
                    'language': 'zh-CN',
                    'validUntil': now + 3600,
                    'sourcePolicyVersion': SOURCE_POLICY_VERSION,
                    'understandingVersion': 1,
                    'editorialReview': {'version': EDITORIAL_VERSION, 'priority': 'useful', 'valueBasis': 'explanation', 'topic': 'Systems', 'entity': '', 'concept': title},
                    'externalReferences': [{'url': url, 'title': ref_title, 'quote': 'verified excerpt quote text'}],
                    'presentation': {'title': title, 'body': 'body'},
                }
                seal(card, {'score': 0.8, 'blocked': False, 'reason': 'ok'})
                return card

            good = make_card('good-1', 'Pingora 替代 Nginx 的内存与延迟收益', 'https://blog.cloudflare.com/pingora/', 'How we built Pingora')
            bad_doc = make_card('bad-1', '模型白名单可以限制 API Key 范围', 'https://support.huaweicloud.com/usermanual-ma/ma_02.html', '模型调用')
            bad_seo = make_card('bad-2', '审批通过不等于没风险', 'https://unknown.example/pr', '合并请求审批是什么，主要控制哪些合入风险')

            state = store.state()
            state['cards'] = [good, bad_doc, bad_seo]
            store.save(state)
            ready = inventory(store, store.state(), scope, now, request=req)
            self.assertEqual([c['id'] for c in ready], ['good-1'])

