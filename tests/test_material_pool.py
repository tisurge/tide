"""Sampling, leases and explicit rejection semantics across independent workers."""
import tempfile
import unittest
from pathlib import Path
from tide.recommendation.generation.material_pool import MaterialPool, interest_terms, relevance

def material(i, **extra):
    return {'id':str(i),'title':'Concurrency '+str(i),'text':'A concrete explanation of worker scheduling '+str(i),
            'url':'https://example.org/'+str(i),'source':str(i%3),**extra}

class MaterialPoolTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.pool=MaterialPool(Path(tmp.name));self.items=[material(i) for i in range(30)]
    def take(self,owner='one',context=(),items=None,limit=5):
        return self.pool.take(self.items if items is None else items,[],context,owner,limit)
    def test_workers_take_disjoint_bounded_subsets(self):
        a=self.take();b=self.take('two')
        self.assertEqual((len(a),len(b)),(5,5))
        self.assertFalse({x['id'] for x in a}&{x['id'] for x in b})
    def test_richer_excerpt_cannot_steal_a_lease_or_recycle_a_used_article(self):
        original = self.take(limit=1)
        enriched = [{**original[0], 'text': original[0]['text'] + ' Full article body.'}]
        self.assertEqual(self.take('two', items=enriched), [])
        self.pool.finish(original, 'one', used=[original[0]['id']])
        self.assertEqual(self.take('two', items=enriched), [])

    def test_failure_releases_without_rejecting(self):
        a=self.take();self.pool.finish(a,'one',failed=True)
        self.assertEqual({x['id'] for x in a},{x['id'] for x in self.take('two',items=a)})
    def test_unused_is_retained_but_fresh_items_are_preferred(self):
        a=self.take();self.pool.finish(a,'one')
        b=self.take('two');self.assertFalse({x['id'] for x in a}&{x['id'] for x in b})
        c=self.take('three',items=a);self.assertEqual(len(c),5)
    def test_unavailable_evidence_is_reserved_again_only_after_the_fetch_retry(self):
        args = (self.items[:1], [], [], 'one', 1)
        selected = self.pool.take(*args, now=100)
        self.pool.finish(selected, 'one', rejected=[{'id': '0', 'reason': 'insufficient'}], retry_at={'0': 160})
        self.assertEqual(self.pool.take(*args, now=159), [])
        self.assertEqual([m['id'] for m in self.pool.take(*args, now=160)], ['0'])

    def test_rejection_is_content_scoped_and_used_wins_over_rejection(self):
        a=self.take(limit=2);self.pool.finish(a,'one',used=[a[0]['id']],rejected=[{'id':x['id'],'reason':'promotion'} for x in a])
        self.assertEqual(self.take('two',items=a),[])
        changed={**a[1],'text':a[1]['text']+' New evidence.'}
        self.assertEqual(len(self.take('three',items=[changed])),1)
    def test_unrelated_can_be_reconsidered_after_context_changes(self):
        context=[{'title':'A','understanding':{}}];a=self.take(context=context,limit=1)
        self.pool.finish(a,'one',rejected=[{'id':a[0]['id'],'reason':'unrelated'}])
        self.assertEqual(self.take('two',context=context,items=a),[])
        self.assertEqual(len(self.take('three',context=[{'title':'B'}],items=a)),1)
    def test_changed_id_tracking_url_and_unknown_verdict_cannot_duplicate_or_poison(self):
        a=self.take(limit=1);copy={**a[0],'id':'other','url':a[0]['url']+'?utm_source=elsewhere'}
        self.assertEqual(self.take('two',items=[copy]),[])
        self.pool.finish(a,'one',rejected=[{'id':'unknown','reason':'promotion'}])
        self.assertEqual(len(self.take('three',items=[copy])),1)

    def test_bilingual_aliases_have_equal_weight_without_double_counting(self):
        context=[{'subject':'模型推理性能优化', 'keywords':['模型推理 model inference','性能优化 performance optimization']}]
        interests=interest_terms(context)
        zh=material(1,title='模型推理性能优化',text='模型推理性能优化')
        en=material(2,title='Model inference performance optimization',text='Model inference performance optimization')
        both=material(3,title=zh['title']+' '+en['title'],text=zh['text']+' '+en['text'])
        self.assertEqual(relevance(zh,interests),relevance(en,interests))
        self.assertEqual(relevance(both,interests),relevance(en,interests))

    def test_catalog_specialist_is_not_automatically_relevant(self):
        items=[material(1,title='Database storage',text='Database storage',scope='connection'),
               material(2,title='Bird photography',text='Bird photography')]
        self.assertEqual(self.take(items=items,context=[{'keywords':['bird photography']}],limit=1)[0]['id'],'2')

    def test_same_language_publisher_cannot_monopolize_the_sample(self):
        context=[{'keywords':['模型推理性能优化']}]
        items=[material(i,title='模型推理性能优化',text='模型推理性能优化',source='Publisher '+str(i),
                        url=f'https://blog.example.org/{i}',scope='connection') for i in range(10)]
        items += [material(i,title='Model inference performance optimization',text='Model inference performance optimization',
                           source='Other',url=f'https://publisher{i}.org/post') for i in range(10,20)]
        selected=self.take(items=items,context=context,limit=8)
        # Same publisher with different display names still counts as one.
        self.assertLessEqual(sum('example.org' in m['url'] for m in selected),3)
        self.assertEqual(len(selected),8)
        self.assertEqual(selected[0]['id'],'0')

    def test_other_workers_and_recent_stock_also_count_for_publisher_fatigue(self):
        items=[material(1,url='https://one.org/a'),material(2,url='https://one.org/b'),material(3,url='https://two.org/a')]
        self.assertEqual(self.take(items=items,limit=1)[0]['id'],'1')
        self.assertEqual(self.take(owner='two',items=items,limit=1)[0]['id'],'3')
        with tempfile.TemporaryDirectory() as tmp:
            selected=MaterialPool(Path(tmp)).take(items,[{'externalReferences':[items[0]]}],[], 'three',1)
        self.assertEqual(selected[0]['id'],'3')

    def test_single_publisher_still_fills_the_request(self):
        selected=self.take(limit=20)
        self.assertEqual(len(selected),20)

    def test_paper_saturation_leaves_slots_for_non_paper_and_subscription_sources(self):
        from tide.sources.source_identity import is_paper_item
        context = [{'keywords': ['agent workflow']}]
        papers = [
            material(i, title='Agent workflow benchmark '+str(i), text='Agent workflow benchmark '+str(i),
                     url=f'https://arxiv.org/abs/2601.0000{i}' if i % 2 == 0 else f'https://huggingface.co/papers/2601.0000{i}',
                     source='arXiv' if i % 2 == 0 else 'Hugging Face Papers', supplySource='arxiv' if i % 2 == 0 else 'hf')
            for i in range(8)
        ]
        others = [
            material(20, title='Agent workflow CLI', text='Agent workflow CLI', url='https://github.com/acme/agent-cli', source='GitHub', supplySource='github'),
            material(21, title='Agent workflow thread', text='Agent workflow thread', url='https://news.ycombinator.com/item?id=77', source='Hacker News', supplySource='hn'),
            material(22, title='Agent workflow notes', text='Agent workflow notes', url='https://www.infoq.cn/article/agent-workflow', source='InfoQ', discoveryMethods=['subscription']),
        ]
        selected = self.take(items=[*papers, *others], context=context, limit=5)
        self.assertEqual(len(selected), 5)
        self.assertLessEqual(sum(is_paper_item(m) for m in selected), 2)
        self.assertTrue(any(m.get('discoveryMethods') == ['subscription'] for m in selected))

    def test_large_batch_paper_cap_prevents_paper_flood_when_non_paper_sparse(self):
        from tide.sources.source_identity import is_paper_item
        context = [{'keywords': ['agent workflow']}]
        papers = [
            material(i, title='Agent workflow paper ' + str(i), text='Agent workflow paper ' + str(i),
                     url=f'https://arxiv.org/abs/2602.{10000 + i}', source='arXiv', supplySource='arxiv')
            for i in range(20)
        ]
        others = [
            material(101, title='Agent workflow repo', text='Agent workflow repo', url='https://github.com/acme/repo', source='GitHub', supplySource='github'),
            material(102, title='Agent workflow post', text='Agent workflow post', url='https://news.ycombinator.com/item?id=99', source='Hacker News', supplySource='hn'),
            material(103, title='Agent workflow feed', text='Agent workflow feed', url='https://blog.example.com/post', source='Blog', discoveryMethods=['subscription']),
        ]
        selected = self.take(items=[*papers, *others], context=context, limit=24)
        paper_count = sum(is_paper_item(m) for m in selected)
        self.assertLessEqual(paper_count, 8)
        self.assertEqual(len(selected), paper_count + 3)

    def test_saturated_ready_topics_skipped_and_leased_across_concurrent_shards(self):
        import time as _time
        now = _time.time()
        past = [
            {'id': f'card-{i}', 'cacheScope': 'scope-a', 'language': 'en', 'validUntil': now + 3600,
             'editorialReview': {'topic': 'AI coding agents', 'concept': f'c-{i}'},
             'externalReferences': [{'url': f'https://old{i}.example.org/post'}]}
            for i in range(2)
        ]
        items = [
            {**material(1, url='https://pub1.example.org/a'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'AI coding agents', 'concept': 'new-agent-1', 'priority': 'standout'}},
            {**material(2, url='https://pub2.example.org/b'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'SQLite WAL tuning', 'concept': 'wal-1', 'priority': 'useful'}},
            {**material(3, url='https://pub3.example.org/c'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'SQLite WAL tuning', 'concept': 'wal-2', 'priority': 'useful'}},
            {**material(4, url='https://pub4.example.org/d'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'SQLite WAL tuning', 'concept': 'wal-3', 'priority': 'useful'}},
            {**material(5, url='https://pub5.example.org/e'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'Rust async runtime', 'concept': 'rust-1', 'priority': 'useful'}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            pool = MaterialPool(Path(tmp))
            shard1 = pool.take(items, past, [], 'shard-1', 3, cache_scope='scope-a', target_language='en')
            # Saturated topic 'AI coding agents' is skipped; 'Rust async runtime' beats a 3rd 'SQLite WAL tuning' item.
            self.assertEqual(set(m['id'] for m in shard1), {'2', '3', '5'})
            # A second concurrent shard sees shard-1's 2 active leases and skips the 3rd 'SQLite WAL tuning' item.
            shard2 = pool.take(items, past, [], 'shard-2', 3, cache_scope='scope-a', target_language='en')
            self.assertEqual(shard2, [])
            # Explicit topic requests bypass the stock topic cap cleanly.
            explicit = pool.take(items, past, [], 'explicit-1', 3, explicit_topic=True, cache_scope='scope-a', target_language='en')
            self.assertIn('1', [m['id'] for m in explicit])

    def test_topic_family_caps_near_duplicate_variants_and_spreads_delivery(self):
        import time as _time
        from tide.recommendation.rules.diversity import (
            TOPIC_FAMILY_CAP, topic_family, saturated_topic_families, spread_cards,
        )
        now = _time.time()
        # Near-duplicate sub-topics collapse to shared coarse families.
        for label in ('AI Agents', 'AI Agent Operations', 'Agent Evaluation', 'Agent Safety',
                      'Coding Agents', 'GUI Agent Evaluation', 'Office Agents'):
            self.assertEqual(topic_family(label), 'agent')
        for label in ('Transformer Architecture', 'Transformer Attention',
                      'Transformer Scaling Laws', 'Transformer Debugging'):
            self.assertEqual(topic_family(label), 'transformer')
        self.assertEqual(topic_family('Browser Privacy'), 'browser privacy')

        # 5 distinct Agent sub-topics saturate the 'agent' family even when no exact topic reaches cap=2.
        agent_subtopics = ['AI Agents', 'Agent Safety', 'Coding Agents', 'Office Agents', 'GUI Agent Evaluation']
        past = [
            {'id': f'agent-{i}', 'cacheScope': 'scope-fam', 'language': 'zh-CN', 'validUntil': now + 3600,
             'editorialReview': {'topic': sub, 'concept': f'c-{i}'},
             'externalReferences': [{'url': f'https://old-fam-{i}.example.org/post'}]}
            for i, sub in enumerate(agent_subtopics)
        ]
        self.assertEqual(len(past), TOPIC_FAMILY_CAP)
        self.assertIn('agent', saturated_topic_families(past, cache_scope='scope-fam', language='zh-CN'))

        items = [
            {**material(10, url='https://pub10.example.org/a'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'Web Agent Evaluation', 'concept': 'web-agent', 'priority': 'standout'}},
            {**material(11, url='https://pub11.example.org/b'), 'discoveryMethods': ['search'],
             'materialQuality': {'verdict': 'accept', 'topic': 'Browser Privacy', 'concept': 'bp-1', 'priority': 'useful'}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            pool = MaterialPool(Path(tmp))
            picked = pool.take(items, past, [], 'shard-fam', 2, cache_scope='scope-fam', target_language='zh-CN')
            self.assertEqual([m['id'] for m in picked], ['11'])

        # Delivery spreading interleaves distinct topic families ahead of near-duplicate Agent sub-topics.
        cards = [
            {'id': 'a1', 'editorialReview': {'topic': 'AI Agents', 'priority': 'useful'}, 'externalReferences': [{'url': 'https://a1.example.org/1'}]},
            {'id': 'a2', 'editorialReview': {'topic': 'Agent Safety', 'priority': 'useful'}, 'externalReferences': [{'url': 'https://a2.example.org/2'}]},
            {'id': 'a3', 'editorialReview': {'topic': 'Coding Agents', 'priority': 'useful'}, 'externalReferences': [{'url': 'https://a3.example.org/3'}]},
            {'id': 'b1', 'editorialReview': {'topic': 'Browser Privacy', 'priority': 'useful'}, 'externalReferences': [{'url': 'https://b1.example.org/4'}]},
            {'id': 'c1', 'editorialReview': {'topic': 'Robot Actuators', 'priority': 'useful'}, 'externalReferences': [{'url': 'https://c1.example.org/5'}]},
        ]
        ordered = spread_cards(cards)
        self.assertEqual([c['id'] for c in ordered[:3]], ['a1', 'b1', 'c1'])

    def test_paper_heavy_ready_stock_prioritizes_non_paper_sources_and_ignores_retired_generation(self):
        import time as _time
        from tide.sources.source_identity import is_paper_item
        now = _time.time()
        context = [{'keywords': ['inference engine']}]
        # 4 of 10 fresh ready cards (40% >= 32%) are papers -> paper_cap drops to 0 while non-papers exist.
        fresh_past = [
            {'id': f'p-{i}', 'validUntil': now + 3600, 'externalReferences': [{'url': f'https://arxiv.org/abs/2603.{10000 + i}'}]}
            for i in range(4)
        ] + [
            {'id': f'b-{i}', 'validUntil': now + 3600, 'externalReferences': [{'url': f'https://eng{i}.example.org/post'}]}
            for i in range(6)
        ]
        papers = [
            material(i, title='Inference engine paper ' + str(i), text='Inference engine paper ' + str(i),
                     url=f'https://arxiv.org/abs/2604.{20000 + i}', source='arXiv', supplySource='arxiv')
            for i in range(4)
        ]
        blogs = [
            material(10 + i, title='Inference engine blog ' + str(i), text='Inference engine blog ' + str(i),
                     url=f'https://blog{i}.example.com/inference', source=f'Blog {i}', supplySource='web')
            for i in range(3)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            selected = MaterialPool(Path(tmp)).take([*papers, *blogs], fresh_past, context, 'w1', 3, now=now)
        self.assertEqual(len(selected), 3)
        self.assertEqual(sum(is_paper_item(m) for m in selected), 0)

    def test_paper_heavy_ratio_is_scoped_by_cache_scope_and_target_language(self):
        import time as _time
        from tide.sources.source_identity import is_paper_item
        now = _time.time()
        context = [{'keywords': ['inference engine']}]
        # Project B (scope-b, en) has 6 fresh English paper cards (100% papers!).
        other_project_past = [
            {'id': f'pb-{i}', 'cacheScope': 'scope-b', 'language': 'en', 'validUntil': now + 3600,
             'externalReferences': [{'url': f'https://arxiv.org/abs/2605.{10000 + i}'}]}
            for i in range(6)
        ]
        papers = [
            material(i, title='Inference engine paper ' + str(i), text='Inference engine paper ' + str(i),
                     url=f'https://arxiv.org/abs/2606.{30000 + i}', source='arXiv', supplySource='arxiv')
            for i in range(3)
        ]
        blogs = [
            material(10 + i, title='Inference engine blog ' + str(i), text='Inference engine blog ' + str(i),
                     url=f'https://engblog{i}.example.com/post', source=f'Blog {i}', supplySource='web')
            for i in range(2)
        ]
        # Project A (scope-a, zh-CN) must NOT have its paper slots suppressed by Project B's English papers.
        with tempfile.TemporaryDirectory() as tmp:
            selected_a = MaterialPool(Path(tmp)).take(
                [*papers, *blogs], other_project_past, context, 'w-a', 3, now=now,
                cache_scope='scope-a', target_language='zh-CN',
            )
        self.assertEqual(len(selected_a), 3)
        self.assertEqual(sum(is_paper_item(m) for m in selected_a), 1)
        # Same scope-b + en DOES see the 100% paper ratio and suppresses papers cleanly.
        with tempfile.TemporaryDirectory() as tmp:
            selected_b = MaterialPool(Path(tmp)).take(
                [*papers, *blogs], other_project_past, context, 'w-b', 2, now=now,
                cache_scope='scope-b', target_language='en',
            )
        self.assertEqual(len(selected_b), 2)
        self.assertEqual(sum(is_paper_item(m) for m in selected_b), 0)



