#!/usr/bin/env python3
"""Try one generated card from an authored sample, without reading private sessions."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from tide.app.application import Application
from tide.core.settings import SettingsStore
from tide.core.processes import alive


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try: stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError): pass
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,help='New isolated directory; defaults to a temporary directory')
    parser.add_argument('--settings-dir',type=Path,help='Read model configuration here; never modifies it')
    parser.add_argument('--timeout',type=int,default=300)
    args=parser.parse_args()
    if not 1 <= args.timeout <= 1200: parser.error('--timeout must be between 1 and 1200 seconds')
    folder=args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix='tide-sample-'))
    if args.output: folder.mkdir(parents=True,exist_ok=False)
    cfg=SettingsStore(args.settings_dir).get()
    app=Application(folder)
    app.settings.update({**cfg,'sources':[],'external':False,'remoteSessions':False,'autoGenerate':False,
        'starterTopics':{'enabled':False,'threshold':10},
        'recommendationPreferences':{'prefer':[],'less':[],'exclude':[]},
        'defaults':{**cfg['defaults'],'history':'off','language':'en','types':['knowledge'],'count':1,'project':'','topics':[],'excludeTopics':[]},
        'generation':{'stockTarget':1,'maxWaves':1,'maxCallsPerJob':12}})
    fixture=json.loads((ROOT/'evals/release_holdout.json').read_text(encoding='utf-8'))[0]
    material={k:fixture[k] for k in ('title','source','url','text')}
    request={'history':'off','external':'off','materials':{'materials':[material]}}
    print('Preparing one sample card with your configured model…',file=sys.stderr,flush=True)
    # This fixture supplies one article. Let the worker finish stocking it
    # before consuming it, so the demo never requests a second reserve card.
    claim = app.refill(request)
    deadline = time.monotonic()+args.timeout
    while app.jobs()['active'] and time.monotonic() < deadline:
        time.sleep(.2)
    for active in app.jobs()['active']:
        app.cancel_job(active['id'])
    result = app.recommend(request, 'sample', refill=False)
    job = next(j for j in app.feed.state()['jobs'].values() if j['id'] == claim['id'])
    if result['cards']:
        print(result['cards'][0]['presentation'])
    else:
        print('No card was delivered. Inspect the isolated report.', file=sys.stderr)
    # A terminal ledger entry is written just before process exit. Reap our own
    # child on POSIX so a zombie is not mistaken for a still-running worker.
    deadline=time.monotonic()+10
    while alive(job.get('pid')) and time.monotonic()<deadline:
        if os.name != 'nt':
            try: os.waitpid(int(job['pid']),os.WNOHANG)
            except ChildProcessError: pass
        time.sleep(.1)
    replay=app.recommend(request,'sample',refill=False)
    report={'delivered':len(result['cards']),'sameReceipt':replay['cards']==result['cards'],
            'status':job.get('status'),'modelRequests':job.get('modelRequests'),
            'firstPublishedSeconds':job.get('firstPublishedSeconds'),'workerExited':not alive(job.get('pid')),
            'originalSessionsRead':False,'source':'Authored synthetic excerpt, not a fetched article'}
    (folder/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Sample report: '+str(folder/'report.json'),file=sys.stderr)
    return int(not (report['delivered'] == 1 and report['sameReceipt']
                    and report['status'] == 'completed' and report['workerExited']))

if __name__=='__main__':raise SystemExit(main())
