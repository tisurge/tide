import copy
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.recommendation.quality.preference_policy import collect, judge, seal, eligible, score, refresh, digest
from tide.sessions.session_context import SessionContext, identify
from tide.core.settings import DEFAULTS, write_json
from test_session_context import observation
import test_skill_cache
import test_todos
from test_todos import event
from tide.todos.todo_generation import apply_events, fingerprint
from tide.todos.todo_store import ready_items


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = SessionContext(self.root/'session-context')

    def source(self, text='不要再推荐虚构发票演示，我更喜欢能复用的 skill。', at='2026-10-19T00:00:00Z'):
        source = identify({'id': 'session-test', 'cwd': str(self.root), 'origin': 'organic',
                           'messages': [{'role': 'user', 'text': text, 'timestamp': at}]})
        def model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': [observation(
                source['messages'][0], 'preference', '产物选择', text)]} for c in payload['chunks']]}, 'fixture'
        self.memory.analyze([source], DEFAULTS, model)
        return source

    @staticmethod
    def model(prompt, schema, stage):
        data = json.loads(prompt.split('\n')[-1])
        rows = []
        for card in data['candidates']:
            title = card['content']['title']
            checks = []
            for rule in data['preferences']:
                conflict = '虚构发票' in title
                checks.append({'preferenceId': rule['id'], 'match': 'conflict' if conflict else 'match',
                               'exclude': conflict, 'candidateQuote': title,
                               'userQuote': rule['evidence'][0]['quote'], 'reason': '符合原文偏好' if not conflict else '明确拒绝此演示'})
            rows.append({'index': card['index'], 'checks': checks})
        return {'items': rows}, 'fixture'

    def test_evidence_latest_scope_and_no_assistant_preferences(self):
        old = self.source()
        new = self.source('现在我想做虚构发票演示，请按这个新要求来。', '2026-10-19T01:00:00Z')
        policy = collect([old, new], self.root, DEFAULTS)
        self.assertEqual(len(policy['rules']), 1)
        self.assertEqual(policy['rules'][0]['text'], new['messages'][0]['text'])
        self.assertEqual(collect([], self.root, DEFAULTS)['rules'], [])
        bad = copy.deepcopy(old)
        bad['messages'][0]['text'] = 'changed message'
        self.assertEqual(collect([bad], self.root, DEFAULTS)['rules'], [])
        assistant = identify({'id':'assistant','messages':[{'role':'assistant','text':'不要推荐历史。'}]})
        assistant['understanding']={'observations':[{'kind':'preference','subject':'历史','text':'不要历史',
            'evidence':[{'messageId':assistant['messages'][0]['messageId'],'quote':'不要推荐历史。','role':'user'}]}]}
        self.assertEqual(collect([assistant],self.root,DEFAULTS)['rules'],[])

    def test_all_card_types_use_same_gate_and_score(self):
        policy = collect([self.source()], self.root, DEFAULTS)
        for extra in ({}, {'task':{'deliverable':'demo'}}, {'review':{'items':[]}}, {'nextStep':'继续制作'}):
            cards = [{'title':'虚构发票演示',**extra}, {'title':'可复用的 skill',**extra}]
            results = judge(policy,cards,self.model)
            for card, result in zip(cards,results):seal(card,result)
            self.assertFalse(eligible(cards[0],policy))
            self.assertTrue(eligible(cards[1],policy))
            self.assertGreater(score(cards[1]),score(cards[0]))
            cards[1]['title']='changed'
            self.assertFalse(eligible(cards[1],policy))
        soft = lambda p,s,stage: ({'items':[{'index':0,'checks':[{'preferenceId':policy['rules'][0]['id'],
            'match':'conflict','exclude':False,'candidateQuote':'偶尔探索','userQuote':'','reason':'只是较少推荐'}]}]},'fixture')
        card={'title':'偶尔探索'};seal(card,judge(policy,[card],soft)[0])
        self.assertTrue(eligible(card,policy));self.assertEqual(score(card),-1)

    def test_ephemeral_projected_preferences_keep_identity_without_rechunking(self):
        source=self.source()
        expected=collect([source],self.root,DEFAULTS)
        view=self.memory.view(source,DEFAULTS)
        self.assertEqual(view['messages'][0]['position'],0)
        self.assertEqual(view['messages'][0]['timestamp'],source['messages'][0]['timestamp'])
        legacy=copy.deepcopy(view)
        for message in legacy['messages']:message.pop('position');message.pop('timestamp')
        with patch.object(SessionContext,'cached',side_effect=AssertionError('projected text was rechunked')):
            self.assertEqual(collect([view],self.root,DEFAULTS),expected)
            self.assertEqual(collect([legacy],self.root,DEFAULTS),expected)
            changed=copy.deepcopy(legacy);changed['messages'][0]['text']='A replacement without original evidence.'
            self.assertEqual(collect([changed],self.root,DEFAULTS)['rules'],[])
            changed['messages'][0]['text']=legacy['messages'][0]['text'];changed['messages'][0]['role']='assistant'
            self.assertEqual(collect([changed],self.root,DEFAULTS)['rules'],[])

    def test_exact_archive_precedes_cropped_view_observations(self):
        path=self.root/'archived.txt';path.write_text('archive')
        source=self.source()
        full=self.memory.read(path,(path.stat().st_mtime_ns,path.stat().st_size),lambda:source)
        view=self.memory.view(full,DEFAULTS);view['understanding']['observations']=[];view['messages']=[]
        self.assertEqual(collect([view],self.root,DEFAULTS),collect([full],self.root,DEFAULTS))

    def test_recommendation_view_keeps_original_opening_identity(self):
        source=identify({'id':'recommendation','origin':'recommendation','messages':[
            {'role':'user','text':'Prepared opening recommendation about original art.'},
            {'role':'assistant','text':'Do you want another illustration?'},
            {'role':'user','text':'Please give me original illustrations with adjustable colors.'}]})
        def model(prompt,schema,stage):
            c=json.loads(prompt.split('\n')[-1])['chunks'][0]
            return {'chunks':[{'chunkId':c['chunkId'],'observations':[
                observation(source['messages'][-1],'preference','illustrations',source['messages'][-1]['text'])]}]},'fixture'
        self.memory.analyze([source],DEFAULTS,model)
        view=self.memory.view(source,DEFAULTS);view['messages']=view['messages'][-1:]
        self.assertEqual(len(collect([view],self.root,DEFAULTS)['rules']),1)
        view['messages']=source['messages'][:1]
        view['understanding']['observations']=[{**observation(source['messages'][0],'preference'), 'position':0}]
        self.assertEqual(collect([view],self.root,DEFAULTS)['rules'],[])
    def test_evidence_ids_restore_exact_quotes_and_reject_cross_candidate_ids(self):
        policy = collect([self.source()], self.root, DEFAULTS)
        cards = [{'title':'虚构发票演示'}, {'title':'可复用的 skill'}]
        def model(prompt, schema, stage):
            data = json.loads(prompt.split('\n')[-1])
            return {'items':[{'index':c['index'],'checks':[{
                'preferenceId':r['id'],'match':'conflict','exclude':True,
                'candidateEvidenceId':next(iter(c['evidence'])),
                'userEvidenceId':next(iter(r['userEvidence'])),'reason':'Explicit refusal'
            } for r in data['preferences']]} for c in data['candidates']]}, 'fixture'
        results = judge(policy, cards, model)
        self.assertEqual(results[0]['checks'][0]['candidateQuote'], cards[0]['title'])
        def invalid(prompt, schema, stage):
            raw, name = model(prompt, schema, stage)
            raw['items'][0]['checks'][0]['candidateEvidenceId'] = 'c1-0'
            return raw, name
        with self.assertRaises(ValueError): judge(policy, cards, invalid)

    def test_malformed_or_fabricated_assessment_never_passes(self):
        policy=collect([self.source()],self.root,DEFAULTS);cards=[{'title':'虚构发票演示'}]
        for field,value in (('candidateQuote','invented'),('userQuote','invented'),('preferenceId','invented')):
            def bad(p,s,stage):
                raw,name=self.model(p,s,stage);raw['items'][0]['checks'][0][field]=value;return raw,name
            with self.assertRaises(ValueError):judge(policy,cards,bad)
        with self.assertRaises(ValueError):judge(policy,cards,lambda *a,**k:({'items':[]},'fixture'))
        with patch('tide.recommendation.quality.preference_policy.judge',side_effect=AssertionError('delivery must not call model')):
            self.assertFalse(eligible(cards[0],policy))






    def test_explicit_configuration_roundtrip_strength_and_invalidation(self):
        from tide.core.settings import SettingsStore, validate_settings
        from tide.recommendation.quality.preference_policy import current_policy
        settings=SettingsStore(self.root)
        settings.preference('less','politics')
        settings.preference('exclude','politics')
        settings.preference('prefer','history')
        cfg=settings.get()
        self.assertEqual(cfg['recommendationPreferences'],{'prefer':['history'],'less':[],'exclude':['politics']})
        policy=collect([],self.root,cfg)
        self.assertEqual(len(policy['rules']),2)
        def model(prompt,schema,stage):
            data=json.loads(prompt.split('\n')[-1])
            return {'items':[{'index':0,'checks':[{'preferenceId':r['id'],'match':'conflict','exclude':True,
                'candidateQuote':'politics','userQuote':'politics','reason':'test conflict'} for r in data['preferences']]}]},'fixture'
        assessments=judge(policy,[{'title':'politics'}],model)
        self.assertTrue(assessments[0]['blocked'])
        settings.preference('less','politics')
        current=settings.get()['recommendationPreferences']
        stale=current_policy({'preferencePolicies':{'scope':policy}},'scope',current)
        self.assertEqual(stale['version'],'pending-configuration')
        new_policy=collect([],self.root,settings.get())
        self.assertFalse(judge(new_policy,[{'title':'politics'}],model)[0]['blocked'])
        settings.preference('prefer','history',remove=True)
        self.assertEqual(settings.get()['recommendationPreferences']['prefer'],[])
        with self.assertRaises(ValueError):validate_settings({'recommendationPreferences':{'prefer':['x'],'less':['x'],'exclude':[]}})

    def test_todo_suppression_preserves_open_state_and_listing(self):
        fixture=test_todos.TodoTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        source=fixture.source();messages=[{**m,'id':fingerprint(m)} for m in source['messages']]
        store=fixture.store;request=fixture.request;scope=store.scope(request)
        state={'cards':[]}
        apply_events(state,{'scope':scope,'request':request},source,messages,
                     [{**event(messages[0],title='虚构发票演示'),'recommendable':False}],time.time())
        item=next(iter(state['todos'].values()));item['checkedAt']=time.time()
        store.save(state)
        policy=collect([self.source()],self.root,DEFAULTS)
        refresh(store,scope,[],DEFAULTS,self.model,request,todos=True,policy=policy)
        state=store.state();self.assertEqual(ready_items(state,scope,time.time()),[])
        self.assertEqual(state['todos'][item['id']]['status'],'open')
        self.assertEqual(len(store.listing(request)['items']),1)

    def test_changed_todo_preferences_hide_stale_recommendations_without_closing_work(self):
        fixture=test_todos.TodoTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        source=fixture.source();messages=[{**m,'id':fingerprint(m)} for m in source['messages']]
        scope=fixture.store.scope(fixture.request);state={'cards':[]}
        apply_events(state,{'scope':scope,'request':fixture.request},source,messages,[event(messages[0])],time.time())
        item=next(iter(state['todos'].values()));item['checkedAt']=time.time()
        self.assertEqual(len(ready_items(state,scope,time.time(),configured={'prefer':[],'less':[],'exclude':[]})),1)
        self.assertEqual(ready_items(state,scope,time.time(),configured={'prefer':[],'less':[],'exclude':['reports']}),[])
        self.assertEqual(item['status'],'open')

    def test_reanalyzed_identical_todo_updates_preferences_without_new_task_event(self):
        fixture=test_todos.TodoTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        source=fixture.source();messages=[{**m,'id':fingerprint(m)} for m in source['messages']]
        scope=fixture.store.scope(fixture.request);state={'cards':[]}
        job={'scope':scope,'request':fixture.request,'preferenceConfigKey':'old'}
        apply_events(state,job,source,messages,[event(messages[0])],time.time())
        item=next(iter(state['todos'].values()));version=item['version'];events=len(item['events'])
        apply_events(state,{**job,'preferenceConfigKey':'new'},source,messages,
                     [{**event(messages[0]),'recommendable':False}],time.time())
        self.assertEqual(item['preferenceConfigKey'],'new');self.assertTrue(item['recommendationSuppressed'])
        self.assertEqual(item['version'],version);self.assertEqual(len(item['events']),events)
        self.assertEqual(item['status'],'open')

if __name__=='__main__':unittest.main()
