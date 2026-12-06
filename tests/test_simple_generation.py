"""The unified card path writes once, reviews a batch, and retires project-recap surfaces."""
import copy
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.core.settings import SettingsStore, DEFAULTS, validate_settings, write_json
from tide.recommendation.generation.skill_generation import generate, SCHEMA
from test_skill import CONTEXT, MATERIALS, TASK, candidate

class SimpleGenerationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.app=Application(self.root)
        self.request=self.app.request({'project':str(self.root),'history':'off','external':'off','language':'zh-CN'})
        self.scope=self.app.feed.scope(self.request)
    def test_parallel_understanding_refresh_does_not_discard_finished_writer(self):
        from tide.recommendation.quality.preference_policy import collect, refresh, PolicyChanged, eligible
        from tide.recommendation.quality.publication import checked_publish
        store=self.app.feed
        cfg=self.app.settings.get()
        policy=collect([],self.root,cfg)
        batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        # Another preparer learns additional background while this writer runs.
        newer={**policy,'version':'new-understanding','rules':[{'text':'A newly inferred preference'}]}
        refresh(store,self.scope,[],cfg,None,self.request,policy=newer)
        batch['cacheScope']=self.scope
        write_json(store.directory/'batches'/(batch['id']+'.json'),batch)
        raw={'candidates':[candidate(batch)]}
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('extra model call')):
            result=checked_publish(store,batch['id'],raw,policy,None,self.request,batch['materials'],self.scope)
        self.assertEqual(len(result['cards']),1,result)
        self.assertTrue(eligible(result['cards'][0],newer))
        # A user change is still a publication barrier, including after a
        # successful pre-check but before the ledger transaction.
        self.app.settings.preference('exclude','board games')
        with self.assertRaises(PolicyChanged):
            checked_publish(store,batch['id'],raw,policy,None,self.request,batch['materials'],self.scope)
        with self.assertRaises(PolicyChanged):store.publish(batch['id'],raw,policy)

    def test_one_writer_and_one_editor_review_knowledge_and_artifact_without_pairing(self):
        store=self.app.feed
        batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        knowledge=candidate(batch);knowledge.pop('why')
        artifact=candidate(batch,title='做一份能逐格回放的棋盘通信小实验',task=True)
        artifact.pop('why');artifact['direction']='继续深挖';artifact['externalReferences']=[];artifact['task']['materials']='context'
        calls=[]
        def model(prompt,schema,stage):
            calls.append(stage);data=json.loads(prompt.split('\n')[-1])
            if stage=='material-quality':
                from test_material_quality import approved_sources
                return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
            if stage=='evidence-support':
                data=json.loads(prompt.split('\n')[-1])
                return {'items':[{'index':c['index'],'supported':True,'reason':'Fixture source supports the claim.'}
                                 for c in data['candidates']]},'fixture'
            if stage=='editorial-review':
                from test_editorial import approved
                return approved(data), 'fixture'
            self.assertTrue(data['sessions']);self.assertTrue(data['materials'])
            self.assertNotIn('why',schema['properties']['candidates']['items']['required'])
            return {'candidates':[knowledge,artifact], 'rejected':[]},'fixture'
        model.calls=[]
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('Unexpected nested call')):
            result=generate(store,{'id':'fixture','request':self.request,'count':2},self.scope,model=model,batch=batch)
        self.assertEqual(result['generated'],2,result)
        self.assertEqual(calls,['material-quality','skill-refill','editorial-review','evidence-support'])
        cards=store.cards();self.assertEqual(sum(bool(c.get('task')) for c in cards),1)
        self.assertTrue(all(not c['why'] for c in cards))
        self.assertTrue(all(bool(c.get('evidenceSupport')) == (not bool(c.get('task'))) for c in cards))
        self.assertTrue(all(c.get('generationPolicy') for c in cards))
    def test_approved_source_cannot_publish_an_unsupported_writer_claim(self):
        store=self.app.feed
        batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        card=candidate(batch);card['hook']='An invented causal explanation absent from the original source.'
        calls=[]
        def model(prompt,schema,stage):
            calls.append(stage)
            data=json.loads(prompt.split('\n')[-1])
            if stage=='material-quality':
                from test_material_quality import approved_sources
                return approved_sources(data),'fixture'
            if stage=='evidence-support':
                self.assertEqual(data['candidates'][0]['hook'],card['hook'])
                self.assertNotIn('materialQuality',data['candidates'][0]['sources'][0])
                return {'items':[{'index':0,'supported':False,'reason':'The original source does not support the causal claim.'}]},'fixture'
            return {'candidates':[card],'rejected':[]},'fixture'
        model.calls=[]
        result=generate(store,{'id':'unsupported','request':self.request,'count':1},self.scope,model=model,batch=batch)
        self.assertEqual(calls,['material-quality','skill-refill','evidence-support'])
        self.assertEqual(result['generated'],0)
        self.assertEqual(result['rejections']['unsupported_evidence'],1)
        self.assertEqual(store.cards(),[])

    def test_essential_conditions_survive_longer_copy_publication(self):
        store=self.app.feed
        batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        card=candidate(batch)
        # Exercise the complete storage path, including the old 600-character truncation.
        card['hook']='In this controlled experiment, the comparison used a fixed task and model version. '+('The measured result depends on that specific evaluation setting. '*8)+'Only the supplied experiment supports this finding.'
        self.assertGreater(len(card['hook']),600);self.assertLessEqual(len(card['hook']),700)
        card['matchesRequest']=True
        request={**self.request,'language':'en'}
        def model(prompt,schema,stage):
            if stage=='material-quality':
                from test_material_quality import approved_sources
                return approved_sources(json.loads(prompt.split('\n')[-1])), 'fixture'
            if stage=='evidence-support':
                data=json.loads(prompt.split('\n')[-1])
                return {'items':[{'index':c['index'],'supported':True,'reason':'Fixture source supports the claim.'}
                                 for c in data['candidates']]},'fixture'
            if stage=='editorial-review':
                from test_editorial import approved
                return approved(json.loads(prompt.split('\n')[-1])),'fixture'
            return {'candidates':[card],'rejected':[]},'fixture'
        model.calls=[]
        result=generate(store,{'id':'long-copy','request':request,'count':1},store.scope(request),model=model,batch=batch)
        self.assertEqual(result['generated'],1,result)
        self.assertEqual(store.cards()[0]['hook'],card['hook'])
        self.assertEqual(store.cards()[0]['editorialReview']['priority'],'useful')

    def test_invalid_quote_and_invalid_artifact_are_rejected_without_model(self):
        batch=self.app.feed.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        bad=candidate(batch);bad['externalReferences'][0]['quote']='This exact evidence does not exist in the input.'
        task=candidate(batch,title='A malformed project',task=True);task['task']['steps']=[]
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('Unexpected reviewer')):
            result=self.app.feed.publish(batch['id'],{'candidates':[bad,task]})
        self.assertEqual(result['cards'],[])
    def test_publication_after_cancellation_cannot_store_cards(self):
        store=self.app.feed;queued=store.refill(self.request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        store.job_update(queued['id'],status='running')
        batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        batch.update(jobId=queued['id'],jobDeadline=time.time()+600)
        write_json(store.directory/'batches'/(batch['id']+'.json'),batch)
        store.job_update(queued['id'],status='cancelled')
        with self.assertRaises(ValueError):store.publish(batch['id'],{'candidates':[candidate(batch)]})
        self.assertEqual(store.cards(),[])
    def test_old_review_defaults_migrate_without_new_settings(self):
        old=copy.deepcopy(DEFAULTS);old['reviewSnippets']=True;old['defaults']['types']=['review','artifact']
        migrated=validate_settings(old)
        self.assertNotIn('reviewSnippets',migrated);self.assertEqual(migrated['defaults']['types'],['artifact'])
        with self.assertRaises(ValueError):self.app.request({'types':['review']})
    def test_old_review_cards_are_hidden_without_deleting_source_data(self):
        card={'id':'idea-'+'a'*24,'review':{'project':'Old project'},'direction':'理一理','deliveredAt':1}
        state={'cards':[card],'web':{'topicIds':[card['id']]}}
        self.app.feed.save(state)
        self.assertEqual(self.app.feed.cards(),[])
        self.assertEqual(WebFeedService(self.app).public()['topics'],[])
        self.assertEqual(self.app.feed.state()['cards'],[card])
        with self.assertRaises(ValueError):self.app.feed.start(card['id'])
    def test_remote_reader_has_no_operation_extraction(self):
        from tide.sessions.remote_sessions import reader_program
        self.assertNotIn('review_session',reader_program())
        self.assertNotIn('review_extract',reader_program())

    def test_large_session_set_fits_the_transport_budget(self):
        context={'sessions':[{'title':'Long conversation '+str(i),'messages':[
            {'role':'user' if n%2==0 else 'assistant','text':('Message %s topic %s. ' % (n,i))*40}
            for n in range(60)]} for i in range(6)]}
        batch=self.app.feed.prepare(self.root,history='off',external='off',context=context,materials=MATERIALS)
        self.assertEqual(len(batch['sessions']),6)
        self.assertLessEqual(len(json.dumps(batch['sessions'],ensure_ascii=False)),36000)
        def model(prompt,schema,stage):
            self.assertLess(len(prompt),100000)
            if stage=='material-quality':
                from test_material_quality import approved_sources
                return approved_sources(json.loads(prompt.split('\n')[-1])),'fixture'
            return {'candidates':[],'rejected':[]},'fixture'
        model.calls=[]
        generate(self.app.feed,{'id':'fixture','request':self.request,'count':3},self.scope,model=model,batch=batch)

    def test_preparation_excludes_blocked_domains_before_sampling(self):
        from urllib.parse import urlsplit
        domain=urlsplit(MATERIALS['materials'][0]['url']).hostname
        self.app.settings.update({'sourcePreferences':{domain:'removed'}})
        batch=self.app.feed.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        self.assertEqual(batch['materials'],[])

    def test_failed_generation_releases_all_reserved_material(self):
        from tide.recommendation.generation.material_pool import MaterialPool
        batch=self.app.feed.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS,reserve_inputs=True)
        def model(*args,**kwargs):raise RuntimeError('test transport failure')
        model.calls=[]
        with self.assertRaises(RuntimeError):
            generate(self.app.feed,{'id':'fixture','request':self.request,'count':1},self.scope,model=model,batch=batch)
        pool=MaterialPool(self.root)
        self.assertEqual(len(pool.take(batch['materials'],[],batch['sessions'],'retry',8)),len(batch['materials']))

    def test_inferred_background_does_not_discard_sibling_stock(self):
        from tide.recommendation.quality.preference_policy import collect, eligible, digest, content
        cfg=self.app.settings.get();policy=collect([],self.root,cfg)
        card={'title':'A concrete explanation','hook':'Original source conditions stay intact.'}
        card['generationPolicy']={'version':policy['version'],'configKey':policy['configKey'],'contentKey':digest(content(card))}
        expanded={**policy,'version':'new-background','rules':[{'text':'A newly understood interest'}]}
        self.assertTrue(eligible(card,expanded))
        self.assertFalse(eligible(card,{'version':'pending-configuration','rules':[True]}))
        self.assertFalse(eligible({**card,'hook':'Changed claims'},expanded))

    def test_previous_selection_cache_is_reused_without_model_calls(self):
        import hashlib
        from tide.sessions.supplied_inputs import imported_materials
        from tide.sources.content_selection import VERSION, SCREENING_POLICY
        cfg=self.app.settings.get();material=imported_materials(MATERIALS)[0]
        key=hashlib.sha256(json.dumps([VERSION,[cfg.get(k) for k in ('provider','model','baseUrl','reasoningEffort')],material['title'],material['text']],ensure_ascii=False).encode()).hexdigest()
        write_json(self.root/'content-index.json',{material['id']:{'key':key,'screeningPolicy':SCREENING_POLICY,'content':{'kind':'promotion'}}})
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('No screening call')):
            batch=self.app.feed.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
        self.assertEqual(batch['materials'],[])
        changed=copy.deepcopy(MATERIALS);changed['materials'][0]['text']+=' New substantive details.'
        batch=self.app.feed.prepare(self.root,history='off',external='off',context=CONTEXT,materials=changed)
        self.assertEqual(len(batch['materials']),1)
