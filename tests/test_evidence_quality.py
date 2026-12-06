import json
import tempfile
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tide.recommendation.quality.evidence_quality import checked, EvidenceValidationError, EVIDENCE_POLICY_VERSION
from tide.feed.skill_cache import FeedStore as SkillStore
from test_skill import CONTEXT, MATERIALS, candidate


class EvidenceQualityTests(unittest.TestCase):
    def test_real_shape_existing_unrelated_quote_never_proves_statistics(self):
        quote='The manuscript was too unwieldy to have been used in the operating theater.'
        materials=[{'id':'scroll','title':'Medieval anatomy scroll','text':quote}]
        card={'title':'Bayesian peeking increases false positives','hook':'The rate rose from 4.6% to 28.6%.',
              'references':[{'quote':'Why does it rise from 4.6% to 28.6%?'}],
              'externalReferences':[{'web_id':'scroll','quote':quote}]}
        def model(prompt,schema,stage):
            self.assertEqual(stage,'evidence-support')
            payload=json.loads(prompt.split('\n')[-1])
            self.assertEqual(payload['candidates'][0]['sources'][0]['quote'],quote)
            self.assertNotIn('references',payload['candidates'][0])
            return {'items':[{'index':0,'supported':False,'reason':'The anatomy scroll does not support the statistical claim.'}]},'fixture'
        self.assertEqual(checked([card],model,materials),([] ,{'unsupported_evidence':1},{}))

    def test_verifier_receives_the_same_source_text_as_writer(self):
        from tide.recommendation.generation.skill_generation import writer_materials
        material = {'id': 's', 'text': 'A supported opening quotation. ' + 'Background. '*300
                    + 'The later section reports a measured latency of 12 ms.'}
        card = {'title': 'Measured latency', 'hook': 'The latency was 12 ms.',
                'externalReferences': [{'web_id': 's', 'quote': 'A supported opening quotation.'}]}
        written = writer_materials([material])
        def model(prompt, schema, stage):
            data = json.loads(prompt.split('\n')[-1])
            excerpt = data['candidates'][0]['sources'][0]['excerpt']
            self.assertEqual(excerpt, written[0]['text'])
            self.assertIn('12 ms', excerpt)
            return {'items': [{'index': 0, 'supported': True, 'reason': 'Supported in the later section.'}]}, 'fake'
        self.assertEqual(checked([card], model, [material])[0], [card])


    def test_assessments_are_bounded_and_preserve_candidate_indexes(self):
        material={'id':'source','title':'A measured observation','text':'The leaves close their pores when water is scarce.'}
        cards=[{'title':str(i),'externalReferences':[{'web_id':'source','quote':material['text']}]} for i in range(18)]
        counts=[]
        def model(prompt,schema,stage):
            data=json.loads(prompt.split('\n')[-1])['candidates'];counts.append(len(data))
            return {'items':[{'index':c['index'],'supported':c['index']!=9,'reason':'A supported observation.'} for c in data]},'fixture'
        accepted,rejections,assessments=checked(cards,model,[material])
        self.assertEqual(counts,[8,8,2]);self.assertEqual(len(accepted),17)
        self.assertEqual(rejections,{'unsupported_evidence':1});self.assertNotIn(9,assessments)

    def test_long_diagnostic_preserves_both_verdicts_without_failing_the_batch(self):
        material={'id':'s','text':'This is a source quotation.'}
        cards=[{'title':str(i),'externalReferences':[{'web_id':'s','quote':material['text']}]} for i in range(2)]
        reason='The supplied source supports only the stated observation. '*20
        def model(*args,**kwargs):
            return {'items':[{'index':i,'supported':i==0,'reason':reason} for i in range(2)]},'fixture'
        diagnostics=[]
        kept,rejections,assessments=checked(cards,model,[material],diagnostics)
        self.assertEqual(kept,[cards[0]])
        self.assertEqual(rejections,{'unsupported_evidence':1})
        self.assertEqual(assessments[0]['reason'],reason[:300])
        self.assertEqual(diagnostics,[{'index':1,'reason':reason[:300]}])

    def test_missing_duplicate_or_wrong_assessments_fail_closed(self):
        material={'id':'s','text':'This is a source quotation.'}
        cards=[{'externalReferences':[{'web_id':'s','quote':material['text']}]}]*2
        for rows in ([],[{'index':0,'supported':True,'reason':'yes'}]*2,
                     [{'index':0,'supported':True,'reason':'yes'},{'index':1,'supported':'yes','reason':'yes'}]):
            with self.subTest(rows=rows),self.assertRaises(EvidenceValidationError):
                checked(cards,lambda *a,**k:({'items':rows},'fixture'),[material])

    def test_invalid_quotes_are_local_and_artifacts_context_cards_do_not_call(self):
        model=Mock(side_effect=AssertionError('unexpected assessment'))
        invalid={'externalReferences':[{'web_id':'missing','quote':'An invented source quotation.'}]}
        self.assertEqual(checked([invalid],model,[]),([] ,{'unsupported_evidence':1},{}))
        cards=[{'title':'A context question'}, {'task':{'deliverable':'Art'},'externalReferences':invalid['externalReferences']}]
        self.assertEqual(checked(cards,model,[]),(cards,{},{}))


    def test_changed_claim_or_citation_invalidates_saved_assessment(self):
        from tide.recommendation.quality.evidence_quality import content_key, eligible
        import copy
        card={'title':'A supported observation','hook':'The leaves close pores.',
              'externalReferences':[{'web_id':'source','quote':'The leaves close pores.'}]}
        card['evidenceSupport']={'version':EVIDENCE_POLICY_VERSION,'contentKey':content_key(card),'reason':'Supported.'}
        self.assertTrue(eligible(card))
        for field in ('title','hook','quote'):
            changed=copy.deepcopy(card)
            if field=='quote':changed['externalReferences'][0][field]='Different source evidence.'
            else:changed[field]='An unsupported assertion.'
            self.assertFalse(eligible(changed))

    def test_partial_evidence_review_retries_failed_items_and_isolates_invalid_entries(self):
        material = {'id': 's', 'title': 'Observation', 'text': 'The leaves close their pores when water is scarce.'}
        cards = [{'title': f'Card {i}', 'hook': 'Water scarcity closes pores.',
                  'externalReferences': [{'web_id': 's', 'quote': material['text']}]} for i in range(3)]
        calls = []
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            idxs = [c['index'] for c in payload['candidates']]
            calls.append(idxs)
            if len(calls) == 1:
                return {'items': [
                    {'index': 0, 'supported': True, 'reason': 'Supported.'},
                    {'index': 1, 'supported': 'yes', 'reason': 'Wrong type on pass 1.'},
                    {'index': 2, 'supported': True, 'reason': '   '},
                ]}, 'fixture'
            return {'items': [
                {'index': 1, 'supported': True, 'reason': 'Recovered on retry.'},
                {'index': 2, 'supported': 'bad', 'reason': 'Still invalid.'},
            ]}, 'fixture'
        violations = []
        kept, rejections, assessments = checked(cards, model, [material], allow_partial=True, max_retries=1, violations_out=violations)
        self.assertEqual(calls, [[0, 1, 2], [1, 2]])
        self.assertEqual([c['title'] for c in kept], ['Card 0', 'Card 1'])
        self.assertEqual(rejections, {'evidence_review_invalid': 1})
        self.assertEqual(sorted(assessments), [0, 1])
        rules = {(v['index'], v['field'], v['rule'], v['resolved']) for v in violations}
        self.assertIn((1, 'supported', 'must_be_boolean', True), rules)
        self.assertIn((2, 'reason', 'empty_required_field', False), rules)
        self.assertIn((2, 'supported', 'must_be_boolean', False), rules)
