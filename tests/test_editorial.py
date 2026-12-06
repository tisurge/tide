"""Editorial failures must not leak cards; diversity spans writers and websites."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.recommendation.quality.editorial import review, same_concept, VERSION
from tide.recommendation.rules.diversity import spread_cards
from tide.sessions.user_understanding import search_eligible, diverse_interests
from tide.sessions.session_context import SessionContext, identify, chunks
from tide.core.settings import DEFAULTS


def approved(payload):
    return {'reviews':[{'index':c['index'],'verdict':'accept','priority':'useful','valueBasis':'explanation','reason':'Supported non-obvious mechanism in fixture.',
                       'topic':c['title'],'entity':'','concept':c['title']} for c in payload['cards']]}


class EditorialTests(unittest.TestCase):
    def test_independent_editor_removes_weak_cards_and_preserves_article_for_other_angles(self):
        raw={'candidates':[{'title':'A feature exists','hook':'A feature exists.','value':1,'externalReferences':[]},
                           {'title':'A surprising mechanism','hook':'Mechanism with tradeoff.','value':.7,'externalReferences':[]}], 'rejected':[]}
        calls=[]
        def model(prompt,schema,stage):
            calls.append(stage); data=json.loads(prompt.split('\n')[-1])
            self.assertNotIn('value',data['cards'][0])
            self.assertNotIn('reader',data)
            result=approved(data);result['reviews'][0]['verdict']='low_value'
            return result,'fixture'
        result=review(raw,model,[],[])
        self.assertEqual([c['title'] for c in result['candidates']],['A surprising mechanism'])
        self.assertEqual(result['rejected'],[])
        self.assertEqual(calls,['editorial-review'])
        self.assertEqual(result['candidates'][0]['editorialReview']['version'],VERSION)

    def test_editor_ranks_independently_and_rejects_invalid_priority(self):
        raw={'candidates':[{'title':'Narrow insight','value':1},{'title':'Illuminating finding','value':.65}]}
        def model(prompt,schema,stage):
            result=approved(json.loads(prompt.split('\n')[-1]))
            result['reviews'][1]['priority']='standout'
            result['reviews'].reverse()
            return result,'fixture'
        accepted=review(raw,model,[],[])['candidates']
        self.assertEqual([c['title'] for c in accepted],['Illuminating finding','Narrow insight'])
        self.assertGreater(accepted[0]['value'],accepted[1]['value'])
        bad=approved({'cards':[{'index':0,'title':'x'}]});bad['reviews'][0]['priority']='invented'
        with self.assertRaises(ValueError):review({'candidates':[{}]},lambda *a,**k:(bad,'fixture'),[],[])

    def test_routine_detail_cannot_pass_even_with_accept_and_high_writer_score(self):
        def model(prompt,schema,stage):
            result=approved(json.loads(prompt.split('\n')[-1]))
            result['reviews'][0].update(valueBasis='routine_detail', priority='standout')
            result['reviews'][1].update(valueBasis='industrial_lesson', priority='standout')
            return result,'fixture'
        raw={'candidates':[{'title':'A component is configured','value':1},
                           {'title':'A measured migration tradeoff','value':.7}]}
        result=review(raw,model,[],[])
        self.assertEqual([c['title'] for c in result['candidates']],['A measured migration tradeoff'])
        self.assertEqual(result['editorialDecisions'][0]['verdict'],'low_value')
        self.assertEqual(result['candidates'][0]['editorialReview']['valueBasis'],'industrial_lesson')
        bad=approved({'cards':[{'index':0,'title':'x'}]})
        bad['reviews'][0]['valueBasis']='relevant'
        with self.assertRaises(ValueError):
            review({'candidates':[{}]},lambda *a,**k:(bad,'fixture'),[],[])

    def test_delivery_balances_value_underlying_interest_and_recent_exposure(self):
        def card(i,interest,priority='useful'):
            return {'id':str(i),'interestIds':[interest],
                    'editorialReview':{'topic':str(i),'entity':'','concept':str(i),'priority':priority}}
        cards=[card(1,'same'),card(2,'same'),card(3,'same'),card(4,'other','standout'),card(5,'another')]
        order=spread_cards(cards)
        self.assertEqual([c['id'] for c in order[:3]],['4','1','5'])
        self.assertEqual(len(order),len(cards))
        self.assertEqual(spread_cards(cards,preference=lambda c:1 if c['id']=='2' else 0)[0]['id'],'2')
        fresh=[card(1,'same'),card(2,'other')]
        self.assertEqual(spread_cards(fresh,[card(9,'same')]*4)[0]['id'],'2')

    def test_stale_incidental_work_does_not_drive_search_but_explicit_interest_survives(self):
        from datetime import datetime,timezone,timedelta
        old=(datetime.now(timezone.utc)-timedelta(days=81)).isoformat()
        item={'kind':'topic','learningIntent':'research','searchEligible':True,'updated':old,'supportCount':1}
        self.assertFalse(search_eligible(item))
        self.assertTrue(search_eligible({**item,'kind':'interest'}))
        self.assertTrue(search_eligible({**item,'updated':datetime.now(timezone.utc).isoformat()}))

    def test_empty_batches_skip_editor_and_incomplete_or_duplicate_decisions_fail_closed(self):
        self.assertEqual(review({'candidates':[]},lambda *a:self.fail(),[],[]),{'candidates':[]})
        raw={'candidates':[{'title':'a'},{'title':'b'}]}
        for rows in ([],[{'index':0}], [dict(index=0,verdict='accept',reason='x',topic='a',entity='',concept='a')]*2):
            with self.assertRaises(ValueError):review(raw,lambda *a,**k:({'reviews':rows},'fixture'),[],[])

    def test_failed_editor_does_not_publish_or_hold_material_lease(self):
        from tide.app.application import Application
        from tide.recommendation.generation.skill_generation import generate
        from tide.recommendation.generation.material_pool import MaterialPool
        from test_skill import MATERIALS, CONTEXT, candidate
        with tempfile.TemporaryDirectory() as tmp:
            app=Application(Path(tmp));store=app.feed
            request=app.request({'project':tmp,'history':'off','external':'off'})
            batch=store.prepare(tmp,history='off',external='off',context=CONTEXT,materials=MATERIALS,reserve_inputs=True)
            def model(prompt,schema,stage):
                if stage=='material-quality':raise TimeoutError('editor unavailable')
                return {'candidates':[{'title':'A concrete finding','hook':'A sufficiently long explanation of a mechanism with a useful tradeoff for the reader.', 'value':.8,'matchesRequest':True,'externalReferences':[{'web_id':batch['materials'][0]['id'],'quote':batch['materials'][0]['text'][:80]}]}],'rejected':[]},'fixture'
            model.calls=[]
            with self.assertRaises(TimeoutError):generate(store,{'id':'fixture','request':request,'count':1},store.scope(request),model,batch)
            self.assertEqual(store.cards(),[])
            pool=json.loads(MaterialPool(Path(tmp)).path.read_text())
            self.assertTrue(all(not r.get('leaseUntil') for r in pool.values()))

    def test_semantic_topic_and_entity_spread_across_labels_and_domains(self):
        def card(i,topic,entity,domain):
            return {'id':str(i),'title':str(i),'category':str(i),
                    'editorialReview':{'topic':topic,'entity':entity,'concept':str(i)},
                    'externalReferences':[{'url':'https://'+domain+'/'+str(i)}]}
        cards=[card(1,'conversation history','tool-a','github.com'),card(2,'conversation history','tool-a','docs.tool-a.org'),
               card(3,'conversation history','tool-b','tool-b.org'),card(4,'bird migration','','birds.org'),
               card(5,'color perception','','color.org'),card(6,'ceramics','','clay.org')]
        selected=spread_cards(cards)
        self.assertEqual({c['id'] for c in selected[:4]},{'1','4','5','6'})
        self.assertEqual(len(selected),6)  # variety reorders; useful stock is retained
        self.assertTrue(same_concept(cards[0],{**cards[1],'editorialReview':cards[0]['editorialReview']}))

    def test_operational_observation_cannot_create_search_demand_even_with_true_flag(self):
        source=identify({'id':'s','cwd':'/example','messages':[{'role':'user','text':'Check whether the desktop client reads all archived sessions.'}]})
        chunk=chunks(source)[0];m=chunk['messages'][0]
        row={'kind':'question','subject':'History coverage','text':'Check existing implementation coverage.',
             'keywords':['session history'],'level':'unknown','learningIntent':'operation','searchEligible':True,
             'searchPlan':{'domain':'Agents','topic':'History','focus':''},'evidence':[{'messageId':m['messageId']}]}
        result=SessionContext.validate([row],chunk,source)[0]
        self.assertFalse(result['searchEligible']);self.assertIsNone(result['searchPlan'])
        self.assertFalse(search_eligible(result))
        legacy={**result,'kind':'topic','searchEligible':True};legacy.pop('learningIntent')
        self.assertFalse(search_eligible(legacy))
        for intent in ('research','curiosity'):
            row['learningIntent']=intent
            self.assertTrue(SessionContext.validate([row],chunk,source)[0]['searchEligible'])

    def test_first_analysis_samples_projects_and_sessions_within_same_call_budget(self):
        sources=[identify({'id':str(i),'cwd':'/recent' if i<6 else '/other','messages':[{'role':'user','text':('research '+str(i)+' ')*600}]}) for i in range(8)]
        seen=[]
        def model(prompt,schema,stage):
            data=json.loads(prompt.split('\n')[-1]);seen.extend(data['chunks'])
            return {'chunks':[{'chunkId':c['chunkId'],'observations':[]} for c in data['chunks']]},'fixture'
        with tempfile.TemporaryDirectory() as tmp:
            result=SessionContext(Path(tmp)).analyze(sources,DEFAULTS,model,max_calls=1)
        self.assertEqual(result['calls'],1)
        self.assertEqual({c['project'] for c in seen},{'/recent','/other'})

    def test_search_spreads_equal_age_interests_across_domains_and_sessions(self):
        rows=[{'id':str(i),'kind':'interest','subject':str(i),'updated':'','sessionId':'same' if i<3 else str(i),
               'searchPlan':{'domain':'history' if i<3 else 'biology'}} for i in range(4)]
        self.assertEqual([o['id'] for o in diverse_interests({'items':rows})][:2],['0','3'])

    def test_unreviewed_legacy_stock_is_retained_but_warm_delivery_only_uses_reviewed_cards(self):
        from test_skill_cache import CacheTests
        from tide.core.settings import write_json
        fixture=CacheTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        cards=fixture.seed(3)
        for c in cards:c['understandingVersion']='old-analysis'
        cards[1]['editorialReview']={'version':VERSION,'topic':'a','entity':'','concept':'a'}
        cards[2]['editorialReview']={'version':0,'topic':'b','entity':'','concept':'b'}
        fixture.store.save({'cards':cards})
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('warm model')):
            result=fixture.store.show(fixture.request,refill=False)
        self.assertEqual([c['id'] for c in result['cards']],[cards[1]['id']])
        self.assertEqual(len(fixture.store.state()['cards']),3)

    def test_partial_editorial_review_records_violations_retries_failed_subset_and_never_publishes_unreviewed(self):
        from tide.app.application import Application
        from tide.feed.refill_worker import run_job
        from test_skill import CONTEXT, MATERIALS, candidate
        raw = {'candidates': [{'title': 'Valid craft', 'value': .8},
                              {'title': 'Overlong reason', 'value': .8},
                              {'title': 'Still broken', 'value': .8}]}
        seen_batches = []
        def partial_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            seen_batches.append([c['index'] for c in payload['cards']])
            rows = approved(payload)['reviews']
            if len(seen_batches) == 1:
                rows[1]['reason'] = 'x' * 650
                rows[2]['verdict'] = 'not_a_verdict'
            else:
                for row in rows:
                    if row['index'] == 2:
                        row['topic'] = '   '
            return {'reviews': rows}, 'fixture'

        out = review(raw, partial_model, [], [], allow_partial=True, max_retries=1)
        self.assertEqual(seen_batches, [[0, 1, 2], [1, 2]])
        self.assertEqual([c['title'] for c in out['candidates']], ['Valid craft', 'Overlong reason'])
        self.assertEqual(out['editorialRejections'], {'editorial_review_invalid': 1})
        by_rule = {(v['index'], v['field'], v['rule'], v['resolved']) for v in out['reviewViolations']}
        self.assertIn((1, 'reason', 'exceeds_max_length_600', True), by_rule)
        self.assertIn((2, 'verdict', 'invalid_enum', False), by_rule)
        self.assertIn((2, 'topic', 'empty_required_on_accept', False), by_rule)

        # Publication barrier blocks any candidate lacking editorialReview or evidenceSupport,
        # and a single wave review shortfall does not abort the entire refill job.
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp)); store = app.feed
            batch = store.prepare(tmp, history='off', external='off', context=CONTEXT, materials=MATERIALS)
            unreviewed_knowledge = candidate(batch)
            unreviewed_knowledge.pop('editorialReview', None)
            blocked = store.publish(batch['id'], {'candidates': [unreviewed_knowledge]}, require_reviews=True)
            self.assertEqual(blocked['cards'], [])
            self.assertEqual(blocked['rejections'].get('unreviewed_editorial'), 1)

            waves_seen = []
            def wave_gen(s, batch_job, sc):
                waves_seen.append(batch_job['count'])
                if len(waves_seen) == 1:
                    return {'generated': 0, 'reviewShortfall': True, 'materialIds': ['m1'],
                            'error': 'Candidates did not pass validation; no new cards were saved.',
                            'diagnostics': {'reviewViolations': [{'stage': 'editorial-review', 'index': 0, 'item': 'Bad', 'field': 'reason', 'rule': 'exceeds_max_length_600', 'resolved': False}]}}
                wave_materials = {'materials': [{**MATERIALS['materials'][0], 'url': f'https://example.org/m-{len(waves_seen)}'}]}
                b2 = s.prepare(tmp, history='off', external='off', context=CONTEXT, materials=wave_materials)
                seeded = candidate(b2, title=f'Wave2-{len(waves_seen)}')
                seeded['editorialReview'] = {'version': VERSION, 'priority': 'useful', 'valueBasis': 'explanation', 'reason': 'ok', 'topic': 't', 'entity': '', 'concept': f'c-{len(waves_seen)}'}
                from tide.recommendation.quality.preference_policy import digest
                from tide.recommendation.quality.evidence_quality import EVIDENCE_POLICY_VERSION
                pub = s.publish(b2['id'], {'candidates': [seeded]},
                                evidence_assessments={digest(seeded): {'version': EVIDENCE_POLICY_VERSION, 'reason': 'Supported.'}},
                                require_reviews=True)
                return {'generated': len(pub['cards']), 'materialIds': [f'm{len(waves_seen)}']}

            from types import SimpleNamespace
            app.settings.update({'generation': {'stockTarget': 1}})
            req = app.request({'project': tmp, 'history': 'off', 'external': 'off', 'count': 1})
            shown = store.show(req, limit=1, refill=True, launch=lambda _: SimpleNamespace(pid=999999))
            job_id = shown['refill']['id']
            run_job(store, job_id, generator=wave_gen)
            finished = store.state()['jobs'][store.scope(req)]
            self.assertNotEqual(finished.get('stopReason'), 'generation_error')
            self.assertGreaterEqual(finished.get('generated', 0), 1)
            self.assertGreaterEqual(len(waves_seen), 2)
            self.assertTrue(finished.get('waveDiagnostics'))

    def test_first_pass_transport_failure_splits_and_recovers_with_max_retries(self):
        from tide.core.providers import InvalidStructuredResult
        from tide.recommendation.quality.editorial import review
        raw = {
            'candidates': [
                {'title': f'Candidate {i}', 'hook': f'Hook {i}', 'why': f'Why {i}', 'externalReferences': []}
                for i in range(4)
            ],
            'rejected': [],
        }
        seen_batches = []
        def flaky_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            idxs = [row['index'] for row in payload['cards']]
            seen_batches.append(idxs)
            if len(seen_batches) == 1:
                raise InvalidStructuredResult('Provider emitted prose around JSON')
            return {'reviews': [
                {'index': idx, 'verdict': 'accept', 'priority': 'useful', 'valueBasis': 'explanation',
                 'reason': f'Solid takeaway {idx}.', 'topic': f'topic-{idx}', 'entity': '', 'concept': f'concept-{idx}'}
                for idx in idxs
            ]}, 'fixture'

        # max_retries=0 keeps exact raise behavior.
        with self.assertRaises(InvalidStructuredResult):
            review(raw, flaky_model, [], [], allow_partial=False, max_retries=0)
        seen_batches.clear()
        # max_retries=1 splits [0,1,2,3] into [0,1] and [2,3] and recovers all four cards.
        out = review(raw, flaky_model, [], [], allow_partial=True, max_retries=1)
        self.assertEqual(seen_batches, [[0, 1, 2, 3], [0, 1], [2, 3]])
        self.assertEqual(len(out['candidates']), 4)
        self.assertTrue(all(v['resolved'] for v in out.get('reviewViolations', [])))

    def test_prompts_forbid_defensive_disclaimer_tails_and_favor_readable_copy(self):
        from tide.recommendation.reading.card_copy import COPY_RULES, SUBSTANCE_RULES
        from tide.recommendation.generation.skill_generation import INSTRUCTIONS
        from tide.recommendation.quality.editorial import PROMPT as EDITORIAL_PROMPT
        self.assertIn('NEVER append defensive disclaimers', COPY_RULES)
        self.assertIn('NEVER append defensive disclaimer tails', INSTRUCTIONS)
        self.assertIn('plain', COPY_RULES.lower())
        self.assertIn('memorable takeaway', SUBSTANCE_RULES.lower())
        self.assertIn('do NOT require trailing defensive disclaimers', EDITORIAL_PROMPT)

