"""Opt-in model evaluation. Synthetic excerpts are fixtures, not publishable sources.
Usage: python3 evals/run_selection.py --output .local/selection-baseline
Uses the locally configured model; never called by the offline test suite.
"""
import argparse,json,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root/'src'))
from tide.sources.content_selection import ContentIndex,usable
from tide.core.settings import SettingsStore
from tide.core.providers import ModelClient
def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--fixtures',type=Path,default=Path(__file__).with_name('selection_cases.json'))
    args=parser.parse_args(argv)
    fixtures=json.loads(args.fixtures.read_text())
    if not isinstance(fixtures,list) or not fixtures:
        parser.error('Fixtures must be a non-empty JSON list.')
    folder=Path(args.output);folder.mkdir(parents=True,exist_ok=True)
    cfg=SettingsStore(args.data_dir).get();model=ModelClient(cfg)
    materials=[{k:f[k] for k in ('id','title','text')} for f in fixtures]
    start=time.monotonic();rows,stats=ContentIndex(folder,model,cfg).enrich(materials)
    results={r['id']:r for r in rows}
    report={'model':cfg['model'],'reasoningEffort':cfg['reasoningEffort'],'seconds':round(time.monotonic()-start,1),'stats':stats,'cases':[]}
    for f in fixtures:
        r=results.get(f['id'],{});actual=usable(r)
        report['cases'].append({'id':f['id'],'expected':f['eligible'],'actual':actual,'returned':bool(r.get('content')), 'pass':bool(r.get('content')) and actual==f['eligible'],'reason':f['reason'],'content':r.get('content')})
    report['passed']=sum(c['pass'] for c in report['cases'])
    report['total']=len(report['cases'])
    report['failed']=report['total']-report['passed']
    (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return int(report['total']==0 or report['passed']!=report['total'])

if __name__=='__main__':raise SystemExit(main())
