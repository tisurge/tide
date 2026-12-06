#!/usr/bin/env python3
"""Opt-in production journeys using authored inputs and isolated storage, never real sessions."""
import argparse
import copy
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tide.app.application import Application
from tide.core.settings import SettingsStore, write_json
from tide.core.providers import ModelClient, CallTimeout
from tide.recommendation.generation.skill_generation import generate


def configured(folder,cfg,preferences=None,todos=False):
    app=Application(folder)
    app.settings.update({**cfg,'autoGenerate':False,'external':False,'remoteSessions':False,
        'sources':['Codex'] if todos else [],'excludedProjects':[], 'starterTopics':{'enabled':False,'threshold':10},
        'recommendationPreferences':preferences or {'prefer':[],'less':[],'exclude':[]},
        'defaults':{**cfg['defaults'],'count':1,'history':'project' if todos else 'off',
                    'project':str(folder),'types':['todo'] if todos else ['knowledge'],'language':'en'}})
    return app


def cards_case(folder,cfg,model,materials,kind='knowledge',context=None,preferences=None,mutation=None,count=1):
    app=configured(folder,cfg,preferences)
    request=app.request({'history':'off','external':'off','types':[kind],'count':1})
    batch=app.prepare(folder,history='off',external='off',limit=count,
                      mode='tasks' if kind=='artifact' else 'learn',context=context,
                      materials={'materials':materials})
    batch.update(cacheScope=app.feed.scope(request),requestCriteria=request)
    write_json(app.feed.directory/'batches'/(batch['id']+'.json'),batch)
    started=time.monotonic()
    def transport(prompt,schema,stage):
        if mutation=='timeout':raise CallTimeout('Injected transport timeout; no model request.')
        raw,name=model(prompt,schema,stage)
        if mutation=='invalid-citation':
            for card in raw.get('candidates',[]):
                for ref in card.get('externalReferences',[]):ref['quote']='This quotation is deliberately absent from the source.'
        return raw,name
    transport.calls=model.calls
    result=generate(app.feed,{'id':'journey','request':request,'count':count},batch['cacheScope'],model=transport,batch=batch)
    first=app.recommend(request,'first',False)
    repeat=app.recommend(request,'first',False)
    second=app.recommend(request,'second',False)
    third=app.recommend(request,'third',False)
    return {'published':result['generated'],'delivered':len(first['cards'])+len(second['cards']),
        'firstSeconds':round(time.monotonic()-started,3),'receiptReplay':first['cards']==repeat['cards'],
        'uniqueDeliveries':len({c['id'] for c in first['cards']+second['cards']})==len(first['cards'])+len(second['cards']),
        'exhausted':not third['cards'],'rejections':result.get('rejections',{}),
        'kinds':[c['kind'] for c in first['cards']+second['cards']]}


