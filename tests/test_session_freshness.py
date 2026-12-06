"""Recent intent wins over incidental old history, without losing reusable stock."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from tide.sessions.user_understanding import relevance, profiles, inputs
from tide.recommendation.generation.material_pool import MaterialPool
from tide.core.job_state import failure_details
from tide.core.settings import write_json


def observation(key, days, kind='topic', support=1):
    return {'id':key,'kind':kind,'subject':key,'text':key,'keywords':[key],
            'searchEligible':True, 'learningIntent':'research', 'supportCount':support,
            'updated':datetime.fromtimestamp(time.time()-days*86400, timezone.utc).isoformat()}


class FreshnessTests(unittest.TestCase):
    def test_recent_and_recurring_interests_outrank_old_one_off_work(self):
        old = observation('C++ include guards', 160)
        recent = observation('language model training', 1)
        recurring = observation('bird photography', 160, 'interest', 4)
        self.assertGreater(relevance(recent), relevance(recurring))
        self.assertGreater(relevance(recurring), relevance(old))
        product = {'items':[old,recurring,recent]}
        self.assertEqual([p['subject'] for p in profiles(product)], [recent['subject'],recurring['subject']])
        self.assertEqual(inputs(product)[0]['id'],recent['id'])
        self.assertEqual(len(inputs(product)),3)
        self.assertEqual(relevance({'updated':'invalid'}), .5)

    def test_material_sampling_uses_the_same_freshness_weight(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = [observation('include guards',160),observation('reward training',1)]
            items = [{'id':str(i),'title':row['subject'],'text':row['subject']+' explained',
                      'url':f'https://example.org/{i}'} for i,row in enumerate(rows)]
            picked = MaterialPool(Path(directory)).take(items,[],rows,'test',1,reserve=False)
            self.assertEqual(picked[0]['id'],'1')

    def test_saved_inventory_reranks_on_product_update_across_hosts_without_scanning(self):
        from test_skill_cache import CacheTests
        fixture = CacheTests(); fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        store, request = fixture.store, fixture.request
        cards = fixture.seed(6)
        for i, card in enumerate(cards):
            card['interestIds'] = ['old' if i<3 else 'new']
        store.save({'cards':cards})
        scope = store.scope(request)
        product = {'items':[observation('old',0),observation('new',160)]}
        write_json(store.settings_directory/'user-understanding.json',{scope:product})
        with patch('tide.sessions.session_store.SessionStore.scan',side_effect=AssertionError('warm scan')), \
             patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('warm model')):
            before = store._inventory(store.state(),scope,time.time(),request)
            self.assertEqual(before[0]['interestIds'],['old'])
            product['items']=[observation('old',160),observation('new',0)]
            write_json(store.settings_directory/'user-understanding.json',{scope:product})
            first = store.show({**request,'agent':'traex'},limit=3,refill=False)
            second = store.show({**request,'agent':'codex'},limit=3,refill=False)
        self.assertIn(first['cards'][0]['id'],{c['id'] for c in cards[3:]})
        self.assertEqual(sum(c['id'] in {r['id'] for r in cards[3:]} for c in first['cards']),2)  # freshness leads; variety retains another interest
        self.assertEqual(len(second['cards']),3)
        self.assertEqual({c['id'] for c in first['cards']+second['cards']},{c['id'] for c in cards})

    def test_internal_failure_preserves_location_without_exception_payload(self):
        from tide.sessions import user_understanding
        with patch.object(user_understanding.time,'time',side_effect=TypeError('SECRET USER TEXT')):
            try: user_understanding.relevance({})
            except TypeError as error: details=failure_details(error,'understanding')
        self.assertEqual(details['failure']['module'],'tide.sessions.user_understanding')
        self.assertEqual(details['failure']['function'],'relevance')
        self.assertNotIn('SECRET',json.dumps(details))
        self.assertNotIn('/Users',json.dumps(details))
