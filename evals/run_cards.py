"""Opt-in fixed-fixture evaluation through the production direct-generation path.
Uses real model calls, isolated storage and no personal sessions or live retrieval.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
from tide.app.application import Application
from tide.core.settings import SettingsStore
from tide.core.providers import ModelClient
from tide.recommendation.generation.skill_generation import generate


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--fixtures',type=Path,default=Path(__file__).with_name('release_holdout.json'))
    parser.add_argument('--no-fetch',action='store_true',help='Compatibility flag; fixture evaluation never fetches pages')
    parser.add_argument('--first-batch',action='store_true',help='Compatibility flag; production source qualification is always used')
    parser.add_argument('--language',choices=['en','zh-CN'],default='en')
    parser.add_argument('--repeat',type=int,default=1)
    args=parser.parse_args(argv)
    if not 1<=args.repeat<=10:parser.error('Repeat must be between 1 and 10')
    if args.output.exists():parser.error('Use a fresh output directory')
    fixtures=json.loads(args.fixtures.read_text())
    if not isinstance(fixtures,list) or not fixtures:
        parser.error('Fixtures must be a non-empty JSON list.')
    cfg=SettingsStore(args.data_dir).get()
    args.output.mkdir(parents=True)
    report={'fixtureDigest':hashlib.sha256(args.fixtures.read_bytes()).hexdigest(),'cases':[],
            'population':'Authored fixed source excerpts; no personal sessions',
            'qualityMeaning':'Product keep/drop expectations, not online usefulness or proof of factual accuracy.'}
    for repetition in range(args.repeat):
        for index,fixture in enumerate(fixtures):
            case=args.output/str(repetition)/str(index);app=Application(case)
            app.settings.update({**cfg,'sources':[],'external':False,'starterTopics':{'enabled':False,'threshold':10},'recommendationPreferences':{'prefer':[],'less':[],'exclude':[]}})
            request=app.request({'history':'off','external':'off','types':['knowledge'],'count':1,'language':fixture.get('language',args.language)})
            scope=app.feed.scope(request)
            batch=app.feed.prepare(case,history='off',external='off',mode='learn',limit=1,materials={'materials':[fixture]})
            from tide.core.settings import write_json
            batch.update(cacheScope=scope,requestCriteria={k:request[k] for k in ('types','topics','excludeTopics','language')})
            write_json(app.feed.directory/'batches'/(batch['id']+'.json'),batch)
            started=time.monotonic();model=ModelClient(app.settings.get())
            try:
                result=generate(app.feed,{'id':'eval','request':request,'count':1},scope,model=model,batch=batch)
                # One fresh fixture has one source. An omitted/invalid source
                # decision stays pending and must not count as a successful drop.
                if any(c.get('stage')=='material-quality' for c in model.calls) and not (case/'material-quality.json').exists():
                    raise ValueError('Source quality decision is pending, not a rejection.')
                delivered=app.feed.show(request,limit=1,request_id='eval',refill=False)
                status='delivered' if delivered['cards'] else 'rejected'
                outcome={'status':status,'generated':result['generated'],'rejections':result.get('rejections',{})}
                passed=None if fixture['expect']=='judge' else (status=='delivered')==(fixture['expect']=='keep')
            except Exception as error:
                outcome={'status':'failed','errorType':type(error).__name__};passed=None
            report['cases'].append({'id':fixture['id'],'repeat':repetition,'expect':fixture['expect'],'pass':passed,
                                    'outcome':outcome,'seconds':round(time.monotonic()-started,3),'calls':model.calls})
            (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    scored=[c for c in report['cases'] if c['pass'] is not None]
    report.update(passed=sum(c['pass'] for c in scored),scored=len(scored),
                  modelFailures=sum(c['outcome']['status']=='failed' for c in report['cases']),
                  falseRejections=sum(c['expect']=='keep' and c['pass'] is False for c in report['cases']),
                  falseAcceptances=sum(c['expect']=='drop' and c['pass'] is False for c in report['cases']))
    (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:report[k] for k in ('passed','scored','modelFailures','falseRejections','falseAcceptances')}))
    needs_scored = any(f.get('expect') != 'judge' for f in fixtures)
    return int(bool(
        not report['cases']
        or (needs_scored and report['scored'] == 0)
        or report['modelFailures']
        or report['falseRejections']
        or report['falseAcceptances']
    ))

if __name__=='__main__':raise SystemExit(main())