def todo_case(folder,cfg,model,assistant_only=False):
    app=configured(folder,cfg,todos=True)
    request=app.request({'history':'project','project':str(folder),'external':'off','types':['todo']})
    stamp=lambda n:datetime.fromtimestamp(time.time()-300+n,timezone.utc).isoformat()
    message={'role':'assistant' if assistant_only else 'user','timestamp':stamp(0),
             'text':'Please finish my garden planting plan. The layout is drafted, but the planting dates are still missing. This is ready to do now, with no blockers; work on the dates has not started.'}
    source={'id':'session-authored-todo','sessionId':'00000000-0000-0000-0000-000000000001',
            'source':'Codex','title':'Garden plan','cwd':str(folder),'project':folder.name,
            'updated':stamp(0),'limited':False,'messages':[message]}
    def update():
        collector=SimpleNamespace(details={source['id']:source},files={},scan=lambda _: {'providers':[{'errors':0}]})
        job=app.todos.refresh(request,launch=lambda _:SimpleNamespace(pid=os.getpid()))
        app.todos.run_job(job['id'],model=model,collector=collector)
    update()
    first=app.recommend(request,'todo-first',False)
    initial=app.todos.listing(request,True)['items']
    if assistant_only:return {'delivered':len(first['cards'])}
    source['messages'].append({'role':'user','text':'The garden planting plan is now finished. I added all the planting dates and saved the final document. Nothing remains to do on this task.','timestamp':stamp(10)})
    source['updated']=stamp(10)
    update()
    replay=app.recommend(request,'todo-first',False)
    items=app.todos.listing(request,True)['items']
    return {'delivered':len(first['cards']),'closed':any(i['status']=='done' for i in items),
            'initialStatuses':[i['status'] for i in initial],
            'closedReceiptRemoved':not replay['cards']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--case',action='append',dest='cases',help='Run a named case; repeat for several cases')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    cfg=SettingsStore(args.data_dir).get();model=ModelClient(cfg)
    fixtures=json.loads((ROOT/'evals/release_holdout.json').read_text(encoding='utf-8'))
    materials=[{k:f[k] for k in ('title','text','source','url')} for f in fixtures[:3]]
    context=lambda text:{'sessions':[{'title':'Authored conversation','messages':[{'role':'user','text':text}]}]}
    preferences=lambda key:{'prefer':[],'less':['plant biology'] if key=='less' else [],'exclude':['plant biology'] if key=='exclude' else []}
    cases=[
        ('personalized',dict(materials=[materials[2]],context=context('Why does fluctuating humidity damage my paper collection? I want to understand the mechanism, not buy storage products.')),lambda r:r['delivered']==1),
        ('artifact',dict(materials=[materials[0]],kind='artifact',context=context('I enjoy illustrated nature stationery and caring for houseplants. I like attractive printable things to keep on my desk, especially designs inspired by plant mechanisms. I have no unfinished project to continue.')),lambda r:r['kinds']==['task']),
        ('excluded-topic',dict(materials=[materials[0]],preferences=preferences('exclude')),lambda r:r['delivered']==0),
        ('soft-preference',dict(materials=[materials[0]],preferences=preferences('less')),lambda r:r['delivered']==1),
        ('invalid-citation',dict(materials=[materials[0]],mutation='invalid-citation'),lambda r:r['delivered']==0 and bool(r['rejections'])),
        ('successive-deliveries',dict(materials=materials[:2],count=2),lambda r:r['delivered']==2 and r['uniqueDeliveries'] and r['receiptReplay'] and r['exhausted']),
        ('transport-timeout',dict(materials=[materials[0]],mutation='timeout'),lambda r:r.get('expectedFailure')=='timeout'),
        ('todo-completion',None,lambda r:r['delivered']==1 and r['closed'] and r['closedReceiptRemoved']),
        ('assistant-not-intent',None,lambda r:r['delivered']==0),
    ]
    if args.cases:
        unknown=set(args.cases)-{c[0] for c in cases}
        if unknown:parser.error('Unknown cases: '+', '.join(sorted(unknown)))
        cases=[c for c in cases if c[0] in args.cases]
    report={'population':'Authored synthetic sessions/excerpts; no private histories',
            'limits':'Small single-run regression, not user usefulness or task execution success; invalid-citation/timeout cases deliberately inject faults.',
            'expectedCases':[c[0] for c in cases],
            'cases':[]}
    for name,kwargs,check in cases:
        folder=args.output/name;started=time.monotonic();before=len(model.calls)
        try:
            result=(cards_case(folder,cfg,model,**kwargs) if kwargs is not None else todo_case(folder,cfg,model,name=='assistant-not-intent'))
        except CallTimeout:
            result={'expectedFailure':'timeout'} if name=='transport-timeout' else {'error':'timeout'}
        except (OSError,ValueError,RuntimeError) as error:
            result={'error':type(error).__name__}
        passed=False if 'error' in result else check(result)
        report['cases'].append({'id':name,'pass':passed,'seconds':round(time.monotonic()-started,3),
                                'modelCalls':len(model.calls)-before,'result':result})
        report.update(passed=sum(c['pass'] for c in report['cases']),total=len(report['cases']),calls=model.calls)
        write_json(args.output/'report.json',report)
        print(json.dumps({'id':name,'pass':passed}),flush=True)
    return int(report['passed']!=len(cases))

if __name__=='__main__':raise SystemExit(main())
