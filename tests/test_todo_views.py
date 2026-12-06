import json
import time
import unittest
from types import SimpleNamespace
import test_todos as fixtures
from tide.todos.todo_store import ready_items

class TodoViewTests(unittest.TestCase):
    def test_projection_preserves_identity_and_closed_receipts(self):
        fixture=fixtures.TodoTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        source=fixture.source()
        item=fixture.run_update([source],fixture.model)['items'][0]; original_version=item['version']
        fixture.request.update(types=['todo'],language='en',topics=['experiments'])
        def model(prompt,schema,stage):
            self.assertEqual(stage,'todo-display')
            # A projection result remains publishable after a long healthy run.
            with fixture.feed.transaction() as state:
                for job in state['todoJobs'].values():
                    if job['status']=='running':
                        job.update(createdAt=time.time()-86400,startedAt=time.time()-86400)
            payload=json.loads(prompt.split('\n')[-1])
            return {'items':[{'id':i['id'],'matches':True,'title':'Finish the experiment report',
                'summary':'The draft is saved. Add the real experiment results to it.',
                'nextStep':'Run the experiment in the original project.'} for i in payload['items']]},'test'
        result=fixture.run_update([source],model)
        self.assertEqual(result['refresh']['status'],'completed',result['refresh'])
        job={'request':fixture.request,'scope':fixture.store.scope(fixture.request)}
        rows=ready_items(fixture.store.state(),job['scope'],time.time(),fixture.request)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['id'],item['id'])
        self.assertEqual(rows[0]['version'],original_version)
        self.assertIn('Next: ',rows[0]['presentation'])
        result=fixture.feed.show(fixture.request,request_id='english-todo',refill=False)
        self.assertEqual(result['cards'][0]['id'],item['id'])
        fixture.store.feedback(item['id'],'done')
        self.assertEqual(fixture.feed.show(fixture.request,request_id='english-todo',refill=False)['cards'],[])

if __name__=='__main__':unittest.main()
