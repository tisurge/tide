"""Behavioral contracts for artifact-driven recommendation supply."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.core.settings import DEFAULTS, SettingsStore, write_json
from tide.feed.feed_inventory import balanced_inventory, recommendation_class
from tide.feed.skill_cache import FeedStore
from tide.sessions.session_context import SessionContext, identify
from tide.sessions.user_understanding import build, inputs, profiles
from tide.recommendation.generation.skill_generation import generate
from test_skill import MATERIALS, TASK, QUOTE


class InterestPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=FeedStore(self.root/'skill',self.root)
        self.memory=SessionContext(self.root/'session-context')
        self.request={'project':str(self.root),'history':'off','external':'off','mode':'auto',
                      'types':['knowledge','artifact'],'language':'zh-CN'}
        self.calls=[]

    def source(self, text='I am interested in photography and how cameras record light.'):
        return identify({'id':'session-a','source':'Codex','cwd':str(self.root),'title':'Photography',
                         'updated':'2026-11-10T00:00:00Z','messages':[{'role':'user','text':text}]})

    def understanding_model(self,prompt,schema,stage):
        self.calls.append(stage)
        payload=json.loads(prompt.split('\n')[-1])
        rows=[]
        for c in payload['chunks']:
            m=c['messages'][-1]
            rows.append({'chunkId':c['chunkId'],'observations':[{'kind':'interest','subject':m['text'],
                'text':m['text'],'keywords':['photography'],'level':'unknown','action':None,
                'evidence':[{'messageId':m['messageId']}]}]})
        return {'chunks':rows},'fixture'

    def test_interest_updates_from_appended_messages_and_reuses_unchanged_analysis(self):
        source=self.source(); self.memory.analyze([source],DEFAULTS,self.understanding_model)
        product=build(self.memory,[source],DEFAULTS,'scope')
        self.assertEqual(product['items'][0]['evidence'][0]['quote'],source['messages'][0]['text'])
        self.assertTrue(profiles(product)); self.assertNotIn('evidence',inputs(product)[0])
        self.memory.analyze([source],DEFAULTS,self.understanding_model)
        self.assertEqual(len(self.calls),1)
        source=identify({**source,'messages':[*source['messages'],{'role':'user','text':'Now I want to learn bird photography.'}]})
        self.memory.analyze([source],DEFAULTS,self.understanding_model)
        updated=build(self.memory,[source],DEFAULTS,'scope')
        self.assertNotEqual(product['version'],updated['version'])
        self.assertIn('bird',updated['items'][0]['text'])
        self.assertEqual(len(self.calls),2)

    def test_new_work_topics_search_and_english_keywords_rank_relevant_material(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        topic={'id':'gpu','kind':'topic','subject':'GPU performance','text':'Understand CUDA kernels',
               'keywords':['CUDA mbarrier','GPU occupancy'], 'searchEligible':True, 'learningIntent':'research'}
        self.assertTrue(profiles({'items':[topic]}))
        items=[{'id':'unrelated','title':'City development','text':'A new park opened in the city.',
                'url':'https://example.org/city','source':'news'},
               {'id':'cuda','title':'Understanding GPU occupancy','text':'CUDA mbarrier synchronizes asynchronous memory transfers.',
                'url':'https://example.org/cuda','source':'docs'}]
        selected=MaterialPool(self.root).take(items,[],[topic],'test',1)
        self.assertEqual(selected[0]['id'],'cuda')

    def test_repeated_evidence_is_counted_without_counting_the_same_session_twice(self):
        first=self.source('I want to learn bird photography.')
        second=identify({**first,'id':'second-session'})
        self.memory.analyze([first,second],DEFAULTS,self.understanding_model)
        one=build(self.memory,[first,first],DEFAULTS,'scope')
        two=build(self.memory,[first,second],DEFAULTS,'scope')
        self.assertEqual(one['items'][0]['supportCount'],1)
        self.assertEqual(two['items'][0]['supportCount'],2)

    def test_failed_cold_understanding_does_not_silently_substitute_unrelated_material(self):
        context={'sessions':[{'messages':[{'role':'user','text':'Compare reward design and model generalization.'}]}]}
        with patch.object(SessionContext,'analyze',return_value={'calls':2,'analyzed':0,'errors':['TraeX call exceeded 180 seconds.']}) as analyze:
            with self.assertRaisesRegex(RuntimeError,'Recent conversation analysis could not finish'):
                self.store.prepare(self.root,history='off',external='off',context=context,analysis_model=lambda *a:None,
                                   execution={'agent':'trae','provider':'traex'})
        self.assertEqual(analyze.call_args.kwargs['max_calls'],3)
        self.assertEqual(analyze.call_args.kwargs['max_chunks_per_call'],1)
        self.assertEqual(analyze.call_args.kwargs['stage'],'session-understanding-bootstrap')
        saved=json.loads((self.store.directory/'context-state.json').read_text())
        self.assertTrue(next(iter(saved['coverage'].values()))['analysis']['errors'])

    def test_all_54_eligible_cards_can_be_delivered_without_session_ratio(self):
        cards=[{'id':str(i),'references':[{}] if i<38 else []} for i in range(54)]
        self.assertEqual(balanced_inventory(cards,{},'scope',{}),cards)
        self.assertEqual(recommendation_class({'references':[], 'acquisition':['search']}),'related')
        self.assertEqual(recommendation_class({'references':[], 'interestIds':['photo']}),'related')

    def test_cooled_down_analysis_is_not_an_empty_interest_profile(self):
        context={'sessions':[{'messages':[{'role':'user','text':'Compare reward design and model generalization.'}]}]}
        with patch.object(SessionContext,'analyze',return_value={'calls':0,'analyzed':0,'errors':[]}):
            with self.assertRaisesRegex(RuntimeError,'waiting for retry'):
                self.store.prepare(self.root,history='off',external='off',context=context,analysis_model=lambda *a:None)

    def test_warm_generation_writes_content_and_project_without_session_pairing(self):
        batch=self.store.prepare(self.root,history='off',external='off',materials=MATERIALS,limit=2)
        product={'version':'v1','items':[{'id':'photo','kind':'interest','subject':'Communication',
                 'text':'Explore shared visual rules','keywords':['visual communication'],'level':'unknown','updated':''}]}
        batch['understanding']=product
        path=self.store.directory/'batches'/(batch['id']+'.json')
        write_json(path,{**json.loads(path.read_text()),'understanding':product})
        def model(prompt,schema,stage):
            self.calls.append(stage)
            payload=json.loads(prompt.split('\n')[-1])
            if stage=='material-quality':
                from test_material_quality import approved_sources
                return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
            if stage=='editorial-review':
                from test_editorial import approved
                return approved(payload), 'fixture'
            self.assertFalse(payload['sessions']); self.assertTrue(payload['understanding'])
            self.assertNotIn('explorationBudget',payload)
            return {'candidates':[{'title':'用棋盘上的格子传递一个秘密','hook':'两个角色只能通过棋盘上的格子传话。你可以设计一套暗号，再故意翻错一格，观察它如何改变收到的消息。',
                     'category':'Creative play','direction':'连接新发现','interestIds':['photo'],
                     'references':[],'externalReferences':[{'web_id':batch['materials'][0]['id'],'quote':QUOTE}],
                     'task':TASK,'value':.8,'expiresInHours':168,'matchesRequest':True}], 'rejected':[]},'fixture'
        model.calls=[]
        result=generate(self.store,{'id':'fixture','count':2,'request':self.request},self.store.scope(self.request),model,batch)
        self.assertEqual(result['generated'],1,result)
        self.assertEqual(self.calls,['material-quality','skill-refill','editorial-review'])
        card=self.store.cards()[0]
        self.assertEqual(card['references'],[]); self.assertEqual(card['interestIds'],['photo'])
        self.assertEqual(card['recommendationClass'],'related')
        self.assertTrue(card['task'])

    def test_empty_samples_continue_beyond_two_until_new_material_succeeds(self):
        request={**self.request,'history':'off'};scope=self.store.scope(request)
        job={'id':'sample-job','status':'queued','createdAt':time.time(),'request':request,'scope':scope,'target':1}
        self.store.save({'cards':[],'jobs':{scope:job}})
        seen=[]
        def model(store,job,scope):
            seen.append(job['request'].get('_triedMaterialIds',[]))
            return {'generated':1 if len(seen)==4 else 0,'materialIds':[str(len(seen))],
                    'shortfallCode':'batch_empty','error':'This sample produced no recommendations.'}
        with patch.object(self.store,'_inventory',side_effect=lambda *a,**kw:[{}] if len(seen)>=4 else []):
            self.store.run_job(job['id'],generator=model)
        self.assertEqual(len(seen),4)
        self.assertEqual(seen[-1],['1','2','3'])
        self.assertEqual(self.store.state()['jobs'][scope]['status'],'completed')

    def test_full_stock_checks_interest_changes_without_calling_writer_if_unchanged(self):
        request={**self.request,'history':'all'}; scope=self.store.scope(request)
        job={'id':'refresh-job','status':'queued','createdAt':time.time(),'request':request,'scope':scope,'target':48,'refreshOnly':True}
        self.store.save({'cards':[],'jobs':{scope:job},'stockUnderstanding':{scope:'v1'}})
        part={'understanding':{'version':'v1'},'materials':[],'poolOwner':None}
        with patch.object(self.store,'_inventory',return_value=[{}]*48), patch(
                'tide.recommendation.generation.skill_generation.prepare_batches',return_value=[part]):
            self.store.run_job(job['id'],generator=lambda *a:self.fail('unchanged interests must not call writer'))
        self.assertEqual(self.store.state()['jobs'][scope]['status'],'completed')

    def test_refill_at_46_continues_after_partial_wave_to_48(self):
        SettingsStore(self.root).set('generation.stockTarget',48)
        request={**self.request,'history':'all'};scope=self.store.scope(request)
        ready=[{}]*46; calls=[]
        with patch.object(self.store,'_inventory',side_effect=lambda *a,**kw:list(ready)):
            job=self.store.refill(request,launch=lambda _:SimpleNamespace(pid=__import__('os').getpid()))
            self.assertFalse(job['refreshOnly'])
            def generate(*args):
                calls.append(True);ready.append({});return {'generated':1}
            self.store.run_job(job['id'],generator=generate)
        result=self.store.state()['jobs'][scope]
        self.assertEqual(len(calls),2)
        self.assertEqual((result['status'],result['available'],result['stopReason']),('completed',48,'stock_filled'))
        self.assertNotIn('error',result)

    def test_full_stock_refresh_finishes_after_one_new_card_and_archives_reason(self):
        from tide.core.job_history import archive
        request={**self.request,'history':'all'};scope=self.store.scope(request)
        job={'id':'refresh-one','status':'queued','createdAt':time.time(),'request':request,
             'scope':scope,'target':48,'refreshOnly':True}
        self.store.save({'cards':[],'jobs':{scope:job},'stockUnderstanding':{scope:'v1'}})
        part={'understanding':{'version':'v2'},'materials':[],'poolOwner':None}
        with patch.object(self.store,'_inventory',return_value=[{}]*48), patch(
                'tide.recommendation.generation.skill_generation.prepare_batches',return_value=[part]), patch(
                'tide.recommendation.generation.skill_generation.generate_shards',return_value=[{'generated':1}]):
            self.store.run_job(job['id'])
        result=self.store.state()['jobs'][scope]
        self.assertEqual((result['status'],result['stopReason'],result['target']),('completed','interests_updated',48))
        self.assertNotIn('error',result)
        history={};archive(history,result,'refill')
        self.assertTrue(history['jobHistory'][0]['refreshOnly'])
        self.assertEqual(history['jobHistory'][0]['stopReason'],'interests_updated')

    def test_interest_refresh_replenishes_cards_consumed_during_writing(self):
        request={**self.request,'history':'all'};scope=self.store.scope(request)
        job={'id':'refresh-consumed','status':'queued','createdAt':time.time(),'request':request,
             'scope':scope,'target':48,'refreshOnly':True}
        self.store.save({'cards':[],'jobs':{scope:job},'stockUnderstanding':{scope:'v1'}})
        ready=[{}]*48
        part={'understanding':{'version':'v2'},'materials':[],'poolOwner':None}
        def refresh(*args,**kw):
            ready.pop();return [{'generated':1}]  # Two delivered while one new card was written.
        def refill(*args):
            ready.append({});return {'generated':1}
        with patch.object(self.store,'_inventory',side_effect=lambda *a,**kw:list(ready)), patch(
                'tide.recommendation.generation.skill_generation.prepare_batches',return_value=[part]), patch(
                'tide.recommendation.generation.skill_generation.generate_shards',side_effect=refresh):
            self.store.run_job(job['id'],generator=refill)
        result=self.store.state()['jobs'][scope]
        self.assertEqual((result['status'],result['available'],result['waves']),('completed',48,2))

    def test_wave_limit_and_empty_sample_have_distinct_stops_and_retry_cooldown(self):
        SettingsStore(self.root).set('generation.maxWaves',1)
        scope=self.store.scope(self.request)
        for output,expected in [({'generated':1},'wave_limit'),
                                ({'generated':0,'shortfallCode':'batch_empty','error':'No cards in this sample.'},'sample_empty'),
                                ({'generated':0,'error':'Provider request timed out.'},'generation_error')]:
            with self.subTest(reason=expected):
                job={'id':expected,'status':'queued','createdAt':time.time(),'request':self.request,'scope':scope,'target':48}
                self.store.save({'cards':[],'jobs':{scope:job}})
                with patch.object(self.store,'_inventory',return_value=[{}]*46):
                    if expected=='sample_empty':
                        job['recoveryAttempts']=2
                        # Three waves exhaust the bounded retry path, not the wave budget.
                        SettingsStore(self.root).set('generation.maxWaves',4)
                    self.store.run_job(job['id'],generator=lambda *a:output)
                result=self.store.state()['jobs'][scope]
                self.assertEqual(result['stopReason'],expected)
                self.assertEqual(result['status'],'partial')
                self.assertGreater(result['retryAt'],result['finishedAt'])

    def test_task_identity_survives_appended_chunk_and_reworded_completion(self):
        source=self.source('The draft is saved. I still need to run the experiment.')
        action={'subject':'Run report experiment','title':'Run experiment','summary':'Draft saved; add results.',
                'nextStep':'Run the experiment.','status':'open','certainty':'confirmed','condition':'','notBefore':'',
                'existingWorkId':'','recommendable':True}
        def model(prompt,schema,stage):
            payload=json.loads(prompt.split('\n')[-1]);c=payload['chunks'][0]
            m=c['messages'][-1];a=dict(action)
            if 'finished' in m['text']:
                self.assertEqual(len(payload['existingWork']),1)
                a.update(existingWorkId=payload['existingWork'][0]['id'],subject='A differently worded completed goal',status='done')
            return {'chunks':[{'chunkId':c['chunkId'],'observations':[{'kind':'completed' if a['status']=='done' else 'goal',
                'subject':a['subject'],'text':a['summary'],'keywords':[],'level':'unknown','action':a,
                'evidence':[{'messageId':m['messageId']}]}]}]},'fixture'
        self.memory.analyze([source],DEFAULTS,model)
        updated=identify({**source,'messages':[*source['messages'],{'role':'user','text':'I finished the experiment and added the results to the report.'}]})
        self.memory.analyze([updated],DEFAULTS,model)
        actions=[o['action'] for o in self.memory.cached(updated,DEFAULTS)['observations']]
        self.assertEqual(actions[0]['subject'],'Run report experiment')
        self.assertEqual(actions[0]['status'],'done')

    def test_shared_task_understanding_reconciles_without_second_model_call(self):
        from tide.todos.todo_store import TodoStore
        from tide.todos.todo_generation import update
        source=self.source('I saved the draft. I still need to run the real experiment this weekend.')
        def model(prompt,schema,stage):
            raw,name=self.understanding_model(prompt,schema,stage)
            o=raw['chunks'][0]['observations'][0];o['kind']='goal'
            o['action']={'subject':'Run draft experiment','title':'Run the real experiment',
                         'summary':'The draft is saved. Add the actual experimental results.',
                         'nextStep':'Run the experiment in the existing project.','status':'open','certainty':'confirmed',
                         'condition':'','notBefore':'','recommendable':True}
            return raw,name
        self.memory.analyze([source],SettingsStore(self.root).get(),model)
        todos=TodoStore(self.store.directory,self.root)
        req={**self.request,'history':'all','sources':['Codex']}; scope=todos.scope(req)
        job={'id':'todo-job','status':'running','createdAt':time.time(),'request':req,'scope':scope}
        self.store.save({'cards':[],'todoJobs':{scope:job}})
        collector=SimpleNamespace(details={source['id']:source},scan=lambda n:{'providers':[]})
        result=update(todos,job,model=lambda *a,**kw:self.fail('task extraction repeated shared understanding'),collector=collector)
        self.assertEqual(result['calls'],0)
        self.assertEqual(result['accepted'],1)
        self.assertEqual(len(self.calls),1)


if __name__=='__main__':unittest.main()
