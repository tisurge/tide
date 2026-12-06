"""Maintainer acceptance against an actual registry ZIP; reads history, never modifies it.

Uses real logged-in model/search backends. Output contains private recommendations.
Installation and Tide state are isolated; production budgets apply unless explicitly overridden.
"""
import argparse
import os, json, subprocess, zipfile, time, hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--bundle',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--agent',action='append',choices=['codex','trae','traex'])
parser.add_argument('--stock-target',type=int,default=100,help='Ready reserve to verify after the first delivery')
parser.add_argument('--reserve-timeout',type=int,default=7200)
parser.add_argument('--context',default='',help='Short current-chat summary, not original private transcripts')
parser.add_argument('--type', action='append', choices=['knowledge','artifact','todo'], help='Omit for the normal mixed invocation')
args=parser.parse_args()
base=args.output.resolve();base.mkdir(parents=True,exist_ok=False)
bundle=args.bundle.resolve()
with zipfile.ZipFile(bundle) as archive:
 version=next(Path(n).name.split('-')[1] for n in archive.namelist() if n.endswith('.whl'))
real_home=Path.home()
def setup(host):
 path=base/host;path.mkdir();home=path/'home';home.mkdir()
 workspace=path/'workspace';workspace.mkdir()
 with zipfile.ZipFile(bundle) as z:z.extractall(workspace)
 skill=workspace/'tide'
 env={**os.environ,'HOME':str(home),'TIDE_INSTALL_ROOT':str(path/'runtime'),'TIDE_DATA_DIR':str(path/'data'),'TIDE_COMMAND':str(home/'.local/bin/tide'),'PYTHONUTF8':'1'}
 env.pop('PYTHONPATH',None)
 p=subprocess.run(['sh',str(skill/'scripts/tide.sh'),'doctor','--agent',host,'--runtime-only'],env=env,cwd=workspace,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=180)
 (path/'install.log').write_text(p.stdout+p.stderr, encoding='utf-8')
 assert p.returncode==0,p.stderr
 assert json.loads(p.stdout)['version']==version
 env['HOME']=str(real_home)
 # The runtime stays isolated; history and model login use the real supported locations.
 cmd=['sh',str(skill/'scripts/tide.sh')]
 def call(args,tag,timeout=1230):
  start=time.monotonic()
  with (path/(tag+'.stderr')).open('w', encoding='utf-8', errors='replace') as errors:
   p=subprocess.run(cmd+args,env=env,cwd=workspace,stdout=subprocess.PIPE,stderr=errors,text=True,encoding='utf-8',errors='replace',timeout=timeout)
  (path/(tag+'.json')).write_text(p.stdout, encoding='utf-8')
  assert p.returncode==0,(tag,p.stdout,(path/(tag+'.stderr')).read_text(encoding='utf-8', errors='replace')[-1500:])
  result=json.loads(p.stdout)
  print(json.dumps({'host':host,'step':tag,'seconds':round(time.monotonic()-start,1),'count':len(result.get('choices',[]))},ensure_ascii=False),flush=True)
  return result
 # Preserve production defaults; an override is explicit in the recorded report.
 call(['config','set','generation',json.dumps({'stockTarget':args.stock_target,'maxWaves':24,'maxCallsPerJob':300})],'budget')
 (path/'env.json').write_text(json.dumps({k:env[k] for k in ('HOME','TIDE_INSTALL_ROOT','TIDE_DATA_DIR','TIDE_COMMAND')}), encoding='utf-8')
 return path,call

def run(host):
 path,call=setup(host)
 criteria=([v for kind in args.type for v in ('--type',kind)] if args.type else [])
 if args.context: criteria += ['--current-context',args.context]
 try:
  result=call(['show','--agent',host,'--conversation-language','zh-CN',*criteria,'--count','5','--wait','1200','--format','display','--request-id','cold-first'],'cold')
  assert len(result.get('choices',[]))==5,result
  # A different host must replay the exact receipt, without generation or consumption.
  other='traex' if host=='codex' else 'codex'
  replay=call(['show','--agent',other,'--conversation-language','zh-CN',*criteria,'--count','5','--no-refill','--format','display','--request-id','cold-first'],'cross-host-replay')
  # Receipt content is immutable; transient background status can legitimately change.
  assert replay['choices']==result['choices']
  first_cards=result['display'].split('\n---\n')[:len(result['choices'])]
  replay_cards=replay['display'].split('\n---\n')[:len(replay['choices'])]
  assert first_cards==replay_cards
  # Observe actual detached completion. Never invoke refill to simulate a scheduler.
  deadline=time.monotonic()+args.reserve_timeout
  while True:
   jobs=call(['jobs'],'reserve-jobs')
   runs=[*jobs.get('active',[]),*jobs.get('history',[])]
   refill=[j for j in runs if j.get('kind')=='refill']
   latest=max(refill,key=lambda j:j['createdAt'])
   if not any(j.get('kind')=='refill' for j in jobs.get('active',[])):
    report={'target':args.stock_target,'lastRun':latest,'runs':refill}
    (path/'reserve-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2), encoding='utf-8')
    assert latest.get('available',0)>=args.stock_target,report
    break
   if time.monotonic()>deadline:raise TimeoutError('Detached reserve did not finish before the acceptance deadline')
   time.sleep(15)
 finally:
  jobs=call(['jobs'],'jobs')
  for job in jobs.get('active',[]):
   if job.get('id'):call(['cancel-job',job['id']],'cancel-'+job['id'])
with ThreadPoolExecutor(max_workers=2) as pool:
 for result in pool.map(run,args.agent or ['codex','trae']):pass
