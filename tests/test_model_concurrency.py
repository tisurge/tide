import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from tide.core.providers import ModelClient, ModelSlots
from tide.core.settings import DEFAULTS

class ModelConcurrencyTests(unittest.TestCase):
    def test_clients_share_capacity_and_release_on_failure(self):
        slots=ModelSlots(4); release=threading.Event(); entered=threading.Event();lock=threading.Lock()
        active=peak=started=0
        def call(client,prompt,schema,**kwargs):
            nonlocal active,peak,started
            with lock:
                active+=1;started+=1;peak=max(peak,active)
                if started==4: entered.set()
            release.wait(3)
            with lock:active-=1
            if prompt=='fail':raise RuntimeError('transport failed')
            return {},'fake',{}
        with patch('tide.core.providers.MODEL_SLOTS',slots),patch.object(ModelClient,'_codex',call):
            with ThreadPoolExecutor(max_workers=12) as pool:
                futures=[pool.submit(ModelClient(DEFAULTS),'fail' if i==0 else 'ok',{}) for i in range(12)]
                try:
                    self.assertTrue(entered.wait(2));self.assertEqual(started,4)
                finally:release.set()
                for i,f in enumerate(futures):
                    if i==0:
                        with self.assertRaises(RuntimeError):f.result()
                    else:f.result()
        self.assertEqual(peak,4);self.assertEqual(slots.active,0)

    def test_understanding_deadline_leaves_room_for_card_generation(self):
        deadlines = []
        def transport(prompt, schema, **kwargs):
            deadlines.append(kwargs['seconds'])
            return {}, 'fake', {}
        client = ModelClient({**DEFAULTS, 'provider':'codex'})
        with patch.object(client, '_codex', side_effect=transport):
            client('input', {}, stage='session-understanding')
            client('input', {}, stage='session-understanding-bootstrap')
            client('input', {}, stage='card-1')
        self.assertEqual(deadlines, [180, 135, 180])

    def test_cancel_while_queued_and_rate_limit_reduce_capacity(self):
        slots=ModelSlots(2);stop=threading.Event();slots.rate_limited()
        with slots.slot(stop):
            stop.set()
            with self.assertRaisesRegex(RuntimeError,'cancelled'):
                with slots.slot(stop):pass
        self.assertEqual(slots.active,0)
        self.assertGreater(slots.cooldown_until,time.monotonic())

    def test_preference_chunks_overlap_without_reordering(self):
        from tide.recommendation.quality.preference_policy import judge
        import json
        barrier=threading.Barrier(3)
        policy={'version':'v','rules':[{'id':'r','evidence':[{'role':'user','quote':'Keep it clear.'}]}]}
        def model(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]);barrier.wait(timeout=3)
            return {'items':[{'index':c['index'],'checks':[{'preferenceId':'r','match':'irrelevant',
                'exclude':False,'candidateEvidenceId':'','userEvidenceId':'','reason':c['content']['title']}]} for c in payload['candidates']]},'fake'
        results=judge(policy,[{'title':str(i)} for i in range(18)],model)
        self.assertEqual([r['checks'][0]['reason'] for r in results],[str(i) for i in range(18)])
