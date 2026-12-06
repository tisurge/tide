"""Source decisions are grounded, cached across providers, and never a bypass."""
import json
import tempfile
import unittest
from pathlib import Path
from tide.sources.material_quality import decision, search_decisions, screen, attach_to_cards


def approved_sources(evidence):
    return {'reviews':[{'url':m['url'], 'verdict':'accept', 'priority':'useful',
        'valueBasis':'industrial_lesson', 'reason':'Fixture measured a surprising failure and explains its cause.',
        'topic':m['title'], 'entity':'', 'concept':m['title'], 'finding':m['text'],
        'readerQuestion':'Which alternative failed under the constraint?', 'quote':m['text'][:100]} for m in evidence]}


class MaterialQualityTests(unittest.TestCase):
    def test_invalid_review_json_retries_once_and_still_requires_evidence(self):
        from tide.core.providers import InvalidStructuredResult
        from unittest.mock import Mock
        material = {'id':'a', 'url':'https://example.org/a', 'title':'Study',
                    'text':'The experiment measured a concrete effect on ocean circulation.'}
        invalid = InvalidStructuredResult('invalid result')
        model = Mock(side_effect=[invalid, (approved_sources([material]), 'model')])
        accepted, _ = screen([material], model, self.path)
        self.assertEqual([m['id'] for m in accepted], ['a'])
        self.assertEqual(model.call_count, 2)
        other = {**material, 'url':'https://example.org/b'}
        model = Mock(side_effect=invalid)
        with self.assertRaises(InvalidStructuredResult):
            screen([other], model, self.path)
        self.assertEqual(model.call_count, 2)
        denied = Mock(side_effect=RuntimeError('provider unavailable'))
        with self.assertRaisesRegex(RuntimeError, 'unavailable'):
            screen([other], denied, self.path)
        denied.assert_called_once()
        missing_key = Mock(side_effect=[({'items': []}, 'model'), (approved_sources([other]), 'model')])
        accepted_other, _ = screen([other], missing_key, self.path)
        self.assertEqual([m['id'] for m in accepted_other], ['a'])
        self.assertEqual(missing_key.call_count, 2)

    def test_accept_requires_concrete_finding_and_reader_question(self):
        material={'url':'https://example.org/a','title':'Study', 'text':'A surprising outcome supported by an experiment.'}
        row=approved_sources([material])['reviews'][0]
        for field in ('finding', 'readerQuestion'):
            self.assertEqual(decision({**row, field:''}, material['text'])['verdict'], 'insufficient_evidence')

    def test_recent_search_context_excludes_sessions_tasks_and_card_copy(self):
        from tide.sources.material_quality import search_request
        from tide.core.settings import write_json
        from tide.core.ledger import LedgerStore
        LedgerStore(self.path/'skill', self.path).save({'cards':[
            {'id':'idea-'+'a'*24, 'title':'Private title', 'hook':'Private hook', 'sessions':[{'text':'Private session'}],
             'externalReferences':[{'url':'https://example.org/a'}],
             'editorialReview':{'stage':'source','finding':'Public finding','readerQuestion':'Public question'}},
            {'id':'idea-'+'b'*24, 'task':{'goal':'Private project'}, 'editorialReview':{'finding':'Private task'}}]})
        request=search_request(['public query'],self.path)
        self.assertEqual(request['queries'], ['public query'])
        self.assertEqual(request['recentSelections'], [{'finding':'Public finding','readerQuestion':'Public question'}])
        self.assertNotIn('Private', json.dumps(request))

    def test_same_question_is_soft_fatigue_not_rejection_or_domain_quota(self):
        from tide.recommendation.rules.diversity import spread_cards
        def card(i, question):
            return {'id':i,'editorialReview':{'readerQuestion':question, 'priority':'useful','topic':'AI'}}
        first=card('first','Why do streaming video models lose state?')
        repeat=card('repeat','Why do streaming video models lose state?')
        complement=card('complement','When does text observation outperform screenshots?')
        ranked=spread_cards([first,repeat,complement])
        self.assertEqual([c['id'] for c in ranked], ['first','complement','repeat'])
        self.assertEqual(len(spread_cards([repeat],exposures=[first])),1)

    def test_structured_targeted_search_preserves_budget_and_recent_questions(self):
        from tide.sources.search_policy import tasks
        queries=['model routing','ancient trade']
        plain=tasks(queries)
        contextual=tasks({'mode':'targeted','queries':queries,'recentSelections':[{'readerQuestion':'A public question'}]})
        self.assertEqual([(t['queries'],t['limit']) for t in plain], [(t['queries'],t['limit']) for t in contextual])
        self.assertTrue(all(t['recentSelections'] for t in contextual))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.material={'id':'m', 'url':'https://example.org/lesson','title':'A surprising measured failure',
                       'text':'A substantial first-hand account comparing two alternatives under a real constraint.'}

    def test_search_filters_routine_detail_and_does_not_invent_evidence(self):
        source={**self.material, 'snippet':self.material['text']}
        raw=approved_sources([self.material]);raw['reviews'][0]['valueBasis']='routine_detail'
        kept,rows=search_decisions([source],raw)
        self.assertEqual(kept,[]);self.assertEqual(rows[0]['verdict'],'low_value')
        raw=approved_sources([self.material]);raw['reviews'][0]['quote']='A made-up claim absent from the source'
        kept,rows=search_decisions([source],raw)
        self.assertEqual(rows[0]['verdict'],'insufficient_evidence')
        self.assertEqual(len(kept),1)  # pending fuller evidence, never qualified
        self.assertEqual(attach_to_cards({'candidates':[{'externalReferences':[{'web_id':'m'}]}]},
            [{**self.material,'materialQuality':rows[0]}])['candidates'],[])
        raw['reviews'][0]['url']='https://invented.example/article'
        self.assertEqual(search_decisions([source],raw),([],[]))

    def test_non_search_gate_is_cached_across_agents_and_negative_decisions_persist(self):
        calls=[]
        def model(prompt,schema,stage):
            calls.append(stage);return approved_sources(json.loads(prompt.split('\n')[-1])),'codex'
        ready,_=screen([self.material],model,self.path)
        self.assertEqual(len(ready),1)
        def no_call(*a,**k):self.fail('The second agent must reuse source decisions')
        again,_=screen([self.material],no_call,self.path)
        self.assertEqual(again,ready);self.assertEqual(calls,['material-quality'])
        bad={**self.material,'id':'bad','url':'https://example.org/routine'}
        def reject(prompt,schema,stage):
            raw=approved_sources([bad]);raw['reviews'][0]['valueBasis']='routine_detail';return raw,'traex'
        self.assertEqual(screen([bad],reject,self.path)[0],[])
        self.assertEqual(screen([bad],no_call,self.path)[0],[])

    def test_qualified_search_material_needs_no_second_model_call(self):
        raw=approved_sources([self.material])
        quality=decision(raw['reviews'][0],self.material['text'])
        ready,_=screen([{**self.material,'materialQuality':quality}],lambda *a,**k:self.fail(),self.path)
        card={'externalReferences':[{'web_id':'m'}]}
        approved=attach_to_cards({'candidates':[card]},ready)['candidates']
        self.assertEqual(approved[0]['editorialReview']['stage'],'source')

    def test_incomplete_review_does_not_cache_or_accept_any_sources(self):
        ready,decisions=screen([self.material],lambda *a,**k:({'reviews':[]},'x'),self.path)
        self.assertEqual(ready,[])
        self.assertEqual(decisions,[{'id':'m','verdict':'unreviewed','retryable':True}])
        self.assertFalse((self.path/'material-quality.json').exists())

    def test_merging_feed_and_search_preserves_qualified_payoff_only_if_evidence_survives(self):
        from tide.sources.provenance import merge_materials
        quality=decision(approved_sources([self.material])['reviews'][0],self.material['text'])
        search={**self.material,'discoveryMethods':['search'],'materialQuality':quality}
        feed={**self.material,'text':self.material['text']*3,'evidenceType':'feed-body','discoveryMethods':['subscription']}
        self.assertEqual(merge_materials([search,feed])[0]['materialQuality'],quality)


    def test_cold_delivery_does_not_wait_for_unreviewed_siblings(self):
        from tide.app.application import Application
        from tide.recommendation.generation.material_pool import MaterialPool
        from types import SimpleNamespace
        from unittest.mock import patch
        app=Application(self.path)
        quality=decision(approved_sources([self.material])['reviews'][0],self.material['text'])
        ready={**self.material,'discoveryMethods':['search'],'materialQuality':quality}
        pending={**self.material,'id':'pending','url':'https://example.org/pending','discoveryMethods':['search']}
        corpus=SimpleNamespace(cached=lambda:{'items':[ready,pending]},discover_open=lambda:{'items':[]})
        def no_call(*a,**k):self.fail('Already-qualified sources must not wait for another review')
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            batch=app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus,
                reserve_inputs=True,analysis_model=no_call,intent={'_prioritizeSearch':True})
        self.assertEqual([m['id'] for m in batch['materials']],['m'])
        self.assertEqual(batch['supply']['deferred'],1)
        # Deferred is neither rejected nor held by an abandoned lease.
        later=MaterialPool(self.path).take([pending],[],[],'next',8)
        self.assertEqual([m['id'] for m in later],['pending'])

    def test_public_fetch_can_ground_search_decision_without_rechecking_with_model(self):
        row=approved_sources([self.material])['reviews'][0]
        quality=decision(row,'Short tool event summary with no supporting quote.')
        self.assertTrue(quality['pendingEvidence'])
        ready,_=screen([{**self.material,'materialQuality':quality}],lambda *a,**k:self.fail(),self.path)
        self.assertEqual(len(ready),1)
        self.assertFalse(ready[0]['materialQuality']['pendingEvidence'])

    def test_bad_search_row_does_not_discard_verified_siblings(self):
        source={**self.material,'snippet':self.material['text']}
        valid=approved_sources([self.material])['reviews'][0]
        rows=[{**valid,'url':'https://invented.example/'}, {**valid,'verdict':'unknown'},
              {**valid,'url':self.material['url']+'?utm_source=search'},valid]
        kept,decisions=search_decisions([source],{'reviews':rows})
        self.assertEqual(len(kept),1)
        self.assertEqual(kept[0]['url'],source['url'])
        self.assertEqual(len(decisions),1)

    def test_partial_review_keeps_verified_siblings_and_missing_entries_retryable(self):
        other={**self.material,'id':'other','url':'https://example.org/other'}
        raw=approved_sources([self.material])
        raw['reviews'][0]['url']+='?utm_source=search'
        ready,decisions=screen([self.material,other],lambda *a,**k:(raw,'x'),self.path)
        self.assertEqual([m['id'] for m in ready],['m'])
        self.assertEqual(decisions[-1],{'id':'other','verdict':'unreviewed','retryable':True})
        calls=[]
        def finish(prompt,schema,stage):
            inputs=json.loads(prompt.split('\n')[-1]);calls.extend(m['url'] for m in inputs)
            return approved_sources(inputs),'x'
        ready,_=screen([self.material,other],finish,self.path)
        self.assertEqual(len(ready),2)
        self.assertEqual(calls,[other['url']])

    def test_large_review_is_bounded_and_one_timeout_preserves_other_groups(self):
        from tide.core.providers import CallTimeout
        from threading import Barrier
        sources=[{**self.material,'id':str(i),'url':f'https://example.org/{i}'} for i in range(24)]
        barrier=Barrier(3);sizes=[]
        def model(prompt,schema,stage):
            evidence=json.loads(prompt.split('\n')[-1]);sizes.append(len(evidence))
            barrier.wait(timeout=5)
            if evidence[0]['url'].endswith('/8'):raise CallTimeout('fixture timeout')
            return approved_sources(evidence),'fixture'
        ready,decisions=screen(sources,model,self.path)
        self.assertEqual(sizes,[8,8,8]);self.assertEqual(len(ready),16)
        self.assertEqual(sum(r['verdict']=='unreviewed' for r in decisions),8)
        def retry(prompt,schema,stage):
            evidence=json.loads(prompt.split('\n')[-1]);self.assertEqual(len(evidence),8)
            return approved_sources(evidence),'other-agent'
        self.assertEqual(len(screen(sources,retry,self.path)[0]),24)

    def test_total_transport_failure_is_not_reported_as_low_quality(self):
        from tide.core.providers import CallTimeout
        def fail(*a,**kw):raise CallTimeout('fixture timeout')
        with self.assertRaises(CallTimeout):screen([self.material],fail,self.path)
        self.assertFalse((self.path/'material-quality.json').exists())

    def test_exhausted_cached_selection_renews_supply_without_rejecting_unused_material(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        from unittest.mock import patch
        app=Application(self.path);calls=[]
        spent={**self.material,'discoveryMethods':['search']}
        new={**spent,'id':'new','url':'https://example.org/new'}
        def replenish():calls.append(True);return {'items':[new]}
        corpus=SimpleNamespace(load=lambda:{'items':[spent]},cached=lambda:{'items':[spent]},discover_open=lambda:{'items':[]},
                               replenish_open=replenish)
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            batch=app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus,
                                   exclude_material_ids=['m'])
        self.assertEqual([m['id'] for m in batch['materials']],['new'])
        self.assertEqual(calls,[True])

    def test_explicit_topic_does_not_expand_to_unrelated_public_supply(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        app=Application(self.path)
        corpus=SimpleNamespace(load=lambda:{'items':[]},cached=lambda:{'items':[]},discover_open=lambda:{'items':[]},
                               replenish_open=lambda:self.fail('Hard topic must not trigger unrelated expansion'))
        app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus,
                         intent={'topics':['bird navigation']})

    def test_empty_supply_retains_search_cooldown_for_detached_recovery(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        app=Application(self.path)
        corpus=SimpleNamespace(load=lambda:{'items':[]},cached=lambda:{'items':[]},
            discover_open=lambda:{'items':[]},
            replenish_open=lambda:{'items':[], 'searchRetryAt':12345})
        batch=app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus)
        self.assertEqual(batch['supply']['searchRetryAt'],12345)

    def test_subscription_leftovers_do_not_block_new_search_supply(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        from unittest.mock import patch
        app=Application(self.path);calls=[]
        feed={**self.material,'discoveryMethods':['subscription']}
        new={**self.material,'id':'new','url':'https://example.org/new','discoveryMethods':['search']}
        def replenish():calls.append(True);return {'items':[new]}
        corpus=SimpleNamespace(load=lambda:{'items':[feed]},cached=lambda:{'items':[feed]},
                               discover_open=lambda:{'items':[]},replenish_open=replenish)
        with patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,**kw:items):
            batch=app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus)
        self.assertCountEqual([m['id'] for m in batch['materials']],['m','new'])
        self.assertEqual(calls,[True])

    def test_cached_approval_skips_new_search_and_unrelated_page_fetch(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        from unittest.mock import patch
        from tide.core.settings import write_json
        from tide.sources.material_quality import fingerprint, qualified
        app=Application(self.path)
        ready={**self.material,'discoveryMethods':['search']}
        pending={**ready,'id':'pending','url':'https://example.org/pending'}
        write_json(self.path/'material-quality.json',{
            fingerprint(ready):decision(approved_sources([ready])['reviews'][0],ready['text'])})
        def no_network(*a,**kw):self.fail('Ready evidence waited for network work')
        corpus=SimpleNamespace(cached=lambda:{'items':[ready,pending]},search_connections=no_network,discover_open=no_network)
        with patch('tide.sources.article_text.fetch_article',side_effect=no_network), \
             patch('tide.sources.article_text.ArticleStore.enrich',side_effect=lambda items,limit=12: items if limit==0 or not items else no_network()):
            batch=app.feed.prepare(self.path,history='off',external='refresh',discovery=corpus,
                reserve_inputs=True,analysis_model=no_network,intent={'_prioritizeSearch':True,'currentContext':'ocean navigation'})
        self.assertEqual([m['id'] for m in batch['materials']],['m'])
        self.assertTrue(qualified(batch['materials'][0]))

    def test_unchanged_insufficient_search_snippet_is_not_rescreened_until_enriched(self):
        from tide.sources.social_discovery import search_materials
        raw_quality = {**approved_sources([self.material])['reviews'][0], 'verdict': 'insufficient_evidence'}
        hit = {'url': 'https://example.org/post/1', 'title': 'A short teaser',
               'snippet': 'An intriguing observation whose snippet omits the measured outcome.',
               'materialQuality': decision(raw_quality, 'A short teaser\nAn intriguing observation whose snippet omits the measured outcome.')}
        [item] = search_materials([hit], 1700000000, open_web=True)
        # Unchanged snippet: screen() must reuse the search-stage insufficient_evidence verdict without calling model.
        ready, decisions = screen([item], lambda *a, **k: self.fail('redundant LLM call on unchanged snippet'), self.path)
        self.assertEqual(ready, [])
        self.assertEqual(decisions[0]['verdict'], 'insufficient_evidence')
        # Once ArticleStore enriches the text, fingerprint changes and screen() reviews the fuller page.
        enriched = {**item, 'text': 'Full page text explaining the measured outcome and mechanism in detail. ' * 8,
                    'evidenceType': 'page-excerpt'}
        calls = []
        ready, _ = screen([enriched], lambda p, s, stage='': (calls.append(stage) or approved_sources(json.loads(p.split('\n')[-1])), 'codex'), self.path)
        self.assertEqual(calls, ['material-quality'])
        self.assertEqual(len(ready), 1)

    def test_followup_pipelined_preparation_screens_remaining_batch_instead_of_deferring(self):
        from tide.app.application import Application
        from types import SimpleNamespace
        from unittest.mock import patch
        app = Application(self.path)
        ready_item = {**self.material, 'id': 'ready-2', 'url': 'https://example.org/ready-2',
                      'discoveryMethods': ['search'],
                      'materialQuality': decision(approved_sources([self.material])['reviews'][0], self.material['text'])}
        unscreened = [{**self.material, 'id': f'p-{i}', 'url': f'https://example.org/p-{i}', 'discoveryMethods': ['search']}
                      for i in range(4)]
        corpus = SimpleNamespace(cached=lambda: {'items': [ready_item, *unscreened]}, discover_open=lambda: {'items': []})
        calls = []
        def reviewer(prompt, schema, stage):
            calls.append(stage)
            return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
        with patch('tide.sources.article_text.ArticleStore.enrich', side_effect=lambda items, **kw: items):
            batch = app.feed.prepare(self.path, history='off', external='refresh', discovery=corpus,
                                     limit=8, reserve_inputs=True, exclude_material_ids=['already-sent'],
                                     analysis_model=reviewer, intent={'_prioritizeSearch': True})
        self.assertEqual(calls, ['material-quality'])
        self.assertEqual(len(batch['materials']), 5)

    def test_material_pool_matches_deep_excerpts_quality_labels_and_avoids_duplicate_concepts(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        interest = {'id': 'i1', 'kind': 'interest', 'subject': '投机解码',
                    'keywords': ['投机解码 speculative decoding'], 'searchEligible': True, 'learningIntent': 'research'}
        deep_match = {
            'id': 'deep', 'url': 'https://a.org/1', 'title': '更快的大模型生成体验',
            'text': ('一段关于日常体验的引子。' * 60) + '本文实验验证了投机解码在低并发下的吞吐收益。',
            'discoveryMethods': ['search'],
            'materialQuality': {**decision(approved_sources([self.material])['reviews'][0], self.material['text']),
                                'topic': 'LLM inference', 'concept': 'speculative decoding acceptance rate'},
        }
        dup_concept = {
            **deep_match, 'id': 'dup', 'url': 'https://b.org/2',
            'materialQuality': {**deep_match['materialQuality'], 'concept': 'speculative decoding acceptance rate'},
        }
        novel = {
            'id': 'novel', 'url': 'https://c.org/3', 'title': 'KV 缓存分页调度',
            'text': '围绕投机解码与分页内存协同的独立实验结果。' * 20,
            'discoveryMethods': ['search'],
            'materialQuality': {**deep_match['materialQuality'], 'concept': 'paged kv cache scheduling'},
        }
        past = [{'id': 'old', 'externalReferences': [], 'editorialReview': {'concept': 'speculative decoding acceptance rate'}}]
        picked = MaterialPool(self.path).take([dup_concept, novel], past, [interest], 'owner', 1, reserve=False)
        self.assertEqual(picked[0]['id'], 'novel')

    def test_attach_to_cards_repairs_mechanical_quotes_while_preserving_independent_fact_check(self):
        from tide.recommendation.quality.evidence_quality import checked
        long_sentence = (
            'Under controlled connection reuse benchmarks, "CRED" coalescing failed in 6% - 8% of '
            'real browser sessions because certificate SAN entries resolved to distinct socket pools; '
            'moreover, 90% of those redundant handshakes reconnected to the exact same origin hostname '
            'within three seconds of the initial TLS negotiation.'
        )
        source = {
            'id': 'src-1',
            'url': 'https://example.org/http2-cred',
            'title': 'HTTP/2 Connection Reuse Study',
            'text': long_sentence + ' Additional methodology details follow.',
        }
        raw_q = approved_sources([source])['reviews'][0]
        raw_q['quote'] = long_sentence  # 309 chars (>180), common in material-quality.json
        raw_q['finding'] = 'Browser sessions still open redundant HTTP/2 connections despite SAN overlap.'
        qualified_source = {**source, 'materialQuality': decision(raw_q, source['text'])}

        overlong_card = {'title': 'Card A', 'hook': 'Hook A',
                         'externalReferences': [{'web_id': 'src-1', 'quote': long_sentence}]}
        curly_card = {'title': 'Card B', 'hook': 'Hook B',
                      'externalReferences': [{'web_id': 'src-1', 'quote': '“CRED” coalescing failed in 6% — 8% of real browser sessions…'}]}
        finding_card = {'title': 'Card C', 'hook': 'Hook C',
                        'externalReferences': [{'web_id': 'src-1', 'quote': raw_q['finding']}]}
        invented_card = {'title': 'Card D', 'hook': 'Invented 99.9% claim',
                         'externalReferences': [{'web_id': 'src-1', 'quote': 'Completely fabricated sentence absent everywhere.'}]}

        attached = attach_to_cards({'candidates': [overlong_card, curly_card, finding_card, invented_card]},
                                   [qualified_source])['candidates']
        self.assertEqual(len(attached), 4)
        for idx in (0, 1, 2):
            q = attached[idx]['externalReferences'][0]['quote']
            self.assertTrue(10 <= len(q) <= 180, q)
            self.assertIn(q, source['text'])
        # Fabricated quote remains untouched and fails local check before model call.
        self.assertEqual(attached[3]['externalReferences'][0]['quote'],
                         'Completely fabricated sentence absent everywhere.')

        verifier_seen = []
        def verifier(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            verifier_seen.extend(c['index'] for c in payload['candidates'])
            # Independent verifier still rejects unsupported claims (e.g. index 2).
            return {'items': [{'index': c['index'], 'supported': c['index'] != 2,
                               'reason': 'Checked against full excerpt.'} for c in payload['candidates']]}, 'fixture'

        kept, rejections, _ = checked(attached, verifier, [qualified_source])
        self.assertEqual(verifier_seen, [0, 1, 2])
        self.assertEqual([c['title'] for c in kept], ['Card A', 'Card B'])
        self.assertEqual(rejections, {'unsupported_evidence': 2})

    def test_screen_splits_and_retries_transport_failed_groups_before_failing(self):
        items = [{**self.material, 'id': f'retry-{i}', 'url': f'https://example.org/retry-{i}'} for i in range(6)]
        batch_sizes = []

        def flaky_reviewer(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            batch_sizes.append(len(payload))
            if len(payload) > 3:
                raise TimeoutError('provider timed out on 6-item batch')
            return approved_sources(payload), 'fixture'

        # max_retries=0 preserves strict raise behavior.
        with self.assertRaises(TimeoutError):
            screen(items, flaky_reviewer, self.path, group_size=6, max_retries=0)

        batch_sizes.clear()
        violations = []
        ready, decisions = screen(
            items, flaky_reviewer, self.path, group_size=6, max_retries=1,
            violations_out=violations,
        )
        self.assertEqual(len(ready), 6)
        self.assertEqual(len(decisions), 6)
        self.assertEqual(batch_sizes[0], 6)
        self.assertTrue(all(size <= 3 for size in batch_sizes[1:]))
        self.assertTrue(violations and all(v.get('resolved') is True for v in violations))
