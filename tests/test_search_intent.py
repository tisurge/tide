"""Operational context stays useful for tasks but cannot become search demand."""
import json
import tempfile
import unittest
from pathlib import Path
from tide.core.settings import DEFAULTS
from tide.sessions.session_context import SessionContext, identify, chunks, digest, ANALYSIS_VERSION, LEGACY_PLAN_PROMPT, LEGACY_PLAN_SCHEMA
from tide.sessions.user_understanding import profiles, inputs
from tide.sources.social_discovery import connection_queries
from tide.recommendation.generation.material_pool import interest_terms


class SearchIntentTests(unittest.TestCase):
    def observation(self, **extra):
        return dict(kind='goal', subject='Install a tool', text='Install and verify the tool',
                    keywords=['software installation'], level='unknown', id='operation', **extra)

    def test_no_keyword_fallback_for_operations_but_keep_them_in_writer_context(self):
        rows = [self.observation(searchEligible=False, searchPlan={'domain':'software','topic':'installation','focus':''}),
                dict(kind='topic', subject='Bird flight', text='Learn how wings generate lift',
                     keywords=['bird flight'], id='flight', searchEligible=True, learningIntent='curiosity',
                     searchPlan={'domain':'biology','topic':'bird flight','focus':''})]
        product = {'items':rows}
        self.assertEqual(connection_queries(profiles(product)), ['biology bird flight'])
        self.assertEqual(len(interest_terms(rows)), 1)
        self.assertEqual(inputs(product)[0]['id'], 'flight')
        self.assertEqual(inputs(product)[1]['id'], 'operation')
        self.assertFalse(inputs(product)[1]['searchEligible'])

    def test_old_products_preserve_explicit_interests_but_do_not_reuse_ambiguous_goals(self):
        old = self.observation(searchPlan={'domain':'software','topic':'installation','focus':''})
        interest = {**old, 'kind':'interest','subject':'Photography','keywords':['photography']}
        self.assertEqual(len(profiles({'items':[old, interest]})), 1)
        self.assertEqual(len(inputs({'items':[old, interest]})), 2)

    def test_validation_cannot_leak_disabled_plan_or_keywords_to_search(self):
        source = identify({'id':'test','messages':[{'role':'user','text':'Install this tool and check it starts correctly.'}]})
        row = self.observation(searchEligible=False, action=None, searchQueries=['software installation'],
                               searchPlan={'domain':'software','topic':'installation','focus':''},
                               evidence=[{'messageId':source['messages'][0]['messageId']}])
        validated = SessionContext.validate([row], chunks(source)[0], source)[0]
        self.assertIsNone(validated['searchPlan'])
        self.assertEqual(validated['searchQueries'], [])
        self.assertEqual(profiles({'items':[validated]}), [])
        self.assertEqual(validated['kind'], 'goal')

    def test_upgrade_reuses_history_without_reinstating_old_ambiguous_search_plans(self):
        with tempfile.TemporaryDirectory() as temporary:
            memory = SessionContext(Path(temporary)/'context')
            source = identify({'id':'old','messages':[{'role':'user','text':'Please install the software and check it works.'}]})
            row = self.observation(evidence=[{'role':'user','quote':'Please install the software and check it works.',
                                  'position':0}], position=0)
            old = digest([ANALYSIS_VERSION, LEGACY_PLAN_PROMPT, LEGACY_PLAN_SCHEMA,
                          {'recommendationPreferences':DEFAULTS.get('recommendationPreferences')}])
            with memory.db() as db:
                db.execute('INSERT INTO analyses VALUES (?,?)', (old+chunks(source)[0]['chunkId'], json.dumps([row])))
            cached = memory.cached(source, DEFAULTS)
            self.assertEqual(cached['coverage']['analyzed'],1)
            self.assertEqual(profiles({'items':cached['observations']}), [])
            self.assertEqual(cached['observations'][0]['subject'], row['subject'])
